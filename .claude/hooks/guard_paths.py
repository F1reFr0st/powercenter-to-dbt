#!/usr/bin/env python3
"""PreToolUse hook: allow Edit/Write only inside the given project sub-directories.

Usage (from an agent's frontmatter):  guard_paths.py src [more_dirs...]
Reads the hook JSON on stdin; exit code 2 blocks the tool call and shows stderr to the agent.
"""

import json
import os
import sys
from pathlib import Path


def main() -> int:
    allowed = sys.argv[1:]
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0  # not a hook invocation we understand; do not block
    raw = (payload.get("tool_input") or {}).get("file_path")
    if not raw:
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".").resolve()
    target = Path(raw)
    if not target.is_absolute():
        target = Path(payload.get("cwd") or root) / target
    target = target.resolve()
    for name in allowed:
        if target.is_relative_to(root / name):
            return 0
    print(
        f"Blocked: this agent may only edit files under {', '.join(allowed) or '(nothing)'}/ "
        f"(tried {target}). Report the needed change to the orchestrator instead.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
