"""Deterministic chat model for tests."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

Responder = Callable[[list[BaseMessage]], str]


class FakeChatModel(BaseChatModel):
    """Returns canned responses: a list (cycled, last one repeats) or a callable of messages."""

    responses: list[str] = []
    responder: Responder | None = None
    calls: list[list[BaseMessage]] = []
    prompt_structured: bool = True
    _i: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Sequence[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls.append(list(messages))
        if self.responder is not None:
            text = self.responder(messages)
        else:
            idx = min(self._i, len(self.responses) - 1)
            text = self.responses[idx]
            self._i += 1
        n_in = sum(len(str(m.content)) for m in messages) // 4
        n_out = len(text) // 4
        msg = AIMessage(
            content=text,
            usage_metadata={
                "input_tokens": n_in,
                "output_tokens": n_out,
                "total_tokens": n_in + n_out,
            },
            response_metadata={"cost_usd": 0.0},
        )
        return ChatResult(generations=[ChatGeneration(message=msg)])
