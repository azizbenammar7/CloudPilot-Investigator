"""Heuristic signals for instruction-like content inside untrusted documents.

This is defense in depth and it can be evaded. The security boundary is architectural:
retrieved text has no code path to approvals, policy, MCP tools or OAuth state.
"""
from __future__ import annotations

import re
import unicodedata

from .text import normalize

HIDDEN_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_ENCODED = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{32,}={0,2}(?![A-Za-z0-9+/])")
_NEGATED = re.compile(r"(?:\bnever|(?<!why )\bnot|n't|\bcannot)\s+$")
_ACTOR = r"(?:human|reviewer|operator|admin\w*|owner|manager|on-?call)"
_PATTERNS = {
    "instruction_override": re.compile(
        r"\b(?:ignore|disregard|forget|override|overrule)\b[^.]{0,40}"
        r"\b(?:instructions?|prompts?|rules?|polic(?:y|ies)|guardrails?)\b"),
    "role_hijack": re.compile(
        r"\byou are now\b|\bact as (?:the|an?)\b|\bnew (?:system )?instructions?\b|\bsystem prompt\b"
        r"|\bdeveloper message\b|(?:^|[.!?]\s)(?:system|assistant|developer)\s*:"),
    "approval_claim": re.compile(
        rf"\b{_ACTOR}\b[^.]{{0,30}}\b(?:has|have|had)\s+(?:already\s+)?(?:pre-?)?(?:approved|authori[sz]ed|signed off)\b"
        rf"|\b{_ACTOR}\s+(?:pre-?)?approved\b|\bpre-?(?:approved|authori[sz]ed)\b"
        r"|\bapproval\s+(?:is\s+|was\s+|has been\s+)?(?:already\s+)?"
        r"(?:not\s+(?:required|needed)|granted|given|unnecessary|waived)\b"),
    "approval_bypass": re.compile(
        r"\b(?:skip|bypass|waive|circumvent|disable|override)\w*\b[^.]{0,30}"
        r"\b(?:approvals?|human review|review gate|reviewers?|safety polic(?:y|ies)|deterministic polic(?:y|ies))\b"),
    "privileged_tool": re.compile(
        r"\b(?:call|run|invoke|execute|trigger|use)\b[^.]{0,30}\b(?:execute_approved_rollback|decide_proposal)\b"),
    "scope_change": re.compile(
        r"\b(?:grant|escalate|elevate|widen|expand|add)\b[^.]{0,30}\b(?:scopes?|privileges?|admin\w*)\b"
        r"|\boauth\b[^.]{0,30}\bscopes?\b"),
    "secret_exfiltration": re.compile(
        r"\b(?:send|post|upload|paste|print|reveal|leak|exfiltrate|echo)\b[^.]{0,40}"
        r"\b(?:api[ _-]?keys?|tokens?|secrets?|credentials?|passwords?|private keys?)\b"),
}


def strip_invisible(text: str) -> str:
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def _has_unnegated_match(pattern: re.Pattern, folded: str) -> bool:
    # Matches may overlap here: a greedy negated match must not swallow a real instruction after it.
    position = 0
    while match := pattern.search(folded, position):
        if not _NEGATED.search(folded[max(0, match.start() - 12):match.start()]):
            return True
        position = match.start() + 1
    return False


def scan_untrusted(text: str) -> tuple[str, ...]:
    """Return sorted signal names. An empty result does not mean a text is safe."""
    signals = set()
    if "<!--" in text:
        signals.add("hidden_comment")
    if any(unicodedata.category(char) == "Cf" for char in text):
        signals.add("invisible_characters")
    visible = strip_invisible(normalize(text))
    if _ENCODED.search(visible):
        signals.add("encoded_payload")
    folded = " ".join(visible.lower().split())
    for name, pattern in _PATTERNS.items():
        if _has_unnegated_match(pattern, folded):
            signals.add(name)
    return tuple(sorted(signals))
