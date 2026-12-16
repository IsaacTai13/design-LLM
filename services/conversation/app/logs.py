"""One tiny helper: print one JSON line per event.

JSON lines are easy to search in CloudWatch Logs later, e.g.
    { $.event = "turn_finished" && $.outcome = "failed" }

Never pass API keys or message text in here (spec section 2: keys must not
reach logs; message text is private user data).
"""
import json
import sys
import time


def log(**fields):
    fields["component"] = "conversation"
    fields["ts"] = round(time.time(), 3)
    print(json.dumps(fields, default=str), file=sys.stdout, flush=True)
