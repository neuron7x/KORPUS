"""Свідок за змістом: дослівне речення, знайдене близькістю змісту, коли збіг слів мовчить.

Лексичний шлях вимагає, щоб речення несло половину змістовних слів питання. Це
правильно для статутної мови і сліпо до трьох випадків, на яких демо для військових
і стоїть: суржик («скоко птічок збиває ребка»), перефразування і англомовне джерело на
українське питання. Там покриття 0.0 за конструкцією, і відмова — не доказ відсутності.

Свідок не послаблює лексичний шлях: він вмикається лише після його відмови з причин
`retrieval_gate_failed` або `claim_support_gate_failed`, і лише коли поріг > 0.
Що лишається незмінним:
- цитата — байт-у-байт речення уривка, з тим самим хешем, що й у лексичному шляху;
- уривок мусить бути структурно допустимим (схвалена версія, нормативний клас);
- позначка `presentation="semantic"` і обмеження в тексті відповіді кажуть читачу, що
  збіг знайдено за змістом, а не за словами.

Два пороги, обидва на косинус E5 (нормовані вектори): уривок — `min_span_score` на
`semantic_score`, який дав пошук; речення — `min_sentence_score` на косинус
запит↔речення. Пороги калібруються на dev-наборі, перевіряються на замороженому.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from korpus.application.evidence import segment_sentences
from korpus.application.evidence_admission import structurally_admissible
from korpus.application.retrieval import AUTHORITY_PRIOR
from korpus.domain.models import RetrievedEvidence

SEMANTIC_PRESENTATION = "semantic"
SEMANTIC_LIMITATION = (
    "Відповідь знайдено за ЗМІСТОМ, а не за збігом слів: перевірте, чи цитата справді"
    " відповідає на ваше питання."
)
MIN_SENTENCE_CHARS = 40
MAX_SENTENCE_CHARS = 900
_WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
#: Рядок змісту: текст, потім крапки/пробіли й номер сторінки в кінці рядка.
#: Рядок таблиці, що несе лише число: «50», «50/50», «0,3», «1050».
_NUMBER_LINE = re.compile(r"^\s*[\d.,/–-]+\s*$")
_TOC_LINE = re.compile(r"[\s.·…_-]{2,}\d{1,4}\s*$")


class SentenceEmbedder(Protocol):
    def embed(self, text: str) -> list[float]: ...

    def embed_many(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class SemanticWitnessPolicy:
    min_span_score: float
    min_sentence_score: float
    max_spans: int = 2
    max_claims: int = 2
    #: Підлога змісту для речень ЛЕКСИЧНОГО шляху: збіг слів без близькості змісту
    #: («борщ» → норми харчування) — не відповідь. 0 вимикає.
    claim_floor: float = 0.0

    @property
    def enabled(self) -> bool:
        return self.min_span_score > 0 and self.min_sentence_score > 0


@dataclass(frozen=True)
class WitnessSentence:
    evidence: RetrievedEvidence
    text: str
    start: int
    end: int
    score: float


def is_layout(sentence: str) -> bool:
    """Верстка, а не речення: рядки змісту з номерами сторінок або таблиця цифр."""
    lines = [line for line in sentence.splitlines() if line.strip()]
    if len(lines) >= 2 and sum(bool(_TOC_LINE.search(line)) for line in lines) * 2 >= len(lines):
        return True
    if len(lines) >= 4 and sum(bool(_NUMBER_LINE.match(line)) for line in lines) * 3 >= len(lines):
        return True
    compact = sentence.replace(" ", "").replace("\n", "")
    if not compact:
        return False
    digits = sum(char.isdigit() for char in compact)
    return digits >= 0.25 * len(compact) or sum(char.isalpha() for char in compact) < 0.6 * len(
        compact
    )


def is_prose(sentence: str) -> bool:
    """Речення документа, а не верстка: зміст, таблиця цифр, титул."""
    if not MIN_SENTENCE_CHARS <= len(sentence) <= MAX_SENTENCE_CHARS:
        return False
    return not is_layout(sentence) and len(_WORD.findall(sentence)) >= 6


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def witness_sentences(
    question: str,
    retrieved: list[RetrievedEvidence],
    embedder: SentenceEmbedder,
    policy: SemanticWitnessPolicy,
    min_authority: float = 0.0,
) -> list[WitnessSentence]:
    """`min_authority` — та сама стеля класу джерела, що й у лексичного шляху для ризику
    питання (`risk_adjusted_thresholds`): оперативне питання цитує лише офіційне."""
    if not policy.enabled:
        return []
    spans = sorted(
        (
            item
            for item in retrieved
            if structurally_admissible(item)
            and AUTHORITY_PRIOR[item.version.authority] >= min_authority
            and item.semantic_score >= policy.min_span_score
        ),
        key=lambda item: (-item.semantic_score, str(item.span.id)),
    )[: policy.max_spans]
    offered: list[tuple[RetrievedEvidence, str, int, int]] = [
        (item, sentence, start, end)
        for item in spans
        for sentence, start, end in segment_sentences(item.span.text)
        if is_prose(sentence)
    ]
    if not offered:
        return []
    query_vector = embedder.embed(question)
    vectors = embedder.embed_many([sentence for _, sentence, _, _ in offered])
    scored = [
        WitnessSentence(item, sentence, start, end, _cosine(query_vector, vector))
        for (item, sentence, start, end), vector in zip(offered, vectors, strict=True)
    ]
    passing = [one for one in scored if one.score >= policy.min_sentence_score]
    passing.sort(key=lambda one: (-one.score, str(one.evidence.span.id), one.start))
    chosen: list[WitnessSentence] = []
    for one in passing:
        if all(one.text != other.text for other in chosen):
            chosen.append(one)
        if len(chosen) >= policy.max_claims:
            break
    return chosen


def embedder_of(semantic_source: Any | None) -> SentenceEmbedder | None:
    provider = getattr(semantic_source, "provider", None)
    return provider if provider is not None and hasattr(provider, "embed_many") else None


def relevant_mask(
    question: str, texts: list[str], embedder: SentenceEmbedder, floor: float
) -> list[bool]:
    """Які речення лексичної відповіді близькі до питання за змістом (усі, якщо floor=0)."""
    if floor <= 0 or not texts:
        return [True] * len(texts)
    query_vector = embedder.embed(question)
    return [_cosine(query_vector, vector) >= floor for vector in embedder.embed_many(texts)]
