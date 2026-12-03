from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class WalkingRecallMatch:
    leg_reference: str
    strengths: tuple[tuple[str, float], ...]
    relevance: float
    coverage: float

    def describe(self):
        return {'relevance': round(self.relevance, 8), 'coverage': round(self.coverage, 6),
                'channels': {relay_name: round(leg_clock_value, 6) for relay_name, leg_clock_value in self.strengths}}


@dataclass(frozen=True)
class WalkingRecallRetrieval:
    matches: tuple[WalkingRecallMatch, ...]
    context_key: str
    channels: dict[str, int]
    reason: str | None
    diagnostics: dict = field(default_factory=dict)


def valid_scores(scores, bag_limit_permitted):
    return {relay_reference: leg_clock_value for relay_reference, leg_clock_value in scores.items() if relay_reference in bag_limit_permitted
            and isfinite(leg_clock_value) and leg_clock_value > 0}
