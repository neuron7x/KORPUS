from datetime import date

from korpus.application.semantic_witness import (
    SemanticWitnessPolicy,
    is_prose,
    witness_sentences,
)
from korpus.domain.models import (
    AuthorityClass,
    Classification,
    DocumentRecord,
    DocumentVersionRecord,
    EvidenceSpanRecord,
    RetrievedEvidence,
    ReviewState,
)

ANSWER = "Оператор зобов'язаний доповісти командиру про втрату зв'язку з апаратом негайно."
OTHER = "Склад екіпажу визначається командиром підрозділу залежно від типу комплексу."


def _evidence(
    text: str, semantic: float, authority=AuthorityClass.OFFICIAL_UA
) -> RetrievedEvidence:
    document = DocumentRecord(
        canonical_title="ВП",
        corpus_id="public",
        issuer="ЗСУ",
        jurisdiction="UA",
        document_type="methodical_recommendation",
        access_tier=0,
        classification=Classification.PUBLIC,
    )
    version = DocumentVersionRecord(
        document_id=document.id,
        revision="1",
        source_hash="ab" * 32,
        object_key="objects/x",
        mime_type="text/plain",
        authority=authority,
        review_state=ReviewState.APPROVED,
        publication_date=date(2026, 1, 1),
    )
    span = EvidenceSpanRecord(version_id=version.id, ordinal=0, text=text)
    return RetrievedEvidence(
        span=span,
        document=document,
        version=version,
        score=semantic,
        query_coverage=0.0,
        semantic_score=semantic,
    )


class FakeEmbedder:
    """Запит близький до речень зі словом «зв'язку», далекий від решти."""

    def embed(self, text: str) -> list[float]:
        return [1.0, 0.0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        return [[0.9, 0.1] if "зв'язку" in t else [0.2, 0.9] for t in texts]


POLICY = SemanticWitnessPolicy(min_span_score=0.8, min_sentence_score=0.85)


def test_picks_the_closest_prose_sentence_verbatim() -> None:
    item = _evidence(f"{OTHER} {ANSWER}", 0.83)
    chosen = witness_sentences(
        "шо робить якщо пропав лінк з птічкою", [item], FakeEmbedder(), POLICY
    )
    assert [one.text for one in chosen] == [ANSWER]
    assert item.span.text[chosen[0].start : chosen[0].end] == ANSWER


def test_span_below_threshold_is_never_read() -> None:
    assert witness_sentences("q", [_evidence(ANSWER, 0.79)], FakeEmbedder(), POLICY) == []


def test_sentence_below_threshold_refuses() -> None:
    assert witness_sentences("q", [_evidence(OTHER, 0.95)], FakeEmbedder(), POLICY) == []


def test_disabled_policy_refuses_everything() -> None:
    off = SemanticWitnessPolicy(min_span_score=0.0, min_sentence_score=0.85)
    assert witness_sentences("q", [_evidence(ANSWER, 0.99)], FakeEmbedder(), off) == []


def test_non_normative_authority_is_not_a_witness() -> None:
    item = _evidence(ANSWER, 0.99, authority=AuthorityClass.ADVERSARY)
    assert witness_sentences("q", [item], FakeEmbedder(), POLICY) == []


def test_layout_is_not_prose() -> None:
    toc = "2.1 Застосування БпАК в складі наземної компоненти ....... 16\n2.2 Принципи застосування ......... 17"
    assert not is_prose(toc)
    assert not is_prose("41,1 26,7 402 15,0 33,3 12,8 44,4 19,9 ")
    assert not is_prose("Коротко.")
    assert is_prose(ANSWER)


def test_claim_floor_drops_word_matches_far_in_meaning() -> None:
    from korpus.application.semantic_witness import relevant_mask

    texts = [ANSWER, OTHER]
    assert relevant_mask("q", texts, FakeEmbedder(), 0.85) == [True, False]
    assert relevant_mask("q", texts, FakeEmbedder(), 0.0) == [True, True]


def test_number_table_with_words_is_layout_but_specs_are_prose() -> None:
    from korpus.application.semantic_witness import is_layout

    table = "41,1 26,7 402 Каша вівсяна і овочеве рагу (по 150 і 150) 4,9 12,8 36,4 271 Кисіль (180) 0,2 39,6 147"
    assert is_layout(table)
    spec = "Апаратура на борту БпЛА «Ланцет» дозволяє працювати в діапазоні 1900 – 2700 МГц."
    assert not is_layout(spec)


def test_operational_risk_cites_only_official_sources() -> None:
    analytical = _evidence(ANSWER, 0.99, authority=AuthorityClass.ANALYTICAL)
    official = _evidence(ANSWER, 0.99)
    assert witness_sentences("q", [analytical], FakeEmbedder(), POLICY, 0.74) == []
    assert witness_sentences("q", [official], FakeEmbedder(), POLICY, 0.74)
    assert witness_sentences("q", [analytical], FakeEmbedder(), POLICY, 0.0)


def test_table_rows_split_into_lines_are_layout() -> None:
    from korpus.application.semantic_witness import is_layout

    rows = "Галети з борошна пшеничного\n50/50\n50\n150\nГотова перша страва (борщ)\n500\n500\nКава\n2/0\n2"
    assert is_layout(rows)
    assert not is_layout(
        "Оператор зобов'язаний:\nзнати керівництво з льотної експлуатації;\nвміти готувати БпЛА."
    )
