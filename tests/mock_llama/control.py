"""MockControl: the only writer of the mock's counters and settings.

Tests set ``mode``, ``tokens_per_reply``, ``hold_after_tokens``,
``fail_status`` and ``break_next`` (the next reply sends its first
``hold_after_tokens`` tokens, or none, then drops the connection) directly, read the counters, call ``release(n)`` to let held
requests finish and ``wait_until(pred, timeout)`` to wait without sleeping.
"""
import threading


class MockControl:
    def __init__(self):
        self.cond = threading.Condition()
        self.reset()

    def reset(self):
        with self.cond:
            self.mode = "hold"  # 'hold' (default) or 'auto'
            self.tokens_per_reply = 4
            self.hold_after_tokens = None
            self.fail_status = None
            self.break_next = False
            self.tokenize_calls = 0
            self.in_flight = 0
            self.completed = 0
            self.upstream_disconnects = 0
            self.requests_seen = []  # [{"path", "headers", "body"}]
            self._permits = 0
            self.cond.notify_all()

    # ---- used by tests
    def release(self, n=1):
        """Let up to ``n`` held completion requests continue."""
        with self.cond:
            self._permits += n
            self.cond.notify_all()

    def wait_until(self, predicate, timeout=10.0):
        """Block until ``predicate()`` is true or ``timeout`` passes; returns its last value."""
        with self.cond:
            return self.cond.wait_for(predicate, timeout=timeout)

    # ---- used by the server threads
    def record_request(self, path, headers, body):
        with self.cond:
            self.requests_seen.append({"path": path, "headers": dict(headers), "body": body})
            self.cond.notify_all()

    def count_tokenize(self):
        with self.cond:
            self.tokenize_calls += 1
            self.cond.notify_all()

    def begin(self):
        with self.cond:
            self.in_flight += 1
            self.cond.notify_all()

    def finish(self, completed):
        with self.cond:
            self.in_flight -= 1
            if completed:
                self.completed += 1
            else:
                self.upstream_disconnects += 1
            self.cond.notify_all()

    def take_permit(self, peer_gone, poll_s=0.02):
        """Wait for a release permit (or 'auto' mode). Returns False if the peer went away."""
        with self.cond:
            while True:
                if self.mode == "auto":
                    return True
                if self._permits > 0:
                    self._permits -= 1
                    return True
                if peer_gone():
                    return False
                self.cond.wait(poll_s)

    def take_break(self):
        """True once after a test set ``break_next``: this reply must break off mid-answer."""
        with self.cond:
            hit, self.break_next = self.break_next, False
            return hit

    def snapshot(self):
        with self.cond:
            return {
                "mode": self.mode,
                "tokens_per_reply": self.tokens_per_reply,
                "hold_after_tokens": self.hold_after_tokens,
                "fail_status": self.fail_status,
                "in_flight": self.in_flight,
            }
