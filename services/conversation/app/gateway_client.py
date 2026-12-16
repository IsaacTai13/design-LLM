"""Talk to Person B's gateway: POST /v1/chat, read the answer as a stream.

We always ask B for a stream ("stream": true), even though the spec's
default is false. Reason (W12 Break Scenario C): a long non-streaming
answer is silent for many seconds and a load balancer can cut it off.
With a stream, every new word keeps the connection alive.

This file turns B's replies into a simple list of events:
    GatewayEvent("delta",  text="Hello")     a piece of the answer
    GatewayEvent("status", data={...})       progress info (optional, ignored if absent)
    GatewayEvent("done",   data={...stats})  finished normally
    GatewayEvent("error",  error="<code>")   something went wrong

IMPORTANT (spec section 2): W12's gateway may send "done" AFTER "error".
We stop reading at the FIRST "error" or "done". So "error then done"
counts as an error, never as a finished answer.

Stopping: if the caller stops reading (user pressed Stop), the
"async with" block below closes the connection to B, and B can free the
model slot (spec: "cancel the upstream work").
"""
import json
from dataclasses import dataclass, field
from typing import AsyncIterator, Dict, List, Optional

import httpx

from . import config

# Error codes the spec defines. If B sends one of these, we keep it as is.
KNOWN_CODES = {
    "invalid_api_key",
    "context_overflow",
    "blocked",
    "rate_limited",
    "overloaded",
    "timeout",
}

# If B's body does not say which error it is, guess from the HTTP status.
STATUS_TO_CODE = {
    401: "invalid_api_key",
    429: "rate_limited",
    503: "overloaded",
    504: "timeout",
}


@dataclass
class GatewayEvent:
    kind: str                       # "delta" | "status" | "done" | "error"
    text: str = ""                  # for "delta"
    error: str = ""                 # for "error": one of our error codes
    detail: str = ""                # for "error": extra info for the logs
    data: Dict = field(default_factory=dict)  # the raw event from B


def _code_from_http(status: int, body: bytes) -> str:
    """Pick an error code for a non-200 reply that came BEFORE the stream."""
    try:
        code = json.loads(body).get("error", "")
    except (ValueError, AttributeError):
        code = ""
    if code in KNOWN_CODES:
        return code
    return STATUS_TO_CODE.get(status, "upstream_error")


def _code_from_stream(event: Dict) -> str:
    """Pick an error code for an error that came INSIDE the stream."""
    code = event.get("error", "")
    if code in KNOWN_CODES:
        return code
    # W12 sends {"type": "error", "error": "upstream", "status": 504, ...}
    status = event.get("status")
    if isinstance(status, int) and status in STATUS_TO_CODE:
        return STATUS_TO_CODE[status]
    return "upstream_error"


class GatewayClient:
    def __init__(self, base_url: str, http: Optional[httpx.AsyncClient] = None):
        self.base_url = base_url.rstrip("/")
        # One shared client = connections are reused between requests.
        self.http = http or httpx.AsyncClient()

    async def close(self):
        await self.http.aclose()

    async def stream_chat(
        self, messages: List[Dict[str, str]], api_key: str, max_tokens: int
    ) -> AsyncIterator[GatewayEvent]:
        # Exactly the fields the spec allows. No user_id, no conversation_id.
        body = {"messages": messages, "max_tokens": max_tokens, "stream": True}
        headers = {"X-API-Key": api_key}
        timeout = httpx.Timeout(
            connect=config.GATEWAY_CONNECT_TIMEOUT_S,
            read=config.GATEWAY_READ_TIMEOUT_S,
            write=10.0,
            pool=5.0,
        )

        try:
            async with self.http.stream(
                "POST", self.base_url + "/v1/chat", json=body, headers=headers, timeout=timeout
            ) as resp:
                # 1. B said no before starting (401, 400, 429, 503, 504 ...).
                if resp.status_code != 200:
                    raw = await resp.aread()
                    yield GatewayEvent(
                        "error",
                        error=_code_from_http(resp.status_code, raw),
                        detail="HTTP {}".format(resp.status_code),
                    )
                    return

                # 2. Read the stream line by line. Each event looks like:
                #    data: {"type": "delta", "text": "Hel"}
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue  # blank lines separate events
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        event = json.loads(payload)
                    except ValueError:
                        continue  # ignore a broken line instead of crashing

                    kind = event.get("type")
                    if kind == "delta":
                        yield GatewayEvent("delta", text=event.get("text", ""), data=event)
                    elif kind == "status":
                        yield GatewayEvent("status", data=event)
                    elif kind == "error":
                        yield GatewayEvent(
                            "error",
                            error=_code_from_stream(event),
                            detail=str(event.get("detail") or event.get("reason") or ""),
                            data=event,
                        )
                        return  # stop at the first error, ignore any later "done"
                    elif kind == "done":
                        yield GatewayEvent("done", data=event)
                        return
                    # Unknown event types are ignored on purpose, so B can add
                    # new ones later without breaking us.

                # 3. The stream ended without "done": the answer is unfinished.
                yield GatewayEvent("error", error="stream_interrupted", detail="no done event")

        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            yield GatewayEvent("error", error="gateway_unreachable", detail=type(exc).__name__)
        except httpx.ReadTimeout as exc:
            yield GatewayEvent("error", error="timeout", detail=type(exc).__name__)
        except (httpx.RemoteProtocolError, httpx.ReadError) as exc:
            yield GatewayEvent("error", error="stream_interrupted", detail=type(exc).__name__)
