# VNPT Track 2 harness workspace

Agent import path: `agent:LopAgent`.

This is a first runnable scaffold. It sends the task instruction to the configured VNPT model, supports one `exec_task` tool, and writes response IDs/content to `trajectory.json` after every model response. Extend the tool layer for file transfer and screen interaction before using it on the full public task set.

## Local setup

Install the starter kit in its own directory as described in `kit/README.md`, then install this project into the same Python environment:

```bash
cd "/Users/tien/VNPT AI/kit"
python3 -m venv .venv
. .venv/bin/activate
pip install .
pip install -e "/Users/tien/VNPT AI/1chat1build"
```

Keep the team key in the kit's `.env.team`. Never copy it into this workspace.

Example task command from the kit directory:

```bash
export PYTHONPATH="/Users/tien/VNPT AI/1chat1build${PYTHONPATH:+:$PYTHONPATH}"
track2 run -p tasks/examples/d2.tra-nhieu-ma.s0004 \
  --agent-import-path agent:LopAgent
```

The first scaffold does not yet implement safe structured actions for every task family, file helpers, or GUI interaction. Review and extend those before running a public batch.

## Workspace guardrails

- Reusable skills live in `.agents/skills/workspace-guardrails/` and `.agents/skills/vnpt-track2-harness/`.
- `.codex/hooks.json` loads workspace rules at session start, denies blocked shell and file operations, formats and lints Python edits, and repeats the check before stopping.
- Install the optional development dependency with `pip install -e '.[dev]'` so Ruff is available to the hooks.
- Review and trust the project hooks in Codex's `/hooks` screen before relying on them; Codex only loads hooks from trusted project layers.

