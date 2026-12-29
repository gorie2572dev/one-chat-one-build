# 1chat1build workspace rules

## VNPT Track 2
- Harness must extend Harbor `BaseAgent` and run through `track2` with Harbor 0.27.0.
- Use only the three VNPT models through `self.model_connection` and `VNPTAI_MODELS`.
- Use asynchronous model requests and task-environment APIs. Do not access host task files, Docker directly, external AI services, or task web APIs outside the allowed environment contract.
- GUI tasks use screenshots and mouse/keyboard interaction only.
- Write required task artifacts under `/app/output` and `trajectory.json` under `self.logs_dir` after every model response.
- Never hard-code, print, log, or package API keys. Never edit starter-kit task files, `track2.json`, checksums, or release metadata.
- Before a public batch, test examples and check task output schemas. A public batch runs each public task exactly once; resume interrupted batches with `track2 batch resume`.

## Local development rules
- Do not invoke `npm`, `pnpm`, `bun`, or `npx` in this workspace.
- Do not let Codex edit Supabase-managed files or schema automatically; inspect and report proposed changes first.
- Never run `git push`, `--no-verify`, destructive cleanup, or history-rewriting commands. The enforced deny list is in `.agents/skills/workspace-guardrails/references/git-denylist.md`.
- Do not use destructive shell commands against broad paths or unresolved variables.
- Run Ruff format and lint after every Python edit. Keep Ruff installed in the active Python environment and keep the harness dependency set compatible with VNPT image constraints.
- Let `.codex/hooks.json` enforce session, pre-command, post-edit, and stop checks. Do not bypass a denied operation through another tool or shell form.
- Load `.agents/skills/workspace-guardrails/SKILL.md` for workspace policy work and `.agents/skills/vnpt-track2-harness/SKILL.md` for harness work.

