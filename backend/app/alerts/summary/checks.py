import re
import tomllib
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import cache
from pathlib import Path
from typing import Any

CONTENT_PATH = Path(__file__).resolve().parents[2] / "content" / "alert_summary_checks.toml"
GLOSSARY_PATH = CONTENT_PATH.with_name("alert_glossary.toml")
MAX_LINE_LENGTH = 160


@cache
def load_checks_content() -> dict[str, Any]:
    return tomllib.loads(CONTENT_PATH.read_text(encoding="utf-8"))


@cache
def load_glossary() -> dict[str, Any]:
    return tomllib.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class CheckContext:
    post_texts: tuple[str, ...]
    flag_news: str
    authors: tuple[str, ...]
    player_name: str
    club: str | None
    clubs: frozenset[str]
    event_type: str

    @property
    def source_text(self) -> str:
        return "\n".join((*self.post_texts, self.flag_news))


_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿⬀-⯿⌀-⏿️‍⃣]")
_MARKDOWN = re.compile(r"[*`#]|(?<!\w)_|_(?!\w)|\[[^\]]*\]\([^)]*\)")


def check_form(line: str, context: CheckContext) -> bool:
    if "\n" in line or "\r" in line or len(line) > MAX_LINE_LENGTH:
        return False
    return not (_MARKDOWN.search(line) or _EMOJI.search(line))


_QUOTE_PATTERNS = (
    re.compile(r"„([^”“\"]*)[”\"]"),
    re.compile(r"“([^”]*)”"),
    re.compile(r"«([^»]*)»"),
    re.compile(r"\"([^\"]*)\""),
)
_QUOTE_MARKS = '"„”“«»'


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def check_quotes(line: str, context: CheckContext) -> bool:
    haystacks = [_fold(text) for text in context.post_texts]
    rest = line
    for pattern in _QUOTE_PATTERNS:
        for match in pattern.finditer(rest):
            quoted = _fold(match.group(1))
            if not any(quoted in haystack for haystack in haystacks):
                return False
        rest = pattern.sub(" ", rest)
    return not any(mark in rest for mark in _QUOTE_MARKS)


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def _normal(number: str) -> str | None:
    try:
        return format(Decimal(number.replace(",", ".")).normalize(), "f")
    except InvalidOperation:
        return None


def _words(text: str, words: list[str]) -> bool:
    folded = text.casefold()
    return any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", folded) for word in words)


def check_numbers(line: str, context: CheckContext) -> bool:
    content = load_checks_content()
    for term in content["number_free_terms"]:
        line = re.sub(re.escape(term), " ", line, flags=re.IGNORECASE)
    source = context.source_text
    available = {_normal(found) for found in _NUMBER.findall(source)}
    word_numbers = {str(value): word for word, value in content["number_words"].items()}
    for found in _NUMBER.findall(line):
        normal = _normal(found)
        if normal in available:
            continue
        word = word_numbers.get(normal or "")
        if word is not None and _words(source, [word]):
            continue
        return False
    return True


def check_dates(line: str, context: CheckContext) -> bool:
    content = load_checks_content()
    source = context.source_text
    for table in (content["weekdays"], content["months"]):
        for english, polish_forms in table.items():
            accepted = [english, *content["english_aliases"].get(english, []), *polish_forms]
            if _words(line, polish_forms) and not _words(source, accepted):
                return False
    return True


_WORD = re.compile(r"@?\w+(?:[-']\w+)*")
_SENTENCE_END = ".!?:"


def _unaccented(word: str) -> str:
    decomposed = unicodedata.normalize("NFKD", word)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _reference_words(context: CheckContext) -> set[str]:
    content = load_checks_content()
    names = [context.player_name, context.club or "", *context.clubs]
    texts = [
        *context.post_texts,
        context.flag_news,
        *names,
        *content["club_words"],
        *content["allowed_names"],
    ]
    return {word.casefold() for text in texts for word in _WORD.findall(text) if word[0] != "@"}


def _matches(word: str, reference: set[str], endings: list[str], vowels: str) -> bool:
    # a name written with its accents ("Régis") matches the post's plain "Regis" and the reverse
    references = reference | {_unaccented(base) for base in reference}
    return any(
        _matches_plain(candidate, references, endings, vowels)
        for candidate in {word, _unaccented(word)}
    )


def _matches_plain(word: str, reference: set[str], endings: list[str], vowels: str) -> bool:
    for base in reference:
        if word == base:
            return True
        for stem in {base, base[:-1] if base[-1:] in vowels else base}:
            if len(stem) >= 3 and word.startswith(stem) and word[len(stem) :] in endings:
                return True
    return False


def check_names(line: str, context: CheckContext) -> bool:
    content = load_checks_content()
    reference = _reference_words(context)
    authors = {author.casefold() for author in context.authors}
    mentioned = context.source_text.casefold()
    for found in _WORD.finditer(line):
        word = found.group()
        if word.startswith("@"):
            handle = word[1:].casefold()
            if handle not in authors and f"@{handle}" not in mentioned:
                return False
            continue
        before = line[: found.start()].rstrip()
        if (before and before[-1] not in _SENTENCE_END) and word[0].isupper():
            folded = word.casefold()
            if not _matches(folded, reference, content["name_endings"], content["name_vowels"]):
                return False
    return True


def check_category(line: str, context: CheckContext) -> bool:
    phrases = load_checks_content()["category_phrases"].get(context.event_type, [])
    return not _words(line, phrases)


def check_glossary(line: str, context: CheckContext) -> bool:
    return not _words(line, load_glossary()["rejected"])


Check = Callable[[str, CheckContext], bool]

CHECKS: tuple[tuple[str, Check], ...] = (
    ("form", check_form),
    ("quotes", check_quotes),
    ("numbers", check_numbers),
    ("dates", check_dates),
    ("names", check_names),
    ("category", check_category),
    ("glossary", check_glossary),
)
CHECK_ORDER = tuple(name for name, _ in CHECKS)


def run_checks(line: str, context: CheckContext) -> str | None:
    for name, check in CHECKS:
        if not check(line, context):
            return name
    return None
