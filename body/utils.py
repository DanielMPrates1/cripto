from client import get_client
from config import SYMBOL
import pandas as pd
from datetime import datetime

client = get_client()

def get_price(symbol):
    ticker = client.get_symbol_ticker(symbol=symbol)
    return float(ticker["price"])


def show_last_trades(limit=10):

    trades = client.get_my_trades(
        symbol=SYMBOL,
        limit=limit
    )
    print("------------------------------------------------------------------------")
    print(f"\nÚltimos {limit} trades em {SYMBOL}:\n")

    for t in trades:
        side = "COMPRA" if t["isBuyer"] else "VENDA"
        price = float(t["price"])
        qty = float(t["qty"])
        time = datetime.fromtimestamp(t["time"] / 1000) 

        print(f"{side} | preço: {price:.1f} | quantidade: {qty:.3f} | time: {time}")

def show_balance(asset="BRL"):

    balance = client.get_asset_balance(asset=asset)

    free = float(balance["free"])
    locked = float(balance["locked"])
    print("------------------------------------------------------------------------")
    print(f"\nSaldo {asset}")
    print(f"Disponível: {free:.2f}")
    print(f"Em ordens: {locked:.2f}")
    print("------------------------------------------------------------------------")