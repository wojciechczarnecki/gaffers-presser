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
    re.compile(r"»([^«]*)«"),
    re.compile(r"\"([^\"]*)\""),
    re.compile(r"‚(.*?)[’‘](?!\w)"),
    re.compile(r"‘(.*?)’(?!\w)"),
    re.compile(r"‹([^›]*)›"),
)
_QUOTE_MARKS = re.compile(r"[\"„”“«»‚‘‹›]|(?<!\w)’|’(?!\w)")


def _fold(text: str) -> str:
    # str.split() also splits on a non-breaking space, so any run of whitespace becomes one space
    return " ".join(text.casefold().split())


def check_quotes(line: str, context: CheckContext) -> bool:
    haystacks = [_fold(text) for text in context.post_texts]
    rest = line
    for pattern in _QUOTE_PATTERNS:
        for match in pattern.finditer(rest):
            quoted = _fold(match.group(1))
            if not quoted or not any(quoted in haystack for haystack in haystacks):
                return False
        rest = pattern.sub(" ", rest)
    return not _QUOTE_MARKS.search(rest)


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def _normal(number: str) -> str | None:
    try:
        return format(Decimal(number.replace(",", ".")).normalize(), "f")
    except InvalidOperation:
        return None


def _phrase(word: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(_fold(word))}(?!\w)")


def _words(text: str, words: list[str]) -> bool:
    folded = _fold(text)
    return any(_phrase(word).search(folded) for word in words)


def check_numbers(line: str, context: CheckContext) -> bool:
    content = load_checks_content()
    for term in content["number_free_terms"]:
        line = re.sub(re.escape(term), " ", line, flags=re.IGNORECASE)
    source = context.source_text
    available = {_normal(found) for found in _NUMBER.findall(source)}
    word_numbers = {str(value): word for word, value in content["number_words"].items()}

    def found_in_source(normal: str | None) -> bool:
        if normal in available:
            return True
        word = word_numbers.get(normal or "")
        return word is not None and _words(source, [word])

    if not all(found_in_source(_normal(found)) for found in _NUMBER.findall(line)):
        return False
    for value, forms in content["polish_number_words"].items():
        if _words(line, forms) and not (found_in_source(value) or _words(source, forms)):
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


_WORD = re.compile(r"@?\w+(?:[-'’]\w+)*")
_SUFFIX = re.compile(r"^(.+)['’](\w+)$")
_SENTENCE_END = ".!?"


def _unaccented(word: str) -> str:
    decomposed = unicodedata.normalize("NFKD", word)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _without_suffix(word: str, suffixes: list[str]) -> str:
    # "Kane'a" is "Kane" with a Polish ending; "Kane's" is "Kane" with the English possessive
    match = _SUFFIX.match(word)
    return match.group(1) if match and match.group(2) in suffixes else word


def _nation_names(context: CheckContext) -> list[str]:
    source = context.source_text
    return [
        name
        for nation in load_checks_content()["nations"].values()
        if _words(source, nation["english"]) or _words(source, nation["polish"])
        for name in nation["polish"]
    ]


def _reference_words(context: CheckContext) -> set[str]:
    content = load_checks_content()
    clubs = {context.club or "", *context.clubs}
    full_names = [content["club_full_names"].get(club, "") for club in clubs]
    texts = [
        *context.post_texts,
        context.flag_news,
        context.player_name,
        *clubs,
        *full_names,
        *content["allowed_names"],
        *_nation_names(context),
    ]
    suffixes = [*content["name_endings"], "s"]
    return {
        _without_suffix(word.casefold(), suffixes)
        for text in texts
        for word in _WORD.findall(text)
        if word[0] != "@"
    }


def _matches(word: str, reference: set[str], content: dict[str, Any]) -> bool:
    # a name written with its accents ("Régis") matches the post's plain "Regis" and the reverse
    references = reference | {_unaccented(base) for base in reference}
    bare = _without_suffix(word, content["name_endings"])
    return any(
        _matches_plain(candidate, references, content)
        for candidate in {word, bare, _unaccented(word), _unaccented(bare)}
    )


def _stems(base: str, content: dict[str, Any]) -> list[tuple[str, list[str]]]:
    stem = base[:-1] if base[-1:] in content["name_vowels"] else base
    stems = [(base, content["name_endings"]), (stem, content["name_endings"])]
    for consonant, alternated in content["name_alternations"].items():
        if stem.endswith(consonant):
            stems.append((stem[: -len(consonant)] + alternated, content["alternation_endings"]))
    return stems


def _matches_plain(word: str, reference: set[str], content: dict[str, Any]) -> bool:
    for base in reference:
        if word == base:
            return True
        for stem, endings in _stems(base, content):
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
            if not _matches(folded, reference, content):
                return False
    return True


def _negated(before: str, content: dict[str, Any]) -> bool:
    window = re.findall(r"\w+", before)[-content["negation_window"] :]
    return any(word in content["negations"] for word in window)


def check_category(line: str, context: CheckContext) -> bool:
    content = load_checks_content()
    folded = _fold(line)
    for phrase in content["category_phrases"].get(context.event_type, []):
        negative = _fold(phrase).split()[0] in content["negations"]
        for match in _phrase(phrase).finditer(folded):
            if negative or not _negated(folded[: match.start()], content):
                return False
    return True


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
