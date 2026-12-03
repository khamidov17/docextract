"""structured(model, Schema, messages): typed output from any chat model."""

from __future__ import annotations

import json
import re
import time
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from .replay import DOC_ID, RECORDER
from .usage import Usage, estimate_cost

T = TypeVar("T", bound=BaseModel)


def message_usage(msg: AIMessage, model_name: str = "") -> Usage:
    um: dict[str, Any] = dict(msg.usage_metadata or {})
    tin = int(um.get("input_tokens", 0))
    tout = int(um.get("output_tokens", 0))
    cost = float((msg.response_metadata or {}).get("cost_usd", 0.0) or 0.0)
    if not cost:
        cost = estimate_cost(model_name, tin, tout)
    return Usage(tin, tout, cost)


def extract_json(text: str) -> Any:
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("no JSON object found in model output")
    return json.loads(t[start : end + 1])


def _schema_hint(schema: type[BaseModel]) -> str:
    return (
        "Respond with ONLY one JSON object (no prose, no code fences) matching this JSON schema:\n"
        + json.dumps(schema.model_json_schema(), separators=(",", ":"))
    )


def _model_name(model: BaseChatModel) -> str:
    for attr in ("model", "model_name"):
        v = getattr(model, attr, None)
        if isinstance(v, str):
            return v
    return ""


def structured(
    model: BaseChatModel,
    schema: type[T],
    messages: list[BaseMessage],
    node: str = "llm",
) -> tuple[T, Usage]:
    """Return (parsed object, usage). Native structured output for API providers; prompt +
    parse + one repair retry for claude_cli/fake. Honors record/replay when a Recorder is set."""
    rec = RECORDER.get()
    key = rec.key(DOC_ID.get(), node) if rec else ""
    if rec and rec.mode == "replay":
        hit = rec.store.get(key)
        if hit is None:
            raise KeyError(f"replay miss: {key}")
        u = hit["usage"]
        return schema.model_validate(hit["data"]), Usage(**u)

    t0 = time.perf_counter()
    if getattr(model, "prompt_structured", False):
        obj, usage = _prompt_structured(model, schema, messages)
    else:
        runnable = model.with_structured_output(schema, include_raw=True)
        out: Any = runnable.invoke(messages)
        raw = out["raw"]
        usage = message_usage(raw, _model_name(model))
        parsed = out.get("parsed")
        if parsed is None:
            raise ValueError(f"structured output failed: {out.get('parsing_error')}")
        obj = parsed if isinstance(parsed, schema) else schema.model_validate(parsed)
    usage.latency_ms = (time.perf_counter() - t0) * 1000
    if rec and rec.mode == "record":
        rec.store[key] = {
            "data": json.loads(obj.model_dump_json()),
            "usage": {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cost_usd": usage.cost_usd,
                "latency_ms": usage.latency_ms,
            },
        }
    return obj, usage


def _prompt_structured(
    model: BaseChatModel, schema: type[T], messages: list[BaseMessage]
) -> tuple[T, Usage]:
    hint = _schema_hint(schema)
    msgs = list(messages)
    if msgs and isinstance(msgs[0], SystemMessage):
        msgs[0] = SystemMessage(content=f"{msgs[0].content}\n\n{hint}")
    else:
        msgs.insert(0, SystemMessage(content=hint))
    name = _model_name(model)
    total = Usage()
    resp = model.invoke(msgs)
    assert isinstance(resp, AIMessage)
    total.add(message_usage(resp, name))
    try:
        return schema.model_validate(extract_json(str(resp.content))), total
    except (ValueError, ValidationError) as e:
        retry = [
            *msgs,
            resp,
            HumanMessage(
                content=f"That was not valid ({str(e)[:400]}). Reply with ONLY the corrected "
                "JSON object."
            ),
        ]
        resp2 = model.invoke(retry)
        assert isinstance(resp2, AIMessage)
        total.add(message_usage(resp2, name))
        return schema.model_validate(extract_json(str(resp2.content))), total
