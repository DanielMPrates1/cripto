from client import get_client
from config import SYMBOL

def get_current_price():
    client = get_client()
    ticker = client.get_symbol_ticker(symbol=SYMBOL)
    print(f"Preço atual do {SYMBOL}: {ticker['price']}")
    
    return float(ticker["price"])


