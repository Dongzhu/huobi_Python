"""Generic contract checks across every model and service module.

These tests make sure that:
  * every module under ``huobi.model`` / ``huobi.service`` imports cleanly;
  * every model class can be constructed with its default state;
  * every model's ``print_object`` works on the default state;
  * every service class exposes the expected ``request``/``subscribe`` API.

They act as a cheap guard against broken imports and half-finished models.
"""
import contextlib
import importlib
import inspect
import io
import pkgutil
import unittest
from unittest import mock

import huobi.model
import huobi.service
from huobi.connection.restapi_sync_client import RestApiSyncClient


def _walk_modules(package):
    return [m.name for m in pkgutil.walk_packages(package.__path__, package.__name__ + ".")]


def _model_classes():
    for module_name in _walk_modules(huobi.model):
        module = importlib.import_module(module_name)
        for name, obj in inspect.getmembers(module, inspect.isclass):
            if obj.__module__ == module.__name__:
                yield module_name, name, obj


def _service_classes():
    for module_name in _walk_modules(huobi.service):
        module = importlib.import_module(module_name)
        for name, obj in inspect.getmembers(module, inspect.isclass):
            if obj.__module__ == module.__name__:
                yield module_name, name, obj


class TestModuleImports(unittest.TestCase):
    def test_all_model_modules_import(self):
        modules = _walk_modules(huobi.model)
        self.assertGreater(len(modules), 80)
        for module_name in modules:
            importlib.import_module(module_name)

    def test_all_service_modules_import(self):
        modules = _walk_modules(huobi.service)
        self.assertGreater(len(modules), 80)
        for module_name in modules:
            importlib.import_module(module_name)


class TestModelContract(unittest.TestCase):
    def test_models_construct_and_print(self):
        constructed = 0
        skipped = []
        with contextlib.redirect_stdout(io.StringIO()):
            for module_name, name, cls in _model_classes():
                try:
                    obj = cls()
                except TypeError:
                    # Model intentionally requires constructor arguments.
                    skipped.append("{}.{}".format(module_name, name))
                    continue
                except Exception as e:  # pragma: no cover - failure diagnostics
                    self.fail("{} could not be constructed: {!r}".format(name, e))

                print_object = getattr(obj, "print_object", None)
                if callable(print_object):
                    try:
                        print_object()
                    except Exception as e:  # pragma: no cover - failure diagnostics
                        self.fail("{} print_object failed: {!r}".format(name, e))
                constructed += 1

        # The vast majority of models must be default-constructible.
        self.assertGreater(constructed, 80, "constructed only %d models" % constructed)


class TestServiceContract(unittest.TestCase):
    def test_services_expose_request_or_subscribe(self):
        classes = list(_service_classes())
        self.assertGreater(len(classes), 80)
        for module_name, name, cls in classes:
            self.assertTrue(
                hasattr(cls, "request") or hasattr(cls, "subscribe"),
                "{}.{} exposes neither request() nor subscribe()".format(module_name, name),
            )

    @mock.patch.object(RestApiSyncClient, "request_process_post_batch", return_value=None)
    @mock.patch.object(RestApiSyncClient, "request_process", return_value=None)
    def test_request_services_build_channel_offline(self, mock_request, mock_batch):
        """Every REST service can build its channel/parse closure without network."""
        executed = 0
        failures = []
        for module_name, name, cls in _service_classes():
            if not hasattr(cls, "request"):
                continue
            try:
                # MagicMock params tolerate any key the child service reads.
                cls(mock.MagicMock()).request(
                    api_key="test-key", secret_key="test-secret",
                    url="https://api.huobi.pro",
                )
            except Exception as e:  # pragma: no cover - failure diagnostics
                failures.append("{}.{}: {!r}".format(module_name, name, e))
            else:
                executed += 1

        self.assertEqual(failures, [])
        self.assertGreater(executed, 70)


if __name__ == "__main__":
    unittest.main()
