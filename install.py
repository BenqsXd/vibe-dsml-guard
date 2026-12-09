"""Install the dsml-guard post_llm hook into a Vibe configuration.

Copies ``dsml_guard.py`` into ``<vibe-home>/hooks/`` and appends one ``[[hooks]]``
entry to ``<vibe-home>/hooks.toml``, keeping a timestamped backup of that file.
The entry is written between marker comments so ``--uninstall`` can remove
exactly what this script added.

Run ``python install.py`` — or ``python install.py --vibe-home /path/to/.vibe``
to target another configuration.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from pathlib import Path

HOOK_NAME = "dsml-guard-post-llm"
MARK_BEGIN = "# >>> dsml-guard (managed by install.py)"
MARK_END = "# <<< dsml-guard"
DESCRIPTION = "Retry a reply whose tool call arrived as text markup"


def _shell_quote(value: str) -> str:
    return '"' + value + '"'


def _toml_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _block(python_exe: str, script: Path) -> str:
    command = f"{_shell_quote(python_exe)} {_shell_quote(script.as_posix())}"
    return "\n".join(
        [
            MARK_BEGIN,
            "[[hooks]]",
            f"name = {_toml_quote(HOOK_NAME)}",
            'type = "post_llm"',
            f"command = {_toml_quote(command)}",
            "timeout = 10.0",
            f"description = {_toml_quote(DESCRIPTION)}",
            MARK_END,
        ]
    )


def _declared_names(text: str) -> list[str]:
    try:
        import tomllib
    except ModuleNotFoundError:
        return [HOOK_NAME] if f'name = "{HOOK_NAME}"' in text else []
    try:
        data = tomllib.loads(text)
    except Exception:
        return []
    hooks = data.get("hooks")
    if not isinstance(hooks, list):
        return []
    return [h["name"] for h in hooks if isinstance(h, dict) and isinstance(h.get("name"), str)]


def _backup(config: Path) -> Path | None:
    if not config.exists():
        return None
    target = config.parent / f"{config.name}.bak-dsml-guard-{int(time.time())}"
    shutil.copyfile(config, target)
    return target


def install(vibe_home: Path, python_exe: str) -> int:
    source = Path(__file__).resolve().with_name("dsml_guard.py")
    hooks_dir = vibe_home / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    script = hooks_dir / "dsml_guard.py"
    shutil.copyfile(source, script)

    config = vibe_home / "hooks.toml"
    text = config.read_text(encoding="utf-8") if config.exists() else ""
    block = _block(python_exe, script)

    if re.search(re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END), text, re.S):
        updated = re.sub(
            re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END), block, text, count=1, flags=re.S
        )
        config.write_text(updated, encoding="utf-8")
        print(f"Updated the dsml-guard entry in {config}")
        return 0

    if HOOK_NAME in _declared_names(text):
        print(f"{config} already declares a hook named {HOOK_NAME!r}; leaving it untouched.")
        print(f"The hook script is at {script}")
        return 0

    backup = _backup(config)
    if text.strip():
        prefix = text if text.endswith("\n") else text + "\n"
        prefix += "\n"
    else:
        prefix = ""
    config.write_text(f"{prefix}{block}\n", encoding="utf-8")
    if backup is not None:
        print(f"Backed up {config.name} to {backup.name}")
    print(f"Added the dsml-guard entry to {config}")
    print(f"Installed the hook script at {script}")
    print(f"Hook command runs: {python_exe}")
    print("Open a new Vibe session for the hook to load.")
    return 0


def uninstall(vibe_home: Path) -> int:
    config = vibe_home / "hooks.toml"
    script = vibe_home / "hooks" / "dsml_guard.py"

    if config.exists():
        text = config.read_text(encoding="utf-8")
        managed = re.search(re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END) + r"\n?", text, re.S)
        if managed:
            updated = re.sub(
                re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END) + r"\n?", "", text, count=1, flags=re.S
            )
            updated = re.sub(r"\n{3,}", "\n\n", updated).rstrip("\n") + "\n" if updated.strip() else ""
            backup = _backup(config)
            config.write_text(updated, encoding="utf-8")
            if backup is not None:
                print(f"Backed up {config.name} to {backup.name}")
            print(f"Removed the dsml-guard entry from {config}")
        elif HOOK_NAME in _declared_names(text):
            print(
                f"{config} declares {HOOK_NAME!r} outside the managed block, so it was "
                "added by hand and is left as it is. Delete that [[hooks]] entry to remove it."
            )
            return 1
        else:
            print(f"No dsml-guard entry in {config}")

    if script.exists():
        script.unlink()
        print(f"Removed {script}")
    print("Open a new Vibe session for the change to take effect.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Install the dsml-guard post_llm hook for Vibe.")
    parser.add_argument(
        "--vibe-home",
        type=Path,
        default=Path.home() / ".vibe",
        help="Vibe configuration directory (default: ~/.vibe)",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Interpreter the hook command uses (default: this interpreter)",
    )
    parser.add_argument("--uninstall", action="store_true", help="Remove the hook and its entry")
    args = parser.parse_args()

    vibe_home = args.vibe_home.expanduser().resolve()
    if args.uninstall:
        return uninstall(vibe_home)
    return install(vibe_home, args.python)


if __name__ == "__main__":
    sys.exit(main())
