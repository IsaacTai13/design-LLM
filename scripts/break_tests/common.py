# Break tests of 2026-12-16 (see docs/calibration/break-tests-2026-12-16.md). Run against a deployed stack: BREAK_ALB=http://<ALB DNS> python3 <script>.
# Uses the key of user "loadtest-1" from api_keys.json at the repo root; the key is never printed.
# Shared helpers for the break tests: ALB url, one of our own keys (never printed), timed requests.
import json, os, time, urllib.request, urllib.error
ALB = os.environ["BREAK_ALB"].rstrip("/")  # the public URL is not stored in the repo
def key():
    d = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "api_keys.json")))
    return next(k for k, v in d.items() if v["user"].startswith("loadtest-1") and not v["revoked"])
def cfg(timeout=3):
    try:
        with urllib.request.urlopen(ALB + "/debug/config", timeout=timeout) as r:
            d = json.load(r); return r.status, d.get("busy"), d.get("queued")
    except urllib.error.HTTPError as e: return e.code, None, None
    except Exception as e: return type(e).__name__, None, None
def chat(max_tokens=5, timeout=120, k=None):
    body = json.dumps({"messages": [{"role": "user", "content": "Say hi."}], "max_tokens": max_tokens, "stream": False}).encode()
    req = urllib.request.Request(ALB + "/v1/chat", data=body, headers={"Content-Type": "application/json", "X-API-Key": k or key()})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: r.read(); code = r.status
    except urllib.error.HTTPError as e: code = e.code
    except Exception as e: code = type(e).__name__
    return code, round(time.time() - t, 2)
