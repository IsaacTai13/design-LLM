# Break tests of 2026-12-16 (see docs/calibration/break-tests-2026-12-16.md). Run against a deployed stack: BREAK_ALB=http://<ALB DNS> python3 <script>.
# Uses the key of user "loadtest-1" from api_keys.json at the repo root; the key is never printed.
# B4: the client hangs up 2 s after sending. Does the gateway still hold the slot until the model finishes?
import threading, time
from common import *
k = key(); print("before:", cfg())
def abandon():
    body = json.dumps({"messages": [{"role": "user", "content": "Write a long story about a cat."}], "max_tokens": 200, "stream": False}).encode()
    req = urllib.request.Request(ALB + "/v1/chat", data=body, headers={"Content-Type": "application/json", "X-API-Key": k})
    try: urllib.request.urlopen(req, timeout=2)
    except Exception: pass   # timeout = the client leaves
ths = [threading.Thread(target=abandon) for _ in range(4)]
t0 = time.time(); [t.start() for t in ths]; [t.join() for t in ths]
print(f"+{time.time()-t0:4.1f}s 4 clients left. config:", cfg())
t1 = time.time(); r = chat(5, 120, k); print(f"+{time.time()-t0:4.1f}s a normal 5-token request while the 4 left: {r}")
for i in range(40):
    c = cfg(); print(f"+{time.time()-t0:5.1f}s config={c}", flush=True)
    if c[1] == 0 and c[2] == 0: break
    time.sleep(2)
print("after:", cfg(), " normal request:", chat(5, 60, k))
