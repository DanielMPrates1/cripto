# body/autotrader.py
import os
import csv
import time
import math
from datetime import datetime
from decimal import Decimal, ROUND_DOWN

from client import get_client
from config import SYMBOL

ENTRADAS_CSV = os.path.join(os.path.dirname(__file__), "entradas.csv")
RUN_INTERVAL_SECONDS = 15 * 60   # 30 minutos
BUY_DELTA = 0.003   # 0.3% -> comprar se preço <= last_buy * (1 - BUY_DELTA)
SELL_DELTA = 0.003  # 0.3% -> vender se preço >= last_buy * (1 + SELL_DELTA)
PARTS = 3

# ---------- helpers CSV ----------
def ensure_csv():
    if not os.path.exists(ENTRADAS_CSV):
        with open(ENTRADAS_CSV, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                "timestamp_iso", "timestamp_ms", "type", "symbol",
                "price", "qty", "part", "balance_quote_before", "balance_quote_after"
            ])


def append_entry(row: dict):
    ensure_csv()
    with open(ENTRADAS_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            row.get("timestamp_iso"),
            row.get("timestamp_ms"),
            row.get("type"),
            row.get("symbol"),
            row.get("price"),
            row.get("qty"),
            row.get("part"),
            row.get("balance_quote_before"),
            row.get("balance_quote_after"),
        ])


def load_entries():
    ensure_csv()
    with open(ENTRADAS_CSV, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader)


# ---------- helpers math / rounding ----------
def round_down(value: float, precision: int = 6) -> float:
    """Arredonda para baixo (sempre) para evitar rejeição por excesso de precisão."""
    q = Decimal(str(value)).quantize(Decimal(f"1e-{precision}"), rounding=ROUND_DOWN)
    return float(q)


# ---------- helpers symbol parsing ----------
def infer_quote_asset(symbol: str) -> str:
    # regra simples: tenta sufixos populares; se falhar, pega últimos 3 chars
    for suf in ("USDT", "BUSD", "BRL", "BTC", "ETH", "EUR", "USDC"):
        if symbol.upper().endswith(suf):
            return suf
    return symbol[-3:]


# ---------- Binance wrappers ----------
def get_current_price(client, symbol: str) -> float:
    ticker = client.get_symbol_ticker(symbol=symbol)
    return float(ticker["price"])

def get_symbol_filters(client, symbol):

    info = client.get_symbol_info(symbol)

    min_qty = None
    step_size = None
    min_notional = 0

    for f in info["filters"]:

        if f["filterType"] == "LOT_SIZE":
            min_qty = float(f["minQty"])
            step_size = float(f["stepSize"])

        if f["filterType"] == "MIN_NOTIONAL":
            min_notional = float(f["minNotional"])

    if min_qty is None or step_size is None:
        raise Exception(f"Não foi possível obter LOT_SIZE para {symbol}")
    
    
    return {
        "min_qty": min_qty,
        "step_size": step_size,
        "min_notional": min_notional
    }

def get_asset_free(client, asset: str) -> float:
    bal = client.get_asset_balance(asset=asset)
    if not bal:
        return 0.0
    return float(bal.get("free", 0.0))


def place_market_buy(client, symbol: str, qty: float):
    return client.order_market_buy(symbol=symbol, quantity=qty)


def place_market_sell(client, symbol: str, qty: float):
    return client.order_market_sell(symbol=symbol, quantity=qty)


# ---------- trading logic ----------
def get_last_buy(entries, symbol: str):
    # retorna o último registro BUY para symbol (dict) ou None
    for r in reversed(entries):
        if r["symbol"] == symbol and r["type"].upper() == "BUY":
            return r
    return None


def get_open_buys_per_part(entries, symbol: str):
    # marca buys que ainda não foram vendidos (simple: buy without subsequent sell for same part)
    open_parts = {}
    for r in entries:
        if r["symbol"] != symbol:
            continue
        part = int(r["part"])
        if r["type"].upper() == "BUY":
            open_parts.setdefault(part, []).append(r)
        elif r["type"].upper() == "SELL":
            # ao vender, remove o último BUY do mesmo part (FIFO/LIFO depende da sua lógica; usaremos LIFO)
            if part in open_parts and open_parts[part]:
                open_parts[part].pop()  # marca comprada como fechada
    # transformar em último buy por part (se ainda aberto)
    result = {}
    for part, buys in open_parts.items():
        if buys:
            result[part] = buys[-1]  # último buy aberto nesse part
    return result  # dict: part -> last_buy_row


def adjust_quantity(qty, step_size):

    precision = int(round(-math.log(step_size, 10), 0))
    return math.floor(qty * (10 ** precision)) / (10 ** precision)

def run_once():
    client = get_client()
    symbol = SYMBOL
    filters = get_symbol_filters(client, symbol)

    step_size = filters["step_size"]
    min_qty = filters["min_qty"]
    min_notional = filters["min_notional"]
    
    quote_asset = infer_quote_asset(symbol)

    # carregar histórico local
    entries = load_entries()

    # informações atuais
    try:
        current_price = get_current_price(client, symbol)
    except Exception as e:
        print(f"[{datetime.utcnow().isoformat()}] Erro ao obter preço: {e}")
        return

    free_quote = get_asset_free(client, quote_asset)
    part_amount = free_quote / PARTS if free_quote > 0 else 0.0
    
    if part_amount < 25 and free_quote < 35 :
        part_amount = free_quote
    else: part_amount = 35

    print(f"[{datetime.utcnow().isoformat()}] Preço atual {symbol}: {current_price} | saldo {quote_asset} livre: {free_quote:.2f} | parte: {part_amount:.2f}")

    # quantos parts já estão abertos
    open_parts = get_open_buys_per_part(entries, symbol)
    num_open = len(open_parts)

    last_buy = get_last_buy(entries, symbol)
    last_buy_price = float(last_buy["price"]) if last_buy else None

    # 1) Check sells: para cada part aberto, se preço >= buy*(1+SELL_DELTA) e >= buy (nunca vender em prejuízo),
    # vende a quantidade comprada registrada naquele buy.
    for part, buy_row in list(open_parts.items()):
        buy_price = float(buy_row["price"])
        buy_qty = float(buy_row["qty"])
        if current_price >= buy_price * (1 + SELL_DELTA) and current_price >= buy_price:
            # executar venda - vender toda a qty daquela parte
            print(f"VENDENDO part {part}: buy_price={buy_price} current={current_price} -> qtd={buy_qty}")
            try:
                # checar saldo base asset (quantidade para vender)
                # inferir base asset do símbolo (base = symbol.replace(quote,''))
                base_asset = symbol.replace(quote_asset, "")
                base_free = get_asset_free(client, base_asset)
                sell_qty = min(buy_qty, base_free)
                sell_qty = adjust_quantity(sell_qty, step_size)
                if sell_qty <= 0:
                    print(f"Sem {base_asset} disponível para vender (necessário: {buy_qty}, disponível: {base_free})")
                    continue
                resp = place_market_sell(client, symbol, sell_qty)
                # atualizar CSV
                before = free_quote
                # após venda, o saldo quote vai aumentar; buscar novo saldo
                time_ms = int(time.time() * 1000)
                after_free_quote = get_asset_free(client, quote_asset)
                append_entry({
                    "timestamp_iso": datetime.utcnow().isoformat(),
                    "timestamp_ms": time_ms,
                    "type": "SELL",
                    "symbol": symbol,
                    "price": str(current_price),
                    "qty": str(sell_qty),
                    "part": str(part),
                    "balance_quote_before": str(before),
                    "balance_quote_after": str(after_free_quote),
                })
                print(f"SELL registrado part {part} preço {current_price} qty {sell_qty}")
                # recarrega entries e open_parts para refletir venda
                entries = load_entries()
                open_parts = get_open_buys_per_part(entries, symbol)
            except Exception as e:
                print(f"Erro ao tentar vender part {part}: {e}")

    # 2) Check buys: só compra se ainda houver partes disponíveis (max PARTS abertas),
    # e se free_quote >= part_amount e:
    # - se existe last_buy: current_price <= last_buy_price * (1 - BUY_DELTA)
    # - se não existe last_buy: permite a primeira compra (seed)
    entries = load_entries()
    open_parts = get_open_buys_per_part(entries, symbol)
    num_open = len(open_parts)
    if num_open < PARTS and part_amount > 0:
        should_buy = False
        if last_buy_price is None:
            should_buy = True
        else:
            if ((current_price <= last_buy_price * (1 - BUY_DELTA)) or (current_price >= last_buy_price * 1.01)):
                should_buy = True

        if should_buy:
            # definir novo part (1..PARTS) que ainda não está em uso
            used_parts = set(open_parts.keys())
            for p in range(1, PARTS + 1):
                if p not in used_parts:
                    part_to_use = p
                    break
            else:
                part_to_use = None

            if part_to_use is not None and free_quote >= part_amount and part_amount > 0:
                qty = part_amount / current_price
                qty = adjust_quantity(qty, step_size)

                if qty < min_qty:
                    print("Quantidade abaixo do mínimo permitido.")
                    return

                if qty * current_price < min_notional:
                    print("Valor da ordem abaixo do mínimo da Binance.")
                    return


                if qty <= 0:
                    print("Quantidade calculada <= 0, pulando compra.")
                else:
                    try:
                        before = free_quote
                        print(f"COMPRANDO part {part_to_use}: gasto {part_amount:.8f} {quote_asset} -> qty {qty} {symbol.replace(quote_asset, '')} @ {current_price}")
                        resp = place_market_buy(client, symbol, qty)
                        time_ms = int(time.time() * 1000)
                        after_free_quote = get_asset_free(client, quote_asset)
                        append_entry({
                            "timestamp_iso": datetime.utcnow().isoformat(),
                            "timestamp_ms": time_ms,
                            "type": "BUY",
                            "symbol": symbol,
                            "price": str(current_price),
                            "qty": str(qty),
                            "part": str(part_to_use),
                            "balance_quote_before": str(before),
                            "balance_quote_after": str(after_free_quote),
                        })
                        print(f"BUY registrado part {part_to_use} preço {current_price} qty {qty}")
                    except Exception as e:
                        print(f"Erro ao tentar comprar: {e}")
            else:
                print("Não há part livre ou saldo insuficiente para comprar.")
        else:
            print("Condição de compra não atendida (preço não caiu 0.3% desde a última compra).")
    else:
        print("Todas as 3 partes já estão ocupadas ou saldo zero.")

    # fim run_once


# ---------- entrypoint ----------
def main_loop():
    print("----------------------------------------------------------------")
    ensure_csv()
    while True:
        try:
            run_once()
        except Exception as e:
            print(f"Erro geral no loop: {e}")
        # dormir 30 minutos
        time.sleep(RUN_INTERVAL_SECONDS)
