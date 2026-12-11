import tomllib
from pathlib import Path

GLOSSARY = Path(__file__).parents[2] / "app" / "content" / "alert_glossary.toml"


def load() -> dict:
    return tomllib.loads(GLOSSARY.read_text(encoding="utf-8"))


def test_every_term_has_a_meaning_and_a_source():
    terms = load()["term"]
    assert len(terms) == 34
    for entry in terms:
        assert entry["term"].strip()
        assert entry["meaning"].strip()
        assert entry["source"].strip()


def test_the_anglicisms_the_community_uses_stay():
    names = [entry["term"] for entry in load()["term"]]
    assert any("hamstring" in name for name in names)
    assert "out" in names


def test_rejected_terms_are_listed_and_are_not_terms():
    data = load()
    assert data["rejected"] == ["out of favour", "fit", "autozmiana"]
    names = {entry["term"].lower() for entry in data["term"]}
    assert not names & set(data["rejected"])
