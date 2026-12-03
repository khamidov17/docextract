"""Dev provider: shells out to the `claude` CLI (no API key needed).

Stripped down: default system prompt replaced, no tools, no MCP, no settings/hooks, temp cwd.
`max_tokens` and `temperature` are not supported by the CLI and are ignored.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult

_CWD = tempfile.mkdtemp(prefix="docextract_cli_")


def _usage(u: dict[str, Any]) -> tuple[int, int]:
    pin = (
        u.get("input_tokens", 0)
        + u.get("cache_creation_input_tokens", 0)
        + u.get("cache_read_input_tokens", 0)
    )
    return pin, u.get("output_tokens", 0)


class ClaudeCLIChatModel(BaseChatModel):
    model: str = "haiku"
    binary: str = "claude"
    timeout: float = 300.0
    retries: int = 2
    prompt_structured: bool = True

    @property
    def _llm_type(self) -> str:
        return "claude_cli"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {"model": self.model}

    def _cmd(self, system: str) -> list[str]:
        return [
            self.binary, "-p", "--model", self.model, "--output-format", "json",
            "--tools", "", "--no-session-persistence", "--disable-slash-commands",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--setting-sources", "",
            "--system-prompt", system or "You are a helpful assistant.",
        ]  # fmt: skip

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Sequence[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        system = "\n\n".join(str(m.content) for m in messages if isinstance(m, SystemMessage))
        rest = [m for m in messages if not isinstance(m, SystemMessage)]
        if len(rest) == 1:
            prompt = str(rest[0].content)
        else:
            prompt = "\n\n".join(f"[{m.type}]\n{m.content}" for m in rest)
        last: Exception | None = None
        for _ in range(self.retries + 1):
            try:
                p = subprocess.run(
                    self._cmd(system),
                    input=prompt,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                    cwd=_CWD,
                )
                if p.returncode != 0:
                    raise RuntimeError(f"claude CLI failed ({p.returncode}): {p.stderr[:300]}")
                data = json.loads(p.stdout)
                if data.get("is_error"):
                    raise RuntimeError(f"claude CLI error: {data.get('result')}")
                break
            except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
                last = e
        else:
            raise RuntimeError(f"claude CLI gave up: {last}")
        pin, pout = _usage(data.get("usage", {}))
        msg = AIMessage(
            content=data.get("result", ""),
            usage_metadata={
                "input_tokens": pin,
                "output_tokens": pout,
                "total_tokens": pin + pout,
            },
            response_metadata={"cost_usd": float(data.get("total_cost_usd") or 0.0)},
        )
        return ChatResult(generations=[ChatGeneration(message=msg)])
