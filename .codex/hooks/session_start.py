import json
import sys
from pathlib import Path

event = json.load(sys.stdin)
cwd = Path(event.get("cwd", "."))
root = cwd
while root != root.parent and not (root / "AGENTS.md").is_file():
    root = root.parent
rules = root / "AGENTS.md"
skill = root / ".agents/skills/workspace-guardrails/SKILL.md"
harness_skill = root / ".agents/skills/vnpt-track2-harness/SKILL.md"
context = [f"VNPT Track 2 workspace: {root}"]
if rules.is_file():
    context.append("Follow workspace AGENTS.md.")
if skill.is_file():
    context.append("Follow .agents/skills/workspace-guardrails/SKILL.md and its Git deny list.")
if harness_skill.is_file():
    context.append("For harness changes, follow .agents/skills/vnpt-track2-harness/SKILL.md.")
print(
    json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": " ".join(context),
            }
        }
    )
)
