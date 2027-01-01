"""Recommend an edit form using a cheap, conservative token estimate."""

import re


def guidance(text):
    count = max(len(re.findall(r"\w+|[^\w\s]", text)), (len(text.encode("utf-8")) + 3) // 4)
    return "Search-Replace" if count < 300 else "structural diff or line-range patch"
