from binance.client import Client
import dotenv
import os
dotenv.load_dotenv()

def get_client():
    return Client(os.getenv("API_KEY"), os.getenv("API_SECRET"))