"""Future reviewer interfaces only. No SDK, key lookup, HTTP, or trade authority."""

from dataclasses import dataclass
from typing import Protocol

from .intelligence import ABSTAIN, AgentResult


class ReviewerAdapter(Protocol):
    def review(self, evidence: dict) -> AgentResult: ...


@dataclass(frozen=True)
class ReviewerConfig:
    provider: str = "gpt-6"
    model: str = ""
    enabled: bool = False

    def validate(self):
        if self.provider not in ("gpt-6", "claude"):
            raise ValueError("future reviewer provider must be gpt-6 or claude")
        if self.enabled:
            raise ValueError("remote reviewers are unimplemented and disabled in V0.3; API access/cost/permissions unverified")


class FutureReviewer:
    def __init__(self, config=ReviewerConfig()):
        config.validate()
        self.config = config

    def review(self, evidence):
        return AgentResult("future_reviewer", ABSTAIN, 0, ("disabled_interface_only",),
                           {"provider": self.config.provider, "model": self.config.model, "network_enabled": False,
                            "cost_assumption": "no free API access assumed", "decision_authority": False})
