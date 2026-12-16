"""All settings for the conversation service, read from environment variables.

Why environment variables: the same code runs on a laptop and on AWS.
Only the values change, never the code.

The token numbers come from Shared-Specification section 3:
  total context 8,192 split into 4 slots = 2,048 tokens per slot
    - 1,536 for the messages WE (Person A) send
    -   256 for B's system prompt and chat template
    -   256 for the model's answer
"""
import os

# Where Person B's gateway lives. Default = our fake gateway on this laptop.
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:9000")

# PostgreSQL connection string: postgresql://user:password@host:port/database
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://conv:conv@127.0.0.1:5433/conversations"
)

# API key -> user mapping (stored as hashes, see auth.py).
# On AWS we pass the whole JSON in API_KEYS_JSON (from a secret).
# Locally we read the file at API_KEYS_FILE.
API_KEYS_JSON = os.getenv("API_KEYS_JSON", "")
API_KEYS_FILE = os.getenv("API_KEYS_FILE", "config/api_keys.json")

# Spec section 3: the messages we send must fit in 1,536 tokens.
MESSAGES_TOKEN_BUDGET = int(os.getenv("MESSAGES_TOKEN_BUDGET", "1536"))

# Spec section 2: max_tokens must be 1-256. We always ask for the maximum.
MAX_OUTPUT_TOKENS = int(os.getenv("MAX_OUTPUT_TOKENS", "256"))

# Memory strategy. Empty = "send as much recent history as fits the budget".
# A number N = "send at most the last N question/answer pairs".
# Used for the experiment "full history vs. last few turns".
_max_turns = os.getenv("HISTORY_MAX_TURNS", "").strip()
HISTORY_MAX_TURNS = int(_max_turns) if _max_turns else None

# How we choose history when the whole chat does not fit (see context.py):
#   "hybrid" (default) newest few pairs + older pairs relevant to the question
#   "recent"           newest pairs only (the original behaviour)
# Switching back needs no code change: set MEMORY_STRATEGY=recent.
MEMORY_STRATEGY = os.getenv("MEMORY_STRATEGY", "hybrid").strip()
if MEMORY_STRATEGY not in ("hybrid", "recent"):
    raise ValueError("MEMORY_STRATEGY must be 'hybrid' or 'recent'")

# In "hybrid": how many of the newest pairs are always kept first.
MEMORY_KEEP_RECENT = int(os.getenv("MEMORY_KEEP_RECENT", "2"))

# How long we wait for B.
#   connect: to open the connection
#   read:    the longest silence allowed between two pieces of the answer
GATEWAY_CONNECT_TIMEOUT_S = float(os.getenv("GATEWAY_CONNECT_TIMEOUT_S", "3"))
GATEWAY_READ_TIMEOUT_S = float(os.getenv("GATEWAY_READ_TIMEOUT_S", "120"))
