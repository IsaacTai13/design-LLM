"""Makes the shared fixtures (mock_llama, api_keys, gateway, client) available
to every test under tests/; they are defined in tests/fixtures_plugin.py."""
import importlib

import pytest

# Register before importing so pytest still rewrites asserts in the plugin.
pytest.register_assert_rewrite("tests.fixtures_plugin")
_plugin = importlib.import_module("tests.fixtures_plugin")

TEST_KEYS = _plugin.TEST_KEYS
mock_llama = _plugin.mock_llama
api_keys = _plugin.api_keys
gateway = _plugin.gateway
client = _plugin.client
