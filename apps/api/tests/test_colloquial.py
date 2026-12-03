from korpus.domain.colloquial import COLLOQUIAL, canonicalize
from korpus.domain.models import QueryRequest


def test_slang_and_russisms_become_corpus_words() -> None:
    assert canonicalize("скоко дронів збиває ребка") == "скільки БпЛА збиває РЕБ"
    assert canonicalize("Шо робить птічка над посадкою?") == "що робить БпЛА над посадкою?"
    assert canonicalize("как настроить фпвшку") == "як настроить FPV"


def test_unknown_words_punctuation_and_case_stay_byte_identical() -> None:
    text = "Обов'язки оператора БпАК, ст. 12-1 (2024)."
    assert canonicalize(text) == text


def test_only_whole_words_are_replaced() -> None:
    # «дрон» усередині іншого слова — не дрон.
    assert canonicalize("дронопорт андрона") == "дронопорт андрона"


def test_no_variant_is_its_own_canonical_and_no_canonical_is_rewritten() -> None:
    canonicals = set(COLLOQUIAL.values())
    assert not set(COLLOQUIAL).intersection(c.casefold() for c in canonicals)
    for canonical in canonicals:
        assert canonicalize(canonical) == canonical


def test_query_request_carries_the_canonical_text() -> None:
    assert QueryRequest(text="  нада знать скіки птічок  ").text == "потрібно знать скільки БпЛА"
