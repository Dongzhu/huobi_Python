import gzip
import json
import threading
import unittest
from unittest import mock

from huobi.connection.impl.websocket_manage import WebsocketManage, websocket_connection_handler
from huobi.connection.impl.private_def import ConnectionState
from huobi.constant import ApiVersion
from huobi.exception.huobi_api_exception import HuobiApiException


class FakeRequest(object):
    def __init__(self, is_trading=False, api_version=ApiVersion.VERSION_V1,
                 subscription_handler=None, error_handler=None,
                 json_parser=None, update_callback=None, auto_close=False,
                 is_mbp_feed=False):
        self.is_trading = is_trading
        self.api_version = api_version
        self.subscription_handler = subscription_handler
        self.error_handler = error_handler
        self.json_parser = json_parser
        self.update_callback = update_callback
        self.auto_close = auto_close
        self.is_mbp_feed = is_mbp_feed


def make_manage(request=None, uri="wss://api.huobi.pro"):
    request = request or FakeRequest()
    return WebsocketManage("test_key", "test_secret", uri, request)


class TestWebsocketParsing(unittest.TestCase):
    def setUp(self):
        self.request = FakeRequest()
        self.manage = make_manage(self.request)
        self.connection = mock.Mock()
        self.manage.original_connection = self.connection

    def test_market_ping_gzip_sends_pong(self):
        payload = gzip.compress(json.dumps({"ping": 1609459200000}).encode())
        self.manage.on_message(payload)
        self.connection.send.assert_called_once_with('{"pong":1609459200000}')
        self.assertEqual(self.manage.state, ConnectionState.IDLE)

    def test_v1_trading_ping_sends_pong(self):
        self.manage.on_message(json.dumps({"op": "ping", "ts": 12345}))
        self.connection.send.assert_called_once_with('{"op":"pong","ts":12345}')

    def test_v2_ping_sends_pong(self):
        self.manage.on_message(json.dumps({"action": "ping", "data": {"ts": 999}}))
        self.connection.send.assert_called_once_with('{"action": "pong","data": {"ts": 999}}')

    def test_v2_ping_without_data_does_not_crash(self):
        self.manage.on_message(json.dumps({"action": "ping"}))
        self.connection.send.assert_called_once()

    def test_v2_push_invokes_callback(self):
        parsed = object()
        received = []
        self.request.json_parser = mock.Mock(return_value=parsed)
        self.request.update_callback = received.append
        self.manage.on_message(json.dumps({"action": "push", "data": {"symbol": "btcusdt"}}))
        self.request.json_parser.assert_called_once()
        self.assertEqual(received, [parsed])

    def test_v2_push_without_data_is_ignored(self):
        self.request.update_callback = mock.Mock()
        self.manage.on_message(json.dumps({"action": "push", "data": None}))
        self.request.update_callback.assert_not_called()

    def test_v1_notify_invokes_callback(self):
        received = []
        self.request.json_parser = lambda d: d
        self.request.update_callback = received.append
        self.manage.on_message(json.dumps({"op": "notify", "topic": "orders"}))
        self.assertEqual(received, [{"op": "notify", "topic": "orders"}])

    def test_channel_message_invokes_callback(self):
        received = []
        self.request.json_parser = lambda d: d
        self.request.update_callback = received.append
        self.manage.on_message(json.dumps({"ch": "market.btcusdt.detail", "tick": {}}))
        self.assertEqual(len(received), 1)

    def test_rep_message_invokes_callback(self):
        received = []
        self.request.json_parser = lambda d: d
        self.request.update_callback = received.append
        self.manage.on_message(json.dumps({"rep": "market.btcusdt.detail", "data": []}))
        self.assertEqual(len(received), 1)

    def test_error_status_invokes_error_handler(self):
        errors = []
        self.request.error_handler = errors.append
        self.manage.on_message(json.dumps({
            "status": "error", "err-code": "bad-request", "err-msg": "invalid symbol"}))
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], HuobiApiException)

    def test_non_numeric_err_code_does_not_crash(self):
        errors = []
        self.request.error_handler = errors.append
        # Regression: previously int("invalid.symbol") raised ValueError
        self.manage.on_message(json.dumps({"err-code": "invalid.symbol", "err-msg": "bad"}))
        self.assertEqual(len(errors), 1)

    def test_subscribe_ack_does_not_invoke_callback(self):
        self.request.update_callback = mock.Mock()
        self.manage.on_message(json.dumps({"action": "sub", "code": 200, "ch": "x"}))
        self.request.update_callback.assert_not_called()

    def test_v2_req_ack_invokes_subscription_handler(self):
        handler = mock.Mock()
        self.request.subscription_handler = handler
        self.manage.on_message(json.dumps({"action": "req", "code": 200}))
        handler.assert_called_once_with(self.manage)

    def test_v2_req_error_ack_ignored(self):
        handler = mock.Mock()
        self.request.subscription_handler = handler
        self.manage.on_message(json.dumps({"action": "req", "code": 500}))
        handler.assert_not_called()

    def test_invalid_json_invokes_error_handler(self):
        errors = []
        self.request.error_handler = errors.append
        self.manage.on_message("not-json")
        self.assertEqual(len(errors), 1)

    def test_invalid_binary_invokes_error_handler(self):
        errors = []
        self.request.error_handler = errors.append
        self.manage.on_message(b"\x00\x01\x02garbage")
        self.assertEqual(len(errors), 1)

    def test_unknown_message_type_invokes_error_handler(self):
        errors = []
        self.request.error_handler = errors.append
        self.manage.on_message(12345)
        self.assertEqual(len(errors), 1)

    def test_json_array_message_is_rejected(self):
        errors = []
        self.request.error_handler = errors.append
        self.manage.on_message(json.dumps([1, 2, 3]))
        self.assertEqual(len(errors), 1)

    def test_parser_exception_invokes_error_handler(self):
        errors = []
        self.request.error_handler = errors.append
        self.request.json_parser = mock.Mock(side_effect=RuntimeError("boom"))
        self.manage.on_message(json.dumps({"ch": "market.btcusdt.detail"}))
        self.assertEqual(len(errors), 1)

    def test_callback_exception_invokes_error_handler(self):
        errors = []
        self.request.error_handler = errors.append
        self.request.json_parser = lambda d: d
        self.request.update_callback = mock.Mock(side_effect=RuntimeError("boom"))
        self.manage.on_message(json.dumps({"ch": "market.btcusdt.detail"}))
        self.assertEqual(len(errors), 1)

    def test_auto_close_closes_connection(self):
        self.request.json_parser = lambda d: d
        self.request.update_callback = lambda d: None
        self.request.auto_close = True
        with mock.patch.object(self.manage, "close") as mock_close:
            self.manage.on_message(json.dumps({"ch": "market.btcusdt.detail"}))
            mock_close.assert_called_once()

    def test_unknown_dict_payload_is_ignored(self):
        self.request.update_callback = mock.Mock()
        self.manage.on_message(json.dumps({"foo": "bar"}))
        self.request.update_callback.assert_not_called()


class TestWebsocketEndpoints(unittest.TestCase):
    def test_market_url_for_api_host(self):
        manage = make_manage(FakeRequest(), uri="wss://api.huobi.pro")
        self.assertEqual(manage.url, "wss://api.huobi.pro/ws")

    def test_trading_url_for_api_host(self):
        manage = make_manage(FakeRequest(is_trading=True), uri="wss://api.huobi.pro")
        self.assertEqual(manage.url, "wss://api.huobi.pro/ws/v1")

    def test_mbp_url_for_api_host(self):
        manage = make_manage(FakeRequest(is_mbp_feed=True), uri="wss://api.huobi.pro")
        self.assertEqual(manage.url, "wss://api.huobi.pro/feed")

    def test_market_url_for_non_api_host(self):
        manage = make_manage(FakeRequest(), uri="wss://some-proxy.example.com")
        self.assertEqual(manage.url, "wss://some-proxy.example.com/api/ws")

    def test_mbp_url_for_non_api_host(self):
        manage = make_manage(FakeRequest(is_mbp_feed=True), uri="wss://some-proxy.example.com")
        self.assertEqual(manage.url, "wss://some-proxy.example.com/feed")

    def test_market_url_preserves_custom_port(self):
        # Regression: the port used to be dropped, silently connecting to 443.
        manage = make_manage(FakeRequest(), uri="wss://127.0.0.1:9443")
        self.assertEqual(manage.url, "wss://127.0.0.1:9443/api/ws")

    def test_ws_scheme_is_honored(self):
        manage = make_manage(FakeRequest(), uri="ws://127.0.0.1:9443")
        self.assertEqual(manage.url, "ws://127.0.0.1:9443/api/ws")

    def test_trading_url_preserves_custom_port(self):
        manage = make_manage(FakeRequest(is_trading=True), uri="wss://127.0.0.1:9443")
        self.assertEqual(manage.url, "wss://127.0.0.1:9443/ws/v1")


class TestModuleCallbacks(unittest.TestCase):
    def setUp(self):
        from huobi.connection.impl import websocket_manage as module
        self.module = module
        self.connection = object()
        self.manage = mock.Mock()
        module.websocket_connection_handler[self.connection] = self.manage

    def tearDown(self):
        self.module.websocket_connection_handler.pop(self.connection, None)

    def test_on_message_callback(self):
        self.module.on_message(self.connection, "payload")
        self.manage.on_message.assert_called_once_with("payload")

    def test_on_error_callback(self):
        self.module.on_error(self.connection, "err")
        self.manage.on_failure.assert_called_once_with("err")

    def test_on_close_callback(self):
        # websocket-client >= 1.x passes (ws, status_code, message)
        self.module.on_close(self.connection, 1000, "bye")
        self.manage.on_close.assert_called_once()

    def test_on_close_callback_for_unknown_connection(self):
        self.module.on_close(object(), 1000, "bye")  # Must not raise

    def test_on_message_callback_for_unknown_connection(self):
        self.module.on_message(object(), "payload")  # Must not raise

    def test_on_open_callback(self):
        self.module.on_open(self.connection)
        self.manage.on_open.assert_called_once_with(self.connection)

    @mock.patch("huobi.connection.impl.websocket_manage.websocket.WebSocketApp")
    def test_websocket_func_runs_forever(self, mock_app_cls):
        app = mock_app_cls.return_value
        app.run_forever.return_value = None
        manage = mock.Mock()
        manage.url = "wss://api.huobi.pro/ws"
        manage.state = ConnectionState.CONNECTED
        self.module.websocket_func(manage)
        app.run_forever.assert_called_once()
        self.assertEqual(manage.state, ConnectionState.IDLE)


class TestWebsocketLifecycle(unittest.TestCase):
    def setUp(self):
        self.request = FakeRequest()
        self.manage = make_manage(self.request)
        self.connection = mock.Mock()
        self.manage.original_connection = self.connection

    def test_send_without_connection_reports_error(self):
        errors = []
        self.request.error_handler = errors.append
        self.manage.original_connection = None
        self.manage.send("data")
        self.assertEqual(len(errors), 1)

    def test_close_is_idempotent(self):
        connection = mock.Mock()
        websocket_connection_handler[connection] = self.manage
        self.manage.original_connection = connection
        self.manage.close()
        self.assertEqual(self.manage.state, ConnectionState.CLOSED)
        self.assertIsNone(self.manage.original_connection)
        self.assertNotIn(connection, websocket_connection_handler)
        # Second close must not raise
        self.manage.close()

    def test_on_open_market_calls_subscription_handler(self):
        handler = mock.Mock()
        self.request.subscription_handler = handler
        self.manage.on_open(self.connection)
        handler.assert_called_once_with(self.manage)
        self.assertEqual(self.manage.state, ConnectionState.CONNECTED)

    def test_on_open_trading_v1_sends_auth(self):
        request = FakeRequest(is_trading=True, api_version=ApiVersion.VERSION_V1)
        manage = make_manage(request)
        manage.on_open(self.connection)
        self.connection.send.assert_called_once()
        auth = json.loads(self.connection.send.call_args[0][0])
        self.assertEqual(auth.get("op"), "auth")
        self.assertEqual(auth.get("AccessKeyId"), "test_key")

    def test_on_open_trading_v2_sends_auth(self):
        request = FakeRequest(is_trading=True, api_version=ApiVersion.VERSION_V2)
        manage = make_manage(request)
        manage.on_open(self.connection)
        auth = json.loads(self.connection.send.call_args[0][0])
        self.assertEqual(auth.get("action"), "req")
        self.assertEqual(auth.get("ch"), "auth")
        self.assertEqual(auth.get("params", {}).get("accessKey"), "test_key")

    def test_on_failure_closes_on_error(self):
        self.request.error_handler = mock.Mock()
        self.manage.on_failure("boom")
        self.assertEqual(self.manage.state, ConnectionState.CLOSED_ON_ERROR)

    def test_on_error_without_handler_does_not_raise(self):
        self.request.error_handler = None
        self.manage.on_error("something bad")

    def test_close_and_wait_reconnect_sets_timestamp(self):
        self.manage.original_connection = mock.Mock()
        with mock.patch("huobi.connection.impl.websocket_manage.get_current_timestamp",
                        return_value=1000):
            self.manage.close_and_wait_reconnect(5000)
        self.assertEqual(self.manage.state, ConnectionState.WAIT_RECONNECT)
        self.assertEqual(self.manage.reconnect_at, 6000)

    def test_re_connect_after_delay(self):
        self.manage.reconnect_at = 1000
        with mock.patch("huobi.connection.impl.websocket_manage.get_current_timestamp",
                        return_value=2000), \
                mock.patch.object(self.manage, "connect") as mock_connect:
            self.manage.re_connect()
            mock_connect.assert_called_once()

    def test_re_connect_before_delay_skipped(self):
        self.manage.reconnect_at = 5000
        with mock.patch("huobi.connection.impl.websocket_manage.get_current_timestamp",
                        return_value=2000), \
                mock.patch.object(self.manage, "connect") as mock_connect:
            self.manage.re_connect()
            mock_connect.assert_not_called()

    def test_connect_starts_thread_when_idle(self):
        with mock.patch("threading.Thread") as mock_thread:
            self.manage.connect()
            mock_thread.assert_called_once()
            mock_thread.return_value.start.assert_called_once()

    def test_connect_skipped_when_already_connected(self):
        self.manage.state = ConnectionState.CONNECTED
        with mock.patch("threading.Thread") as mock_thread:
            self.manage.connect()
            mock_thread.assert_not_called()


class TestWatchDogJob(unittest.TestCase):
    def setUp(self):
        from huobi.connection.impl.websocket_watchdog import WebSocketWatchDog
        self.WatchDog = WebSocketWatchDog
        self.patcher = mock.patch.object(WebSocketWatchDog, "start")
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def _watch_dog(self, **kwargs):
        dog = self.WatchDog(**kwargs)
        dog.websocket_manage_list = []
        return dog

    def _manage(self, state, auto_close=False, last_receive_time=0):
        manage = mock.Mock()
        manage.state = state
        manage.request.auto_close = auto_close
        manage.last_receive_time = last_receive_time
        return manage

    def test_auto_close_connection_is_skipped(self):
        from huobi.connection.impl.websocket_watchdog import watch_dog_job
        dog = self._watch_dog()
        manage = self._manage(ConnectionState.CONNECTED, auto_close=True)
        manage.close_and_wait_reconnect = mock.Mock()
        dog.websocket_manage_list = [manage]
        with mock.patch("huobi.connection.impl.websocket_watchdog.get_current_timestamp",
                        return_value=10 ** 13):
            watch_dog_job(dog)
        manage.close_and_wait_reconnect.assert_not_called()

    def test_heartbeat_timeout_reconnects(self):
        from huobi.connection.impl.websocket_watchdog import watch_dog_job
        dog = self._watch_dog(heart_beat_limit_ms=1000)
        manage = self._manage(ConnectionState.CONNECTED, last_receive_time=1000)
        dog.websocket_manage_list = [manage]
        with mock.patch("huobi.connection.impl.websocket_watchdog.get_current_timestamp",
                        return_value=5000), \
                mock.patch.object(dog, "wait_reconnect_millisecond", return_value=6000):
            watch_dog_job(dog)
        manage.close_and_wait_reconnect.assert_called_once_with(6000)

    def test_waiting_reconnect_triggers_connect(self):
        from huobi.connection.impl.websocket_watchdog import watch_dog_job
        dog = self._watch_dog()
        manage = self._manage(ConnectionState.WAIT_RECONNECT)
        dog.websocket_manage_list = [manage]
        watch_dog_job(dog)
        manage.re_connect.assert_called_once()

    def test_closed_on_error_reconnects(self):
        from huobi.connection.impl.websocket_watchdog import watch_dog_job
        dog = self._watch_dog(is_auto_connect=True)
        manage = self._manage(ConnectionState.CLOSED_ON_ERROR)
        dog.websocket_manage_list = [manage]
        watch_dog_job(dog)
        manage.close_and_wait_reconnect.assert_called_once_with(dog.reconnect_after_ms)

    def test_wait_reconnect_millisecond_has_minimum(self):
        dog = self._watch_dog(heart_beat_limit_ms=1000, reconnect_after_ms=1000)
        with mock.patch("huobi.connection.impl.websocket_watchdog.get_current_timestamp",
                        return_value=1234):
            self.assertEqual(dog.wait_reconnect_millisecond(), 2234)

    def test_shutdown_scheduler_not_running(self):
        dog = self._watch_dog()
        dog.shutdown()  # Scheduler never started; must not raise

    def test_shutdown_running_scheduler(self):
        dog = self._watch_dog()
        dog.scheduler = mock.Mock(running=True)
        dog.shutdown()
        dog.scheduler.shutdown.assert_called_once_with(wait=False)

    def test_on_connection_closed_ignores_unknown(self):
        dog = self._watch_dog()
        manage = mock.Mock()
        dog.on_connection_closed(manage)  # Must not raise


class TestWebSocketReqClient(unittest.TestCase):
    def setUp(self):
        from huobi.connection.websocket_req_client import WebSocketReqClient
        self.cls = WebSocketReqClient

    def test_defaults(self):
        client = self.cls()
        self.assertIsNone(client._WebSocketReqClient__api_key)
        self.assertIsNone(client._WebSocketReqClient__secret_key)
        self.assertIsNone(client._WebSocketReqClient__init_log)

    def test_init_log(self):
        client = self.cls(api_key="k", secret_key="s", init_log=True,
                          url="wss://api.huobi.pro")
        self.assertEqual(client._WebSocketReqClient__api_key, "k")
        self.assertEqual(client._WebSocketReqClient__secret_key, "s")
        self.assertEqual(client._WebSocketReqClient__uri, "wss://api.huobi.pro")

    def test_create_request_auto_close(self):
        client = self.cls()
        request = client.create_request(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock(),
                                        is_trade=True, is_mbp_feed=True)
        self.assertTrue(request.auto_close)
        self.assertTrue(request.is_trading)
        self.assertTrue(request.is_mbp_feed)
        self.assertIsNotNone(request.subscription_handler)
        self.assertIsNotNone(request.json_parser)
        self.assertIsNotNone(request.update_callback)
        self.assertIsNotNone(request.error_handler)

    @mock.patch("huobi.connection.websocket_req_client.WebsocketManage")
    def test_execute_subscribe_v1_connects(self, mock_manage_cls):
        client = self.cls(api_key="k", secret_key="s")
        client.execute_subscribe_v1(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        mock_manage_cls.return_value.connect.assert_called_once()
        request = mock_manage_cls.call_args[0][3]
        self.assertFalse(request.is_mbp_feed)

    @mock.patch("huobi.connection.websocket_req_client.WebsocketManage")
    def test_execute_subscribe_mbp_sets_flag(self, mock_manage_cls):
        client = self.cls(api_key="k", secret_key="s")
        client.execute_subscribe_mbp(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        mock_manage_cls.return_value.connect.assert_called_once()
        request = mock_manage_cls.call_args[0][3]
        self.assertTrue(request.is_mbp_feed)


class TestSubscribeClient(unittest.TestCase):
    def setUp(self):
        from huobi.connection.subscribe_client import SubscribeClient
        self.cls = SubscribeClient
        SubscribeClient._subscribe_watch_dog = None
        self.client = SubscribeClient(api_key="k", secret_key="s")

    def tearDown(self):
        self.cls._subscribe_watch_dog = None

    def test_create_request_fields(self):
        handler = mock.Mock()
        req = self.client.create_request(handler, lambda d: d, mock.Mock(), mock.Mock(), False)
        self.assertIs(req.subscription_handler, handler)
        self.assertFalse(req.is_trading)
        self.assertFalse(req.is_mbp_feed)
        self.assertFalse(req.auto_close)
        self.assertIsNotNone(req.json_parser)
        self.assertIsNotNone(req.update_callback)
        self.assertIsNotNone(req.error_handler)

    def test_create_request_v1_version(self):
        req = self.client.create_request_v1(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        self.assertEqual(req.api_version, ApiVersion.VERSION_V1)

    def test_create_request_v2_version(self):
        req = self.client.create_request_v2(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        self.assertEqual(req.api_version, ApiVersion.VERSION_V2)

    @mock.patch("huobi.connection.subscribe_client.WebsocketManage")
    @mock.patch("huobi.connection.subscribe_client.WebSocketWatchDog")
    def test_execute_subscribe_v1_connects(self, mock_watchdog_cls, mock_manage_cls):
        manager = mock_manage_cls.return_value
        self.client.execute_subscribe_v1(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        manager.connect.assert_called_once()
        mock_watchdog_cls.return_value.on_connection_created.assert_called_once_with(manager)

    @mock.patch("huobi.connection.subscribe_client.WebsocketManage")
    @mock.patch("huobi.connection.subscribe_client.WebSocketWatchDog")
    def test_execute_subscribe_v2_connects(self, mock_watchdog_cls, mock_manage_cls):
        manager = mock_manage_cls.return_value
        self.client.execute_subscribe_v2(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        manager.connect.assert_called_once()

    @mock.patch("huobi.connection.subscribe_client.WebsocketManage")
    @mock.patch("huobi.connection.subscribe_client.WebSocketWatchDog")
    def test_execute_subscribe_mbp_sets_feed_flag(self, mock_watchdog_cls, mock_manage_cls):
        self.client.execute_subscribe_mbp(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        request = mock_manage_cls.call_args[0][3]
        self.assertTrue(request.is_mbp_feed)

    @mock.patch("huobi.connection.subscribe_client.WebsocketManage")
    @mock.patch("huobi.connection.subscribe_client.WebSocketWatchDog")
    def test_unsubscribe_all_closes_connections(self, mock_watchdog_cls, mock_manage_cls):
        manager = mock_manage_cls.return_value
        self.client.execute_subscribe_v1(mock.Mock(), lambda d: d, mock.Mock(), mock.Mock())
        self.client.unsubscribe_all()
        manager.close.assert_called_once()
        mock_watchdog_cls.return_value.on_connection_closed.assert_called_once_with(manager)

    def test_shutdown_watch_dog_when_not_started(self):
        self.assertIsNone(self.cls._subscribe_watch_dog)
        self.cls.shutdown_watch_dog()  # Must not raise
        self.assertIsNone(self.cls._subscribe_watch_dog)

    @mock.patch("huobi.connection.subscribe_client.WebSocketWatchDog")
    def test_shutdown_watch_dog_stops_singleton(self, mock_watchdog_cls):
        watch_dog = self.cls.get_subscribe_watch_dog()
        self.cls.shutdown_watch_dog()
        watch_dog.shutdown.assert_called_once()
        self.assertIsNone(self.cls._subscribe_watch_dog)

    @mock.patch("huobi.connection.subscribe_client.WebSocketWatchDog")
    def test_watch_dog_is_lazy_singleton(self, mock_watchdog_cls):
        self.cls._subscribe_watch_dog = None
        first = self.cls.get_subscribe_watch_dog()
        second = self.cls.get_subscribe_watch_dog()
        self.assertIs(first, second)
        mock_watchdog_cls.assert_called_once()


if __name__ == "__main__":
    unittest.main()
