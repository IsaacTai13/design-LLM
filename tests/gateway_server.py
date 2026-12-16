"""Run the gateway (services/gateway/main.py) with uvicorn on a free port in a thread.

main.py reads its env vars at import time, so every start loads a fresh copy
of the module after the caller has set the environment.
"""
import importlib.util
import socket
import sys
import threading
from pathlib import Path

import uvicorn

MAIN_PY = Path(__file__).resolve().parent.parent / "services" / "gateway" / "main.py"


def load_gateway_module(name="gateway_main_under_test"):
    spec = importlib.util.spec_from_file_location(name, str(MAIN_PY))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class _Server(uvicorn.Server):
    def __init__(self, config, ready):
        super().__init__(config)
        self._ready = ready

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        self._ready.set()


class GatewayServer:
    def __init__(self, module):
        self.module = module
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        self.base_url = "http://127.0.0.1:%d" % self.port
        config = uvicorn.Config(module.app, log_level="warning", lifespan="on")
        self._ready = threading.Event()
        self._server = _Server(config, self._ready)
        self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [sock]}, daemon=True)
        self._sock = sock
        self._thread.start()
        if not self._ready.wait(timeout=15):
            raise RuntimeError("gateway did not start")

    def stop(self):
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self._sock.close()
