# Break tests of 2026-12-16 (see docs/calibration/break-tests-2026-12-16.md). Run against a deployed stack: BREAK_ALB=http://<ALB DNS> python3 <script>.
# Uses the key of user "loadtest-1" from api_keys.json at the repo root; the key is never printed.
# Every 2 s: GET /debug/config and a 5-token chat, one log line each. Stops after argv[1] seconds.
import sys, time
from common import *
end = time.time() + float(sys.argv[1]); k = key(); t0 = time.time()
while time.time() < end:
    c = cfg(); ch = chat(5, 15, k)
    print(f"+{time.time()-t0:6.1f}s config={c} chat={ch}", flush=True)
    time.sleep(2)
