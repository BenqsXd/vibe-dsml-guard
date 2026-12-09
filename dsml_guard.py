"""Reject a reply whose text ends in tool-call markup that never became a tool call.

A ``post_llm`` hook for Mistral Vibe. The runtime hands the reply on stdin as
JSON and reads the decision on stdout. A ``deny`` decision makes the runtime
retry the response with the reason as feedback, so the turn continues instead
of ending with raw markup in the transcript.

Only fires when the reply carries no tool call at all: markup next to a real
tool call is left alone. Anything unexpected exits 0 with no output, which
accepts the reply — the hook can never wedge a turn.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
import time
from pathlib import Path

TAIL_CHARS = 600
MAX_DENIALS_PER_TURN = 4
STATE_TTL_SECONDS = 86400
STATE_DIR = Path(tempfile.gettempdir()) / "vibe-dsml-guard"

# The signature that ends these messages: a closing tag written with a fullwidth
# bar (U+FF5C), an ASCII bar, or no bar at all.
CLOSING_MARKUP = re.compile(
    r"</\s*(?:[|\uff5c]\s*DSML\s*[|\uff5c]\s*)?"
    r"(?:parameter|invoke|calls|tool_calls?|function_calls?)\s*>",
    re.IGNORECASE,
)

FEEDBACK = (
    "Your previous message ended in tool-call markup that Vibe could not execute, "
    "so no tool ran and the turn was about to end. Re-issue the action you described "
    "as a real tool call, using the tool interface only. Never write tool-call syntax "
    "into your reply text."
)

NOTICE = "Guard: the reply ended in tool-call markup with no tool call; asked for a retry."


def _denials_so_far(session_id: str, turn_id: str) -> int:
    """Denials already made for this turn, pruning state older than a day."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for stale in STATE_DIR.glob("*.json"):
            try:
                if now - stale.stat().st_mtime > STATE_TTL_SECONDS:
                    stale.unlink()
            except OSError:
                pass
        key = hashlib.sha256(f"{session_id}\0{turn_id}".encode("utf-8")).hexdigest()[:32]
        path = STATE_DIR / f"{key}.json"
        if not path.exists():
            return 0
        return int(json.loads(path.read_text(encoding="utf-8")).get("count", 0))
    except Exception:
        return 0


def _record_denial(session_id: str, turn_id: str, count: int) -> None:
    try:
        key = hashlib.sha256(f"{session_id}\0{turn_id}".encode("utf-8")).hexdigest()[:32]
        (STATE_DIR / f"{key}.json").write_text(
            json.dumps({"count": count + 1, "ts": time.time()}), encoding="utf-8"
        )
    except Exception:
        pass


def decide(payload: object) -> dict[str, str] | None:
    """The deny decision for a reply, or ``None`` to accept it."""
    if not isinstance(payload, dict):
        return None
    if payload.get("tool_calls"):
        return None

    text = payload.get("response_text") or ""
    if not isinstance(text, str):
        return None
    tail = text[-TAIL_CHARS:]
    if "DSML" not in tail and not CLOSING_MARKUP.search(tail):
        return None

    session_id = str(payload.get("session_id") or "")
    turn_id = str(payload.get("turn_id") or "")
    denials = _denials_so_far(session_id, turn_id)
    if denials >= MAX_DENIALS_PER_TURN:
        return None
    _record_denial(session_id, turn_id, denials)
    return {"decision": "deny", "reason": FEEDBACK, "system_message": NOTICE}


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    decision = decide(payload)
    if decision is not None:
        sys.stdout.write(json.dumps(decision, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
