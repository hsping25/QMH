"""Small JSONC object editor that preserves surrounding comments and layout."""

import json
import re

_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\r\n]*|,(?=(?:\s|/\*.*?\*/|//[^\r\n]*)*[}\]])', re.S)
_COMMENTS = re.compile(r'"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\r\n]*', re.S)
_DECODER = json.JSONDecoder()


def _clean(text):
    return _TOKEN.sub(lambda m: m[0] if m[0].startswith('"') else re.sub(r'[^\r\n]', ' ', m[0]), text)


def loads(text):
    return json.loads(_clean(text))


def _space(text, position):
    while position < len(text) and text[position].isspace():
        position += 1
    return position


def _members(clean, start):
    if clean[start] != "{":
        raise ValueError("Expected a settings object")
    cursor = _space(clean, start + 1)
    while clean[cursor] != "}":
        key, end = _DECODER.raw_decode(clean, cursor)
        value = _space(clean, _space(clean, end) + 1)
        _, end = _DECODER.raw_decode(clean, value)
        yield key, cursor, value, end
        cursor = _space(clean, end)
        if clean[cursor] == ",":
            cursor = _space(clean, cursor + 1)


def set_member(text, group, key, value):
    clean = _clean(text)
    start = _space(clean, 0)
    top = {name: offset for name, _, offset, _ in _members(clean, start)}
    if group in top:
        start = top[group]
    else:
        key, value = group, {key: value}
    members = list(_members(clean, start))
    encoded = json.dumps(value, ensure_ascii=True)
    for name, _, offset, end in members:
        if name == key:
            return text[:offset] + encoded + text[end:]
    addition = "\n  " + json.dumps(key) + ": " + encoded + ("," if members else "") + "\n"
    return text[:start + 1] + addition + text[start + 1:]


def remove_member(text, group, key, *, remove_group=False):
    clean = _clean(text)
    top = list(_members(clean, _space(clean, 0)))
    start = next((offset for name, _, offset, _ in top if name == group), None)
    if start is None:
        return text
    members = list(_members(clean, start))
    if remove_group and len(members) == 1 and members[0][0] == key:
        members, key = top, group
    for i, (name, begin, _, end) in enumerate(members):
        if name == key:
            delimiters = _COMMENTS.sub(lambda m: m[0] if m[0].startswith('"') else re.sub(r'[^\r\n]', ' ', m[0]), text)
            following = _space(delimiters, end)
            if delimiters[following] == ",":
                return text[:begin] + text[end:following] + text[following + 1:]
            elif i:
                begin = _space(clean, members[i - 1][3])
            return text[:begin] + text[end:]
    return text
