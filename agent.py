from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.terminus_2.terminus_2 import Terminus2
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from openai import AsyncOpenAI


class LopAgent(BaseAgent):
    """VNPT Track 2 starter harness with bounded model/tool turns."""

    MODEL_CONNECTION = Terminus2.MODEL_CONNECTION
    capabilities = AgentCapabilities(base_url=True)

    @staticmethod
    def name() -> str:
        return "vnpt-track2-team-harness"

    def version(self) -> str:
        return "0.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        return

    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        model_names = [
            name.strip() for name in os.environ["VNPTAI_MODELS"].split(",") if name.strip()
        ]
        if not model_names:
            raise RuntimeError("VNPTAI_MODELS is empty")

        client = AsyncOpenAI(
            base_url=self.model_connection.resolved_base_url,
            api_key=self.model_connection.api_key,
            timeout=90,
            max_retries=1,
        )
        model = next(
            (name for name in model_names if name.rsplit("/", 1)[-1] == "v-pro"),
            model_names[0],
        )
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "Complete the task in its isolated environment. Use the provided exec tool "
                    "for task actions. Never claim completion without checking the result. "
                    "Every exec_task call must include a non-empty string field named command. "
                    "If a tool reports invalid arguments, retry with a corrected command. "
                    "Return concise Vietnamese when a user-facing response is needed."
                ),
            },
            {"role": "user", "content": instruction},
        ]
        trajectory: list[dict[str, Any]] = []
        logs_dir = Path(self.logs_dir)
        logs_dir.mkdir(parents=True, exist_ok=True)
        trajectory_path = logs_dir / "trajectory.json"

        async def exec_task(command: str) -> str:
            try:
                result = await environment.exec(command=command, timeout_sec=240)
            except RuntimeError as exc:
                if "Command timed out after" not in str(exc):
                    raise
                return f"ERROR: {exc}. Retry with a smaller or faster command."
            stdout = str(getattr(result, "stdout", ""))
            stderr = str(getattr(result, "stderr", ""))
            exit_code = getattr(result, "return_code", getattr(result, "exit_code", None))
            return f"exit_code: {exit_code}\nstdout:\n{stdout}\nstderr:\n{stderr}"

        tools = [
            {
                "type": "function",
                "function": {
                    "name": "exec_task",
                    "description": "Run a command inside the isolated task container.",
                    "parameters": {
                        "type": "object",
                        "properties": {"command": {"type": "string"}},
                        "required": ["command"],
                        "additionalProperties": False,
                    },
                },
            }
        ]

        invalid_tool_calls = 0
        length_continuations = 0
        try:
            for _ in range(48):
                request_options: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "tools": tools,
                    "tool_choice": "auto",
                    "parallel_tool_calls": False,
                    "max_tokens": 2048,
                    "stream": False,
                }
                if model.rsplit("/", 1)[-1] == "v-pro":
                    request_options["max_tokens"] = 8192
                    request_options["reasoning_effort"] = "medium"
                response = await client.chat.completions.create(
                    **request_options,
                )
                message = response.choices[0].message
                trajectory.append(
                    {
                        "response_id": response.id,
                        "model": response.model,
                        "finish_reason": response.choices[0].finish_reason,
                        "content": message.content,
                        "tool_calls": [call.model_dump() for call in (message.tool_calls or [])],
                    }
                )
                trajectory_path.write_text(
                    json.dumps(trajectory, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                messages.append(message.model_dump(exclude_none=True))

                if not message.tool_calls and response.choices[0].finish_reason == "length":
                    length_continuations += 1
                    if length_continuations > 3:
                        raise RuntimeError(
                            "Model exceeded the response length limit three times in a row."
                        )
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous response ended at the output limit. Continue the "
                                "task using concise reasoning and exec_task commands."
                            ),
                        }
                    )
                    continue
                if not message.tool_calls:
                    break
                for call in message.tool_calls:
                    error = None
                    if call.function.name != "exec_task":
                        error = f"Unsupported tool: {call.function.name}. Use exec_task."
                    else:
                        try:
                            arguments = json.loads(call.function.arguments or "{}")
                        except json.JSONDecodeError:
                            arguments = None
                        command = arguments.get("command") if isinstance(arguments, dict) else None
                        if not isinstance(command, str) or not command.strip():
                            error = "Tool arguments need a non-empty string field named 'command'."

                    invalid_tool_calls = invalid_tool_calls + 1 if error else 0
                    if invalid_tool_calls >= 3:
                        raise RuntimeError(
                            "Model repeated invalid tool calls three times; stopping this trial."
                        )
                    output = error or await exec_task(command)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": output[:20000],
                        }
                    )
            else:
                raise RuntimeError("Harness reached 24 model turns without finishing")
        finally:
            await client.close()
