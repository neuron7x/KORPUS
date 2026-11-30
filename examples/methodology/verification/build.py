"""Derive the publication from the verified v03 corpus and frozen supplement files."""
import hashlib
import json
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
GROUPS = [f"n{i:02}" for i in range(1, 8)]
OWNERS = {"stats": GROUPS[:2], "metrics": GROUPS[2:4], "metrology": GROUPS[4:5], "methodology": GROUPS[5:]}
BASE_SHA = "bbfef6ffbc3894e93d1fcd87c0ea61754ebed94411581e45222089d5de96beef"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def query_key(query):
    punctuation = str.maketrans({"’": "'", "ʼ": "'", "‘": "'", "−": "-", "–": "-"})
    return " ".join(unicodedata.normalize("NFC", query).lower().translate(punctuation).split()).rstrip("?!….").rstrip()


def retrieval_profiles(root, cards):
    profiles = read(root / "source_notes/retrieval-profiles.json")
    require(isinstance(profiles, dict) and set(profiles) == {card["id"] for card in cards}, "retrieval profile inventory")
    registered = {query_key(query) for card in cards for query in [card["question"], *card["aliases"]]}
    for card_id, variants in profiles.items():
        require(isinstance(variants, list) and 3 <= len(variants) <= 8, f"retrieval variants: {card_id}")
        for query in variants:
            require(isinstance(query, str) and 0 < len(query) <= 200, f"retrieval query length: {card_id}")
            key = query_key(query)
            require(key and key not in registered, f"ambiguous retrieval query: {card_id}")
            registered.add(key)
    return profiles


def derive(root=ROOT):
    baseline = root / "source_notes/base-public.json"
    require(sha(baseline) == BASE_SHA, "v03 base changed")
    base = read(baseline)
    indexed = {card["id"]: card for card in base["cards"]}
    require(len(indexed) == len(base["cards"]) == 35 and set(indexed) ==
            {item for parent in GROUPS for item in [parent, *(f"{parent}-{i}" for i in range(1, 5))]},
            "v03 inventory")
    workers = read(root / "source_notes/worker-digests.json")
    require(set(workers) == OWNERS.keys(), "worker registry inventory")
    additions = {}
    for owner, parents in OWNERS.items():
        path = root / f"workers/{owner}.json"
        require(sha(path) == workers[owner], "worker digest mismatch")
        batch = read(path)
        expected = {f"{parent}-{offset}" for parent in parents for offset in range(5, 9)}
        require(len(batch) == len(expected) and {card["id"] for card in batch} == expected,
                "worker allocation mismatch")
        for card in batch:
            parent = card["id"].split("-")[0]
            require(card["parent"] == parent and card["citations"], "missing topic or citation")
            require(all(isinstance(card[key], str) and card[key].strip() for key in ("title", "question", "answer", "boundary")),
                    "incomplete answer")
            require(isinstance(card["aliases"], list) and card["aliases"], "missing aliases")
            for source in card["citations"]:
                url = urlsplit(source["url"])
                require(url.scheme == "https" and url.hostname and not url.username and not url.password and
                        source["title"].strip() and source["locator"].strip(), "invalid source route")
            additions[card["id"]] = card | {"category": indexed[parent]["category"], "evidence": "SOURCE_NOTE"}
    cards = []
    for parent in GROUPS:
        cards.append(indexed[parent])
        cards.extend(indexed[f"{parent}-{i}"] for i in range(1, 5))
        cards.extend(additions[f"{parent}-{i}"] for i in range(5, 9))
    return base | {"cards": cards, "retrieval": retrieval_profiles(root, cards)}


def validate(root=ROOT):
    expected = derive(root)
    require((root / "demo/docs/data.json").read_bytes() == encode(expected), "derived publication differs")
    return expected


if __name__ == "__main__":
    (ROOT / "demo/docs/data.json").write_bytes(encode(derive()))
