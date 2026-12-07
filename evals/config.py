"""Every tunable number lives here. Env vars only carry URLs, keys and paths."""

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Where gold sets and run reports live. CortexHost is public and reports quote
# memories, so this must point at a private location.
DATA_DIR = Path(os.environ.get("CORTEX_EVALS_DATA", REPO_ROOT.parent / "cortex-evals-data")).expanduser()

QDRANT_URL = os.environ.get("CORTEX_EVALS_QDRANT_URL", "").rstrip("/")
QDRANT_KEY = os.environ.get("CORTEX_EVALS_QDRANT_KEY", "")  # the READ-ONLY key
COLLECTION = os.environ.get("QDRANT_COLLECTION", "memories")
SCOPED_USER = os.environ.get("CORTEX_SCOPED_USER") or (
    f"{os.environ.get('CORTEX_TENANT_ID', '')}:{os.environ.get('CORTEX_USER_ID', '')}"
)
MCP_URL = os.environ.get("CORTEX_EVALS_MCP_URL", "")  # full connector URL incl. path secret
MCP_CLIENT_LABEL = "cortex-evals"

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
TZ = os.environ.get("CORTEX_TZ", "America/Denver")

# Judges. One pinned judge per eval keeps runs comparable; a run whose judge
# differs from the baseline is reported as not comparable.
JUDGES = {
    "staleness": {"backend": "anthropic", "model": "claude-haiku-5-5"},
    "answer_delta": {"backend": "anthropic", "model": "claude-opus-5-5"},
}
ANSWER_MODEL = "claude-sonnet-5-5"
OLLAMA_MODEL = "qwen3:8b"

# Retrieval
RETRIEVAL_KS = (5, 10)
RETRIEVAL_LIMIT = 10

# Duplicates
WINDOW_DAYS = 30
DUP_THRESHOLDS = (0.85, 0.90, 0.95)
DUP_HEADLINE = 0.90
NEIGHBORS = 5
NEIGHBOR_FLOOR = 0.80  # also the staleness band floor
CLUSTER_THRESHOLD = 0.90
TOP_CLUSTERS = 10
SAMPLE_CHARS = 200

# Staleness
STALE_BAND = (0.80, 0.97)  # >= 0.97 is a duplicate, not a conflict
STALE_MIN_GAP_DAYS = 7
STALE_MAX_PAIRS = 300
# Dated snapshots by design: a newer one always "supersedes" an older one, which is noise here.
STALE_SKIP_SOURCES = frozenset({
    "cortex-brief", "foresight", "chrome-history", "oura", "cortex-health",
    "x-digest", "calendar", "github", "finance", "photos",
})

# Answer delta
RECALL_K = 8
REFERENCE_K = 20

# Regression rules, in percentage points.
REGRESSION_RECALL10_DROP = 5.0
REGRESSION_DUP_RISE = 5.0

# Gold sampling: private-by-default sources stay out unless Jeff opts them in.
GOLD_SKIP_SOURCES = frozenset({"imessage", "cortex-health", "finance", "oura", "photos", "chrome-history"})
