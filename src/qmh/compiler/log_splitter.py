"""Split logs into bounded spans without breaking paths, versions or abbreviations."""

import re

MAX_TOKENS = 36
_ABBR_PAT = re.compile(
    r"(?<!\w)(?:(?:[A-Za-z]\.){2,}|(?:Mr|Mrs|Dr|vs|etc|Fig|No)\.)(?!\w)", re.IGNORECASE
)
_TOKEN = re.compile(r"\S+")
_BREAK = re.compile(r"(?<=[.!?])\s+|\r?\n+")


def split_log(text, max_tokens=MAX_TOKENS):
    """Return spans of at most 36 whitespace-delimited tokens, in source order."""
    if not 1 <= max_tokens <= MAX_TOKENS:
        raise ValueError(f"max_tokens must be between 1 and {MAX_TOKENS}")
    abbreviation_ends = {match.end() for match in _ABBR_PAT.finditer(text)}
    spans = []
    start = 0
    for match in _BREAK.finditer(text):
        if match.start() in abbreviation_ends and "\n" not in match[0]:
            continue
        spans.append(text[start:match.start()])
        start = match.end()
    spans.append(text[start:])
    result = []
    for span in spans:
        tokens = list(_TOKEN.finditer(span))
        for index in range(0, len(tokens), max_tokens):
            group = tokens[index:index + max_tokens]
            result.append(span[group[0].start():group[-1].end()])
    return result
