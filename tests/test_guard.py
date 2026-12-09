"""Tests for the dsml-guard hook and its installer. Standard library only.

Run with ``python tests/test_guard.py``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "dsml_guard.py"
INSTALLER = ROOT / "install.py"
HOOK_NAME = "dsml-guard-post-llm"

# Exactly the bytes a DeepSeek model served through the Mistral API left in a
# reply: fullwidth bars (U+FF5C) and a space before two of the three closers.
RESIDUE = (
    "**Master is `f60c5285`** \u2014 round 36 and its close documents are both on "
    "master. Writing the handoff block.\n\n"
    "</\uff5cDSML\uff5cparameter>\n"
    "</\uff5cDSML\uff5cinvoke>\n"
    "</\uff5cDSML\uff5ccalls>"
)

failures: list[str] = []
passes = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global passes
    if condition:
        passes += 1
        print(f"PASS  {label}")
    else:
        failures.append(label)
        print(f"FAIL  {label}{(' :: ' + detail) if detail else ''}")


def run_hook(payload: object, raw: bytes | None = None) -> tuple[int, str]:
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=raw if raw is not None else json.dumps(payload).encode("utf-8"),
        capture_output=True,
    )
    return proc.returncode, proc.stdout.decode("utf-8", "replace").strip()


def decision_of(stdout: str) -> str | None:
    if not stdout:
        return None
    try:
        return json.loads(stdout).get("decision")
    except Exception:
        return "unparsable"


def turn() -> dict[str, str]:
    token = uuid.uuid4().hex
    return {"session_id": f"s-{token}", "turn_id": f"t-{token}", "tool_calls": [], "finish_reason": "stop"}


def test_hook() -> None:
    code, out = run_hook({**turn(), "response_text": RESIDUE})
    check("residue with no tool call is denied", code == 0 and decision_of(out) == "deny", out[:120])

    code, out = run_hook({**turn(), "response_text": "Merged slice 1. The gate passed."})
    check("clean reply is accepted", code == 0 and out == "", out[:120])

    code, out = run_hook(
        {
            **turn(),
            "response_text": RESIDUE,
            "tool_calls": [{"tool_name": "file_system.bash", "tool_call_id": "x", "tool_input": {}}],
            "finish_reason": "tool_call",
        }
    )
    check("residue beside a real tool call is accepted", code == 0 and out == "", out[:120])

    code, out = run_hook(
        {**turn(), "response_text": "I will invoke the helper and read the parameter table."}
    )
    check("prose mentioning invoke/parameter is accepted", code == 0 and out == "", out[:120])

    code, out = run_hook({**turn(), "response_text": "Writing it now.\n\n</｜DSML｜calls>"})
    check("ASCII-bar residue is denied", code == 0 and decision_of(out) == "deny", out[:120])

    code, out = run_hook({**turn(), "response_text": "Now the fix.\n\n</tool_call>"})
    check("generic closing markup is denied", code == 0 and decision_of(out) == "deny", out[:120])

    code, out = run_hook(
        {**turn(), "response_text": 'Here is the XML:\n\n<root><invoke name="x"/></root>'}
    )
    check("unrelated XML is accepted", code == 0 and out == "", out[:120])

    code, out = run_hook(None, raw=b"not json")
    check("malformed stdin accepts quietly", code == 0 and out == "", out[:120])

    payload = {**turn(), "response_text": RESIDUE}
    sequence = [bool(run_hook(payload)[1]) for _ in range(6)]
    check(
        "one turn is denied at most four times",
        sequence == [True, True, True, True, False, False],
        str(sequence),
    )


def read_toml(path: Path) -> dict:
    import tomllib

    return tomllib.loads(path.read_text(encoding="utf-8"))


def test_installer() -> None:
    import tomllib

    work = Path(tempfile.mkdtemp(prefix="dsml-guard-test-"))
    try:
        vibe_home = work / ".vibe"
        code, _ = run_installer(vibe_home)
        config = vibe_home / "hooks.toml"
        script = vibe_home / "hooks" / "dsml_guard.py"
        check("installer exits 0", code == 0)
        check("installer copies the hook", script.is_file())
        names = [h["name"] for h in read_toml(config).get("hooks", [])]
        check("installer writes one hook entry", names == [HOOK_NAME], str(names))
        entry = read_toml(config)["hooks"][0]
        check(
            "entry carries the expected keys",
            entry.get("type") == "post_llm" and "dsml_guard.py" in entry.get("command", ""),
            json.dumps(entry),
        )
        check("entry is valid TOML", tomllib.loads(config.read_text(encoding="utf-8")) is not None)

        run_installer(vibe_home)
        names = [h["name"] for h in read_toml(config).get("hooks", [])]
        check("second install does not duplicate", names == [HOOK_NAME], str(names))

        run_installer(vibe_home, "--uninstall")
        remaining = read_toml(config).get("hooks", [])
        check("uninstall removes the entry", remaining == [], str(remaining))
        check("uninstall removes the script", not script.exists())

        code, _ = run_installer(vibe_home, "--uninstall")
        check("uninstall on a clean config exits 0", code == 0)

        # A hand-written entry must never be duplicated or silently deleted.
        manual = work / "manual"
        manual.mkdir()
        hand = (
            "[[hooks]]\n"
            f'name = "{HOOK_NAME}"\n'
            'type = "post_llm"\n'
            'command = "python /tmp/dsml_guard.py"\n'
        )
        (manual / "hooks.toml").write_text(hand, encoding="utf-8")
        run_installer(manual)
        text = (manual / "hooks.toml").read_text(encoding="utf-8")
        check("hand-written entry is not duplicated", text.count(HOOK_NAME) == 1, text)
        code, _ = run_installer(manual, "--uninstall")
        check("uninstall refuses to touch a hand-written entry", code == 1)
        check(
            "hand-written entry survives",
            HOOK_NAME in (manual / "hooks.toml").read_text(encoding="utf-8"),
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_installer(vibe_home: Path, *extra: str) -> tuple[int, str]:
    proc = subprocess.run(
        [
            sys.executable,
            str(INSTALLER),
            "--vibe-home",
            str(vibe_home),
            "--python",
            "/usr/bin/python3",
            *extra,
        ],
        capture_output=True,
    )
    return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace")


def main() -> int:
    test_hook()
    test_installer()
    print(f"\n{passes} passed, {len(failures)} failed")
    if failures:
        for name in failures:
            print(f"  failed: {name}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
