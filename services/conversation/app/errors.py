"""Error codes and the friendly text we show the user for each one.

The codes for B's errors come from Shared-Specification section 4.
Our own codes (question_too_long, not_found, ...) are only between
this service and the browser.
"""


class ApiError(Exception):
    """Raise this anywhere in a route to send a clean JSON error.

    The browser gets:  {"error": "<code>", "message": "<friendly text>"}
    """

    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message or user_message(code)


# What we tell the user for each error code.
USER_MESSAGES = {
    # --- Errors that come from Person B's gateway (spec section 4) ---
    "invalid_api_key": "Your API key is missing, wrong, or revoked. Please enter it again.",
    "context_overflow": "This message is too long for the model, even with less history. Please shorten it.",
    "blocked": "This request was blocked by the safety filter.",
    "rate_limited": "You have used up your quota for now. Please try again later.",
    "overloaded": "The system is busy right now. Please try again in a moment.",
    "timeout": "The model took too long to answer. You can retry.",
    # --- Problems while the answer is streaming ---
    "stream_interrupted": "The answer was cut off before it finished.",
    "cancelled": "You stopped this answer.",
    "gateway_unreachable": "Cannot reach the model service.",
    "upstream_error": "The model service returned an error.",
    # --- Our own checks ---
    "question_too_long": "Your message is too long for the model. Please shorten it.",
    "empty_message": "Please type a message first.",
    "not_found": "Conversation not found.",
    "already_in_progress": "This message is still being answered.",
    "server_restart": "The server restarted before this answer finished.",
    "internal_error": "Something went wrong on our side.",
}


def user_message(code):
    """Friendly text for an error code (or a generic one if we do not know it)."""
    if not code:
        return ""
    return USER_MESSAGES.get(code, "Something went wrong ({}).".format(code))
