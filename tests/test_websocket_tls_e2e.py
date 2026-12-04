"""Offline TLS WebSocket end-to-end closed loop.

Starts a real WSS server (self-signed certificate, generated at test time) on
127.0.0.1 and drives the SDK through the complete WebSocket path:

    WebsocketManage -> websocket-client -> TLS handshake -> subscribe ->
    gzip ping/pong -> gzip push -> json_parser -> update_callback

No external network or API credentials are required.
"""
import asyncio
import gzip
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from huobi.connection.impl.websocket_manage import WebsocketManage
from huobi.constant import ApiVersion

try:  # websockets >= 13
    from websockets.asyncio.server import serve
except ImportError:  # pragma: no cover - older websockets
    from websockets.server import serve


class FakeRequest(object):
    def __init__(self, subscription_handler=None, update_callback=None,
                 error_handler=None, json_parser=None):
        self.is_trading = False
        self.is_mbp_feed = False
        self.api_version = ApiVersion.VERSION_V2
        self.subscription_handler = subscription_handler
        self.update_callback = update_callback
        self.error_handler = error_handler
        self.json_parser = json_parser
        self.auto_close = False


class TlsWebSocketServer(object):
    def __init__(self, cert_file, key_file):
        self.cert_file = cert_file
        self.key_file = key_file
        self.port = None
        self.error = None
        self.connected = threading.Event()
        self.got_subscribe = threading.Event()
        self.got_pong = threading.Event()
        self.ready = threading.Event()
        self._loop = None
        self._stop_event = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        if not self.ready.wait(10):
            raise RuntimeError("TLS WebSocket server failed to start")

    def stop(self):
        if self._loop is not None and self._stop_event is not None:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        self._thread.join(timeout=5)

    def _run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._loop.close()

    async def _main(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert_file, self.key_file)
        self._stop_event = asyncio.Event()
        async with serve(self._handler, "127.0.0.1", 0, ssl=context) as server:
            self.port = server.sockets[0].getsockname()[1]
            self.ready.set()
            await self._stop_event.wait()

    async def _handler(self, websocket, *args):
        self.connected.set()
        try:
            await asyncio.wait_for(websocket.recv(), timeout=5)  # subscribe frame
            self.got_subscribe.set()

            await websocket.send(gzip.compress(json.dumps({"ping": 111}).encode()))
            pong = await asyncio.wait_for(websocket.recv(), timeout=5)
            if isinstance(pong, bytes):
                pong = pong.decode("utf-8")
            if json.loads(pong).get("pong") == 111:
                self.got_pong.set()

            await websocket.send(gzip.compress(json.dumps({
                "ch": "market.btcusdt.detail",
                "ts": 1609459200000,
                "tick": {"symbol": "btcusdt", "amount": 1.0, "close": 28950.0},
            }).encode()))
            await asyncio.sleep(0.5)
        except Exception as e:  # pragma: no cover - diagnostics only
            self.error = e


@unittest.skipUnless(shutil.which("openssl"), "openssl binary is required")
class TestWebsocketTlsEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="huobi-wss-")
        cls.cert_file = os.path.join(cls.tmpdir, "cert.pem")
        cls.key_file = os.path.join(cls.tmpdir, "key.pem")
        result = subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", cls.key_file, "-out", cls.cert_file,
             "-days", "1", "-subj", "/CN=127.0.0.1"],
            capture_output=True,
        )
        if result.returncode != 0:
            shutil.rmtree(cls.tmpdir, ignore_errors=True)
            raise unittest.SkipTest("failed to generate self-signed certificate")

        cls.server = TlsWebSocketServer(cls.cert_file, cls.key_file)
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_subscribe_ping_pong_and_push(self):
        received = []
        push_event = threading.Event()
        errors = []

        def on_subscribe(manage):
            manage.send(json.dumps({"sub": "market.btcusdt.detail", "id": "test-1"}))

        def on_update(data):
            received.append(data)
            push_event.set()

        request = FakeRequest(
            subscription_handler=on_subscribe,
            update_callback=on_update,
            error_handler=errors.append,
            json_parser=lambda d: d,
        )
        manage = WebsocketManage(
            "test-key", "test-secret",
            "wss://127.0.0.1:{}".format(self.server.port), request,
        )
        try:
            manage.connect()

            self.assertTrue(self.server.connected.wait(10), "client never connected")
            self.assertTrue(self.server.got_subscribe.wait(10), "subscribe frame not received")
            self.assertTrue(self.server.got_pong.wait(10), "client did not answer gzip ping")
            self.assertTrue(push_event.wait(10), "push message not delivered")

            self.assertEqual(errors, [])
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0]["ch"], "market.btcusdt.detail")
            self.assertEqual(received[0]["tick"]["symbol"], "btcusdt")
            self.assertIsNone(self.server.error)
        finally:
            manage.close()


if __name__ == "__main__":
    unittest.main()
