"""Explicit anchors and a conservative top-k cluster sharpness gate."""

import math
import re
import statistics
from collections import Counter
from pathlib import Path

from ..safety import atomic_json, read_json

ALIASES = {
    "auth": ("인증", "로그인", "권한"), "cache": ("캐시", "저장", "재사용"),
    "parse": ("파싱", "구문", "분석"), "validate": ("검증", "유효성", "확인"),
    "session": ("세션", "대화", "인계"), "token": ("토큰", "쿼터", "사용량"),
    "retry": ("재시도", "복구", "실패"), "timeout": ("시간초과", "지연", "대기"),
    "test": ("테스트", "검사", "실패"), "config": ("설정", "환경", "옵션"),
    "index": ("인덱스", "색인", "탐색"), "split": ("분할", "나누기", "쪼개기"),
    "handoff": ("인계", "인수인계", "전환"), "lock": ("동시성", "잠금", "락"),
    "render": ("출력", "표시", "렌더링"), "read": ("읽기", "불러오기", "조회"),
}
_WORDS = re.compile(r"[A-Za-z][A-Za-z0-9]*|[가-힣]+")
_PATH = re.compile(r"(?:[A-Za-z]:)?[\w./-]+\.(?:pyi?|tsx?|jsx?|go|rs|md|toml|json|ya?ml)(?![\w.])")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_STOP = frozenset("a an and bug change fix in it of on refactor should the this to update with please 다시 수정 개선 함수 코드에서".split())


def paths_in(prompt):
    return tuple(dict.fromkeys(value.removeprefix("./") for value in _PATH.findall(prompt)))


def words(text):
    return {word.lower() for word in _WORDS.findall(_CAMEL.sub(" ", text)) if word.lower() not in _STOP}


def aliases_for(symbol):
    return {alias for word in words(symbol.name + " " + Path(symbol.path).stem)
            for alias in ALIASES.get(word, ())}


def write_aliases(project, symbols):
    aliases = {symbol.id: sorted(aliases_for(symbol)) for symbol in symbols if aliases_for(symbol)}
    atomic_json(project.state(create=True) / "aliases.generated.json", aliases)


def select(prompt, symbols, files, recent, aliases=None, *, fuzzy=True, anchors=None):
    paths = paths_in(prompt) if anchors is None else anchors
    selected_files = list(dict.fromkeys(path for path in (*paths, *recent) if path in files))
    for path in paths:
        matches = [name for name in files if Path(name).name == path]
        if len(matches) == 1 and matches[0] not in selected_files:
            selected_files.append(matches[0])
    exact = set(re.findall(r"(?<![\w])(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?![\w])", prompt))
    symbols = sorted(symbols, key=lambda item: (item.path, item.start, item.name))
    anchored = [s for s in symbols if (s.name in exact or s.name.rsplit(".", 1)[-1] in exact)
                and s.name.rsplit(".", 1)[-1].lower() not in _STOP]
    anchored_paths = {symbol.path for symbol in anchored}
    anchored.extend(next((s for s in symbols if s.path == path), None)
                    for path in selected_files if path not in anchored_paths)
    anchored = [symbol for symbol in anchored if symbol is not None]
    if anchored or selected_files or not fuzzy:
        return anchored, selected_files

    query = words(prompt)
    for english, options in ALIASES.items():
        if any(alias in prompt for alias in options):
            query.add(english)
    documents = [words(item.name + " " + Path(item.path).stem + " " + item.signature) for item in symbols]
    frequency = Counter(word for document in documents for word in document & query)
    ranked = []
    for item, document in zip(symbols, documents):
        score = sum(math.log1p(len(symbols) / frequency[word]) for word in document & query)
        names = (aliases or {}).get(item.id, aliases_for(item))
        score += 0.75 * sum(name in prompt for name in names)
        ranked.append((score, item))
    ranked.sort(key=lambda pair: -pair[0])
    choices = []
    for k in range(1, min(3, len(ranked)) + 1):
        top = [pair[0] for pair in ranked[:k]]
        rest = [pair[0] for pair in ranked[k:]] or [0.0]
        gap = (statistics.mean(top) - statistics.mean(rest)) / max(1.0, statistics.pstdev(rest))
        boundary = top[-1] - rest[0]
        if top[-1] >= 1.5 and gap >= 1.6 and boundary >= 0.65:
            choices = [pair[1] for pair in ranked[:k]]
    return choices, []


def custom_aliases(project):
    values = read_json(project.root / ".qmh-aliases.json", default={})
    if not isinstance(values, dict) or any(not isinstance(items, list) or len(items) > 32 or
                                           any(not isinstance(item, str) or not item for item in items)
                                           for items in values.values()):
        raise ValueError(".qmh-aliases.json must map symbol IDs to alias arrays")
    return values
