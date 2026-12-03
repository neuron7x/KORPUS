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


def test_canonical_words_are_fixed_points_and_case_is_normalized() -> None:
    for canonical in set(COLLOQUIAL.values()):
        assert canonicalize(canonical) == canonical
    assert canonicalize("чим збити бпла і шо таке реб") == "чим збити БпЛА і що таке РЕБ"
    for text in ("скоко дронів збиває ребка", "Шо робить птічка", "fpv і мавік"):
        assert canonicalize(canonicalize(text)) == canonicalize(text)


def test_query_request_carries_the_canonical_text() -> None:
    assert QueryRequest(text="  нада знать скіки птічок  ").text == "потрібно знать скільки БпЛА"


def test_subject_is_met_by_any_of_its_names_in_the_documents() -> None:
    from korpus.application.question_obligations import question_obligations

    obligations = question_obligations("Як виявити БпЛА?")
    assert not obligations.missing_subjects("Безпілотні літальні апарати виявляють за шумом.")
    assert not obligations.missing_subjects("Екіпаж БпАК веде спостереження.")
    assert obligations.missing_subjects("Танк виявляють за шумом двигуна.")
