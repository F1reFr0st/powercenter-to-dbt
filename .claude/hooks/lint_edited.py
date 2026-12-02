#!/usr/bin/env python3
"""PostToolUse hook: run ruff on the Python file that was just edited.

Exit code 2 feeds the lint output back to the agent so it fixes it immediately.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    raw = (payload.get("tool_input") or {}).get("file_path")
    if not raw or not raw.endswith(".py"):
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".").resolve()
    ruff = root / ".venv" / "bin" / "ruff"
    path = Path(raw)
    if not ruff.exists() or not path.exists() or not path.resolve().is_relative_to(root):
        return 0
    result = subprocess.run(
        [str(ruff), "check", "--quiet", str(path)], capture_output=True, text=True, cwd=root
    )
    if result.returncode != 0:
        print(f"ruff found problems in {path}:\n{result.stdout}{result.stderr}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
