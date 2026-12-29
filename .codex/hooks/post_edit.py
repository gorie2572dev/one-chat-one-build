import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

event = json.load(sys.stdin)
payload = event.get("tool_input", {})
cwd = Path(event.get("cwd", ".")).resolve()
paths: set[Path] = set()
for key in ("file_path", "path", "absolute_path"):
    value = payload.get(key)
    if isinstance(value, str):
        candidate = Path(value)
        paths.add(candidate if candidate.is_absolute() else cwd / candidate)
for value in payload.get("files", []) if isinstance(payload.get("files"), list) else []:
    if isinstance(value, str):
        candidate = Path(value)
        paths.add(candidate if candidate.is_absolute() else cwd / candidate)

patch = "\n".join(value for value in payload.values() if isinstance(value, str))
for match in re.finditer(
    r"(?m)^(?:\*\*\* (?:Add|Update|Delete) File: |\+\+\+ b/)([^\s\r\n]+)", patch
):
    candidate = Path(match.group(1))
    paths.add(candidate if candidate.is_absolute() else cwd / candidate)

python_files = sorted(str(path) for path in paths if path.suffix == ".py" and path.is_file())
if not python_files:
    sys.exit(0)

ruff = shutil.which("ruff")
if ruff:
    ruff_cmd = [ruff]
elif importlib.util.find_spec("ruff"):
    ruff_cmd = [sys.executable, "-m", "ruff"]
else:
    print("Ruff is required to format and lint edited Python files.", file=sys.stderr)
    sys.exit(2)

format_result = subprocess.run([*ruff_cmd, "format", *python_files], check=False)
lint_result = subprocess.run([*ruff_cmd, "check", *python_files], check=False)
if format_result.returncode or lint_result.returncode:
    print("Ruff format or lint failed for edited Python files.", file=sys.stderr)
    sys.exit(2)
