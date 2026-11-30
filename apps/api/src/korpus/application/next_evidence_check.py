"""Conservative value of a check in an explicitly curated decision model."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class EvidenceCheck:
    check_id: str
    cost: int
    outcomes: Mapping[str, frozenset[str]]


@dataclass(frozen=True)
class CheckValue:
    check_id: str
    cost: int
    guaranteed_gain: int
    worst_remaining: int
    worst_outcomes: tuple[str, ...]

    @property
    def gain_per_cost(self) -> Fraction:
        return Fraction(self.guaranteed_gain, self.cost)


def _score_check(verdicts: frozenset[str], check: EvidenceCheck) -> CheckValue:
    if (
        not check.check_id.strip()
        or not isinstance(check.cost, int)
        or isinstance(check.cost, bool)
        or check.cost <= 0
    ):
        raise ValueError("checks require a nonempty ID and positive integer cost")
    if not check.outcomes or any(
        not outcome.strip() or not remaining or not remaining <= verdicts
        for outcome, remaining in check.outcomes.items()
    ):
        raise ValueError("outcomes require an ID and a nonempty subset of possible verdicts")
    if frozenset().union(*check.outcomes.values()) != verdicts:
        raise ValueError("outcomes must cover every possible verdict")

    worst = max(map(len, check.outcomes.values()))
    worst_outcomes = tuple(
        sorted(key for key, remaining in check.outcomes.items() if len(remaining) == worst)
    )
    return CheckValue(check.check_id, check.cost, len(verdicts) - worst, worst, worst_outcomes)


def choose_evidence_check(
    verdicts: frozenset[str], checks: Sequence[EvidenceCheck]
) -> CheckValue | None:
    """Choose the largest guaranteed reduction per cost, or abstain at zero."""
    if not verdicts or any(not verdict.strip() for verdict in verdicts):
        raise ValueError("provide a nonempty set of named verdicts")
    if len({check.check_id for check in checks}) != len(checks):
        raise ValueError("check IDs must be unique")

    scores = [_score_check(verdicts, check) for check in checks]
    best = min(
        scores, key=lambda value: (-value.gain_per_cost, value.cost, value.check_id), default=None
    )
    return best if best is not None and best.guaranteed_gain else None
