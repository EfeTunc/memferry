"""A fake LLM provider for tests: deterministic, offline, and records what it was sent."""

from __future__ import annotations

import json
import re
from typing import Any, ClassVar

from memferry.extract.providers import Price, Provider, ProviderError


class StubProvider(Provider):
    name = "stub"
    default_model = "stub-1"
    local = False
    prices: ClassVar[dict[str, Price]] = {"stub-1": Price(1.0, 2.0)}

    def __init__(self, model: str | None = None, fail: bool = False) -> None:
        super().__init__(model)
        self.fail = fail
        self.sent: list[str] = []

    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        self.sent.append(user)
        if self.fail:
            raise ProviderError("stub is down")
        if "consolidate" in system:
            ids = re.findall(r"^(mem-\w+)", user, re.M)
            # Merge everything in the batch into one item, plus one invalid item.
            return json.dumps(
                {
                    "memories": [
                        {
                            "type": "fact",
                            "content": "Consolidated.",
                            "merged_from": ids,
                            "confidence": 0.9,
                        },
                        {
                            "type": "fact",
                            "content": "Orphan.",
                            "merged_from": ["mem-unknown"],
                            "confidence": 0.9,
                        },
                    ]
                }
            )
        convs = [int(x) for x in re.findall(r"^### Conversation (\d+)", user, re.M)]
        items = [
            {"type": "fact", "content": f"Fact number {c}.", "conversation": c, "confidence": 0.8}
            for c in convs
        ]
        items += [
            {
                "type": "fact",
                "content": "Unknown conversation.",
                "conversation": 999,
                "confidence": 0.9,
            },
            {
                "type": "nonsense",
                "content": "Bad type.",
                "conversation": convs[0],
                "confidence": 0.9,
            },
            {"type": "fact", "content": "Too unsure.", "conversation": convs[0], "confidence": 0.3},
        ]
        return "Here you go:\n" + json.dumps({"memories": items})  # tolerate chatter
