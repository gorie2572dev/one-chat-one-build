import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

event = json.load(sys.stdin)
root = Path(event.get("cwd", Path.cwd())).resolve()
ruff = shutil.which("ruff")
if ruff:
    ruff_cmd = [ruff]
elif importlib.util.find_spec("ruff"):
    ruff_cmd = [sys.executable, "-m", "ruff"]
else:
    print(
        json.dumps(
            {
                "decision": "block",
                "reason": "Ruff is required for final Python format and lint checks.",
            }
        )
    )
    raise SystemExit(0)

files = [
    str(path)
    for path in root.rglob("*.py")
    if not any(
        part == ".git" or part == "kit" or part.startswith(".venv") or part == "__pycache__"
        for part in path.parts
    )
]
if files:
    format_result = subprocess.run([*ruff_cmd, "format", *files], check=False)
    lint_result = subprocess.run([*ruff_cmd, "check", *files], check=False)
    if format_result.returncode or lint_result.returncode:
        print(
            json.dumps(
                {
                    "decision": "block",
                    "reason": "Final Ruff format or lint check failed. Fix findings before stopping.",
                }
            )
        )
        raise SystemExit(0)

print(json.dumps({"continue": True}))
