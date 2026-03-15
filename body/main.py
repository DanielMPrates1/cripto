from client import get_client
from price import get_current_price
from utils import get_price, show_last_trades, show_balance
from account import main_loop


class App:

    def __init__(self):
        print("Inicializando aplicação...")
        self.current_price = get_current_price()

        #self.show_last_trades = show_last_trades()

        self.show_balance = show_balance()

        self.main_loop = main_loop()

if __name__ == "__main__":
    app = App()