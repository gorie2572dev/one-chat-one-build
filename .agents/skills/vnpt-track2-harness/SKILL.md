---
name: vnpt-track2-harness
description: Build or improve a Harbor BaseAgent harness for VNPT AI Hackathon Track 2, preserving the public/private test contracts and model gateway restrictions.
---

# VNPT Track 2 harness

Use this skill for code and workflow changes in this workspace.

- Read the starter kit README and the supplied VNPT API/submission documents before changing integration behavior.
- Use the documented gateway `https://api.genai.vnpt.vn/llm/v1` and model IDs `vnptai-hackathon-2026/v-flash`, `vnptai-hackathon-2026/v-swift`, and `vnptai-hackathon-2026/v-pro`; source credentials from the kit `.env.team`, never from code or logs.
- Keep the import target compatible with `--agent-import-path module:Class`; the class must inherit Harbor `BaseAgent`.
- Use `AsyncOpenAI` with `self.model_connection.resolved_base_url` and `.api_key`. Resolve model names from `VNPTAI_MODELS` by suffix, not by assuming list order.
- Keep the run loop bounded by the task timeout and model quotas. Validate tool arguments before executing model-proposed actions.
- Interact with task containers only through Harbor's environment APIs. GUI tasks must use screen, mouse, and keyboard interaction.
- Persist response ID and model response in `self.logs_dir/trajectory.json` after each model call. Do not include credentials in it.
- Verify task outputs and side effects against each instruction. Do not hard-code task answers or alter starter-kit task assets.
- Before packaging, ensure source code matches the image source, dependencies are installed in the image, and secrets are absent.
- Follow [workspace guardrails](../workspace-guardrails/SKILL.md) for shell, Git, Supabase, and lifecycle-hook policy.

