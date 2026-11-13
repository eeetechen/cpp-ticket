from __future__ import annotations

import sys
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
root_text = str(ROOT)
if root_text not in sys.path:
    sys.path.insert(0, root_text)

os.environ.setdefault("BTB_SKIP_INITIAL_TIME_SYNC", "1")

try:
    from util.env_sanitize import sanitize_no_proxy_for_httpx

    sanitize_no_proxy_for_httpx()
except ImportError:  # pragma: no cover
    pass
