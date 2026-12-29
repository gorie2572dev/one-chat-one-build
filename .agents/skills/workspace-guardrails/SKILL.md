---
name: workspace-guardrails
description: Apply 1chat1build command, Git, Supabase, and Python edit guardrails when changing this workspace or running local tools.
---

# Workspace guardrails

- Follow `AGENTS.md` and keep VNPT Track 2 harness rules in force.
- Do not run `npm`, `pnpm`, `bun`, or `npx`.
- Do not automatically modify Supabase-managed files or schema. Inspect and report proposed changes.
- Let `.codex/hooks.json` enforce command and file-edit policy. Do not work around a denied command by changing shell form or invoking another tool.
- Never push to a remote, bypass hooks, rewrite shared history, or run destructive Git commands. The exact denied patterns are in [git-denylist.md](references/git-denylist.md).
- After each Python edit, run Ruff format and lint. Resolve findings before continuing. Stop hook repeats final format and lint checks.
- At session start, load this skill, the workspace `AGENTS.md`, and `.agents/skills/vnpt-track2-harness/SKILL.md` when the task touches the harness.
- Before stopping, report checks run and any blocked prerequisites without exposing secrets.
