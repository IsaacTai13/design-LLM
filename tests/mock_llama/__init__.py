"""Controllable stand-in for llama-server, used by every test instead of a real model."""
from tests.mock_llama.control import MockControl
from tests.mock_llama.server import MockLlama, start_mock_llama

__all__ = ["MockControl", "MockLlama", "start_mock_llama"]
