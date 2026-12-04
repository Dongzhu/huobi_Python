"""Offline end-to-end closed loop.

Starts a real local HTTP server on 127.0.0.1, points the SDK clients at it and
exercises the full stack: client -> service -> RestApiSyncClient -> requests ->
HTTP -> response parsing -> model objects.

No network access or API credentials are required.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from huobi.client.market import MarketClient
from huobi.client.trade import TradeClient
from huobi.client.account import AccountClient
from huobi.constant import CandlestickInterval, DepthStep, OrderType, OrderSource
from huobi.exception.huobi_api_exception import HuobiApiException
from huobi.model.market import Candlestick, PriceDepth, MarketDetail, MarketTicker
from huobi.model.trade import Order
from huobi.model.account import Account, Balance


ORDER_ID = "1001"
ACCOUNT_ID = 12345

RESPONSES = {
    ("GET", "/market/detail"): {
        "status": "ok",
        "tick": {
            "amount": 1000.5, "open": 28900.0, "close": 28950.0,
            "high": 29000.0, "low": 28800.0, "count": 100, "vol": 29000000.0,
        },
    },
    ("GET", "/market/tickers"): {
        "status": "ok",
        "data": [
            {"symbol": "btcusdt", "open": 28900.0, "close": 28950.0,
             "high": 29000.0, "low": 28800.0, "amount": 1000.5,
             "vol": 29000000.0, "count": 100},
            {"symbol": "ethusdt", "open": 600.0, "close": 610.0,
             "high": 620.0, "low": 590.0, "amount": 5000.0,
             "vol": 3000000.0, "count": 80},
        ],
    },
    ("GET", "/market/depth"): {
        "status": "ok",
        "ts": 1609459200000,
        "tick": {"bids": [[100.0, 1.0], [99.0, 2.0]],
                 "asks": [[101.0, 1.5], [102.0, 2.5]]},
    },
    ("GET", "/market/history/kline"): {
        "status": "ok",
        "ch": "market.btcusdt.kline.1min",
        "data": [
            {"id": 1609459200, "open": 28900.0, "close": 28950.0,
             "high": 29000.0, "low": 28800.0, "amount": 100.5,
             "vol": 2900000.0, "count": 50},
        ],
    },
    ("GET", "/v1/account/accounts"): {
        "status": "ok",
        "data": [
            {"id": ACCOUNT_ID, "type": "spot", "state": "working"},
            {"id": 67890, "type": "margin", "state": "working"},
        ],
    },
    ("GET", "/v1/account/accounts/{}/balance".format(ACCOUNT_ID)): {
        "status": "ok",
        "data": {
            "id": ACCOUNT_ID, "type": "spot", "state": "working",
            "list": [
                {"currency": "btc", "type": "trade", "balance": "1.5"},
                {"currency": "usdt", "type": "trade", "balance": "10000.0"},
            ],
        },
    },
    ("POST", "/v1/order/orders/place"): {"status": "ok", "data": ORDER_ID},
    ("GET", "/v1/order/orders/{}".format(ORDER_ID)): {
        "status": "ok",
        "data": {
            "id": int(ORDER_ID), "symbol": "btcusdt", "account-id": ACCOUNT_ID,
            "amount": "0.01", "price": "28900.0", "type": "buy-limit",
            "source": "api", "state": "submitted",
            "filled-amount": "0", "filled-cash-amount": "0", "filled-fees": "0",
        },
    },
    ("POST", "/v1/order/orders/{}/submitcancel".format(ORDER_ID)): {
        "status": "ok", "data": ORDER_ID,
    },
}


class _MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method):
        parsed = urlsplit(self.path)
        path = parsed.path
        # Drain request body for POST so keep-alive connections stay healthy.
        if method == "POST":
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)

        if path == "/market/detail" and "symbol=bad" in (parsed.query or ""):
            self._reply({"status": "error", "err-code": "invalid-symbol",
                         "err-msg": "invalid symbol"})
            return

        payload = RESPONSES.get((method, path))
        if payload is None:
            self._reply({"status": "error", "err-code": "not-found",
                         "err-msg": "no mock for {} {}".format(method, path)})
            return
        self._reply(payload)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def log_message(self, *args):
        pass


class TestLocalEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.base_url = "http://127.0.0.1:{}".format(cls.port)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def _clients(self):
        return (
            MarketClient(url=self.base_url),
            TradeClient(api_key="test-key", secret_key="test-secret", url=self.base_url),
            AccountClient(api_key="test-key", secret_key="test-secret", url=self.base_url),
        )

    def test_market_data_round_trip(self):
        market, _, _ = self._clients()

        detail = market.get_market_detail("btcusdt")
        self.assertIsInstance(detail, MarketDetail)
        self.assertEqual(detail.amount, 1000.5)
        self.assertEqual(detail.close, 28950.0)

        tickers = market.get_market_tickers()
        self.assertEqual(len(tickers), 2)
        self.assertIsInstance(tickers[0], MarketTicker)
        self.assertEqual(tickers[0].symbol, "btcusdt")

        depth = market.get_pricedepth("btcusdt", DepthStep.STEP0)
        self.assertIsInstance(depth, PriceDepth)
        self.assertEqual(len(depth.bids), 2)
        self.assertEqual(depth.bids[0].price, 100.0)

        candles = market.get_candlestick("btcusdt", CandlestickInterval.MIN1, 1)
        self.assertEqual(len(candles), 1)
        self.assertIsInstance(candles[0], Candlestick)
        self.assertEqual(candles[0].open, 28900.0)

    def test_account_round_trip(self):
        _, _, account = self._clients()

        accounts = account.get_accounts()
        self.assertEqual(len(accounts), 2)
        self.assertIsInstance(accounts[0], Account)
        self.assertEqual(accounts[0].id, ACCOUNT_ID)

        balances = account.get_balance(ACCOUNT_ID)
        self.assertEqual(len(balances), 2)
        self.assertIsInstance(balances[0], Balance)

    def test_order_lifecycle_round_trip(self):
        _, trade, _ = self._clients()

        order_id = trade.create_order(
            symbol="btcusdt", account_id=ACCOUNT_ID,
            order_type=OrderType.BUY_LIMIT, amount=0.01,
            price=28900.0, source=OrderSource.API,
        )
        self.assertEqual(str(order_id), ORDER_ID)

        order = trade.get_order(int(ORDER_ID))
        self.assertIsInstance(order, Order)
        self.assertEqual(order.symbol, "btcusdt")
        self.assertEqual(order.state, "submitted")

        canceled = trade.cancel_order("btcusdt", int(ORDER_ID))
        self.assertEqual(str(canceled), ORDER_ID)

    def test_error_response_surfaces_as_exception(self):
        market, _, _ = self._clients()
        with self.assertRaises(HuobiApiException) as ctx:
            market.get_market_detail("bad")
        self.assertEqual(ctx.exception.error_code, HuobiApiException.EXEC_ERROR)


if __name__ == "__main__":
    unittest.main()
