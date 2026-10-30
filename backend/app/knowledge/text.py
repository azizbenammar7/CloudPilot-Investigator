"""Deterministic text normalization shared by indexing, querying and scoring."""
from __future__ import annotations

import re
import unicodedata

_COMPOUND = re.compile(r"[^\W_]+(?:[_.\-/][^\W_]+)*")
_SEPARATOR = re.compile(r"[_.\-/]")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
_SUFFIXES = ("ations", "ation", "ingly", "ings", "ing", "ures", "ure", "ed", "es", "s")
STOPWORDS = frozenset("""
a about after again all also am an and any are as at be been before being but by can could did do does doing
for from had has have having he her here him his how i if in into is it its just like may me might more most my
no nor not now of on once only or other our out over own please she should so some such than that the their
them then there these they this those through to too under until up us very was we were what when where which
while who why will with would you your
""".split())


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def stem(word: str) -> str:
    """A small suffix stripper. Stems are index keys, never shown to anyone."""
    word = word.lower()
    if len(word) <= 3 or word.endswith("ss"):
        return word
    if word.endswith("ies") or word.endswith("ied"):
        word = word[:-3] + "y"
    else:
        for suffix in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[:-len(suffix)]
                break
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    if len(word) > 3 and word.endswith("y"):
        word = word[:-1]
    return word


def _parts(compound: str) -> list[str]:
    parts = []
    for piece in _SEPARATOR.split(compound):
        pieces = _CAMEL.findall(piece)
        parts.extend(pieces if len(pieces) > 1 else [piece])
        if len(pieces) > 1:
            parts.append(piece)
    return parts


def tokenize(text: str) -> list[str]:
    """Lowercased stems in text order, with identifiers kept whole and split into parts."""
    tokens = []
    for compound in _COMPOUND.findall(normalize(text)):
        for part in _parts(compound):
            word = part.lower()
            if len(word) >= 2 and word not in STOPWORDS:
                tokens.append(stem(word))
    return tokens
