"""Token and cost accounting."""

from __future__ import annotations

from dataclasses import dataclass

# USD per million tokens (input, output). Used only when the provider reports no cost itself.
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku": (1.0, 5.0),
    "claude-sonnet": (3.0, 15.0),
    "claude-opus": (15.0, 75.0),
    "haiku": (1.0, 5.0),
    "sonnet": (3.0, 15.0),
    "opus": (15.0, 75.0),
    "gpt-4o-mini": (0.15, 0.6),
    "gpt-4o": (2.5, 10.0),
    "gemini-2.5-flash": (0.3, 2.5),
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cost_usd += other.cost_usd
        self.latency_ms += other.latency_ms


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    m = model.lower()
    for prefix in sorted(PRICES, key=len, reverse=True):
        if prefix in m:
            pin, pout = PRICES[prefix]
            return (input_tokens * pin + output_tokens * pout) / 1_000_000
    return 0.0
