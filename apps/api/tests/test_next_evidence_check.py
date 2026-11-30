from __future__ import annotations

from fractions import Fraction
from itertools import combinations, product
from typing import cast

import pytest
from korpus.application.next_evidence_check import EvidenceCheck, choose_evidence_check

VERDICTS = frozenset({"retain", "archive", "review"})


def test_archive_check_beats_expensive_broader_review() -> None:
    register = EvidenceCheck(
        "read register date", 1, {"current": frozenset({"retain"}), "other": VERDICTS - {"retain"}}
    )
    audit = EvidenceCheck(
        "full verification", 3, {verdict: frozenset({verdict}) for verdict in VERDICTS}
    )
    option = choose_evidence_check(VERDICTS, [audit, register])
    assert option is not None
    assert option.check_id == "read register date"
    assert option.gain_per_cost == Fraction(1)
    assert option.worst_remaining == 2
    assert option.worst_outcomes == ("other",)


def test_unavailable_source_destroys_the_guarantee() -> None:
    check = EvidenceCheck(
        "read register", 1, {"reachable": frozenset({"retain"}), "offline": VERDICTS}
    )
    assert choose_evidence_check(VERDICTS, [check]) is None


def test_overlapping_outcomes_are_permitted() -> None:
    check = EvidenceCheck(
        "check date", 1, {"A": VERDICTS - {"archive"}, "B": VERDICTS - {"retain"}}
    )
    result = choose_evidence_check(VERDICTS, [check])
    assert result is not None
    assert result.guaranteed_gain == 1
    assert result.worst_outcomes == ("A", "B")


def test_ties_are_independent_of_input_order() -> None:
    aggregate = {"x": VERDICTS - {"archive"}, "y": VERDICTS - {"retain"}}
    check_a = EvidenceCheck("A", 1, aggregate)
    check_b = EvidenceCheck("B", 1, aggregate)
    check_c = EvidenceCheck("C", 2, {verdict: frozenset({verdict}) for verdict in VERDICTS})
    result = choose_evidence_check(VERDICTS, [check_c, check_b, check_a])
    reverse = choose_evidence_check(VERDICTS, [check_a, check_b, check_c])
    assert result == reverse
    assert result is not None
    assert result.check_id == "A"


def test_no_check_needed_for_a_single_verdict_or_no_actions() -> None:
    single = frozenset({"retain"})
    assert choose_evidence_check(VERDICTS, []) is None
    assert choose_evidence_check(single, [EvidenceCheck("date", 1, {"current": single})]) is None


@pytest.mark.parametrize(
    "check",
    [
        EvidenceCheck("missing", 1, {"partial": frozenset({"retain"})}),
        EvidenceCheck("foreign", 1, {"partial": VERDICTS | {"unknown"}}),
        EvidenceCheck("empty outcome", 1, {"present": VERDICTS, "absent": frozenset()}),
        EvidenceCheck("empty set of outcomes", 1, {}),
        EvidenceCheck("zero cost", 0, {"valid": VERDICTS}),
        EvidenceCheck("boolean cost", True, {"valid": VERDICTS}),
        EvidenceCheck("fractional cost", cast(int, 1.5), {"valid": VERDICTS}),
    ],
)
def test_invalid_model_is_rejected(check: EvidenceCheck) -> None:
    with pytest.raises(ValueError):
        choose_evidence_check(VERDICTS, [check])


def test_duplicate_ids_are_rejected() -> None:
    check = EvidenceCheck("check", 1, {"valid": VERDICTS})
    with pytest.raises(ValueError, match="unique"):
        choose_evidence_check(VERDICTS, [check, check])


def test_matches_an_exhaustive_elimination_oracle() -> None:
    subsets = [
        frozenset(part)
        for size in range(1, len(VERDICTS) + 1)
        for part in combinations(VERDICTS, size)
    ]
    for outcomes in product(subsets, repeat=3):
        if frozenset().union(*outcomes) != VERDICTS:
            continue
        check = EvidenceCheck("registry", 3, {str(i): values for i, values in enumerate(outcomes)})
        expected = min(
            sum(verdict not in possible for verdict in VERDICTS) for possible in outcomes
        )
        result = choose_evidence_check(VERDICTS, [check])
        if expected == 0:
            assert result is None
        else:
            assert result is not None
            assert result.gain_per_cost == Fraction(expected, 3)
