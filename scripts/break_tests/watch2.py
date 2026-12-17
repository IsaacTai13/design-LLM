# Break tests of 2026-12-16 (see docs/calibration/break-tests-2026-12-16.md). Run against a deployed stack: BREAK_ALB=http://<ALB DNS> python3 <script>.
# Uses the key of user "loadtest-1" from api_keys.json at the repo root; the key is never printed.
# Like watch.py, but ends 20 s after the first time 5 chats in a row are 200 again after a failure (max argv[1] s).
import sys, time
from common import *
end = time.time() + float(sys.argv[1]); k = key(); t0 = time.time(); seen_bad = False; ok_run = 0
while time.time() < end:
    c = cfg(); ch = chat(5, 20, k)
    print(f"+{time.time()-t0:6.1f}s config={c} chat={ch}", flush=True)
    good = ch[0] == 200
    if not good: seen_bad = True; ok_run = 0
    elif seen_bad: ok_run += 1
    if ok_run >= 5: break
    time.sleep(2)
