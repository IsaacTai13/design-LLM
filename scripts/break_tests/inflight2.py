# Break tests of 2026-12-16 (see docs/calibration/break-tests-2026-12-16.md). Run against a deployed stack: BREAK_ALB=http://<ALB DNS> python3 <script>.
# Uses the key of user "loadtest-1" from api_keys.json at the repo root; the key is never printed.
# A 200-token answer (about 16 s): started before the gateway is stopped. Does the client still get it?
import time
from common import *
body = json.dumps({"messages": [{"role": "user", "content": "Write a long story about a cat."}], "max_tokens": 200, "stream": False}).encode()
req = urllib.request.Request(ALB + "/v1/chat", data=body, headers={"Content-Type": "application/json", "X-API-Key": key()})
t = time.time()
try:
    with urllib.request.urlopen(req, timeout=120) as r: n = len(r.read()); res = (r.status, n)
except urllib.error.HTTPError as e: res = (e.code, e.read()[:120])
except Exception as e: res = (type(e).__name__, str(e)[:100])
print(f"in-flight result after {time.time()-t:.1f}s:", res, flush=True)
