"""Incremental Python/TypeScript symbol index, with a dependency-free Python fallback."""

import ast
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from ..safety import wal_database
from ..workspace import changed_paths, excluded_descendants, relative, source, source_paths

_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_DAEMON_INDEX_BYTES = 2 * 1024 * 1024
_MAX_FILE_SYMBOLS = 128
_MAX_ROW_BYTES = 256 * 1024


@dataclass(frozen=True)
class Symbol:
    path: str
    name: str
    start: int
    end: int
    signature: str
    body: str
    calls: tuple[str, ...]

    @property
    def id(self):
        return f"{self.path}::{self.name}"

    @property
    def size(self):
        return sum(map(sys.getsizeof, (self, self.__dict__, self.name, self.signature, self.body, self.calls, *self.calls)))


def _symbol(path, name, lines, start, end, header_end, *, bounded=False):
    body = "\n".join(lines[start - 1:end])
    header = " ".join(lines[start - 1:header_end])
    if bounded:
        header = header[:2048]
    signature = " ".join(header.split())[:360]
    calls = sorted(set(_CALL.findall(body[:8000] if bounded else body)) - {name.rsplit(".", 1)[-1]})
    # An oversized body could never be an L2 entry within the context cap.
    if bounded:
        body = body if len(body) <= 8000 else ""
        calls = calls[:64]
    return Symbol(path, name, start, end, signature, body, tuple(calls))


def _python(path, text, *, bounded=False):
    try:
        tree = ast.parse(text)
    except (SyntaxError, RecursionError):
        return []
    lines = text.splitlines()
    symbols = []

    def visit(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if bounded and len(symbols) >= _MAX_FILE_SYMBOLS:
                return
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                first = min([child.lineno, *(item.lineno for item in child.decorator_list)])
                header = max(child.lineno, child.body[0].lineno - 1)
                item = _symbol(path, name, lines, first, child.end_lineno, header, bounded=bounded)
                # A one-line definition's body is deliberately absent from L1.
                if child.lineno == child.body[0].lineno:
                    head = lines[child.lineno - 1].encode("utf-8")[:child.body[0].col_offset].decode().strip()
                    item = Symbol(path, name, first, child.end_lineno, head, item.body, item.calls)
                symbols.append(item)
                visit(child, name + ".")
            else:
                visit(child, prefix)
    try:
        visit(tree)
    except RecursionError:
        pass
    return symbols


class Parsers:
    def __init__(self, *, bounded=False):
        self._parsers = {}
        self.bounded = bounded

    def parser(self, suffix):
        if suffix not in self._parsers:
            try:
                from tree_sitter import Language, Parser

                if suffix in (".py", ".pyi"):
                    from tree_sitter_python import language
                else:
                    from tree_sitter_typescript import language_tsx, language_typescript
                    language = language_tsx if suffix in (".tsx", ".jsx") else language_typescript
                self._parsers[suffix] = Parser(Language(language()))
            except (ImportError, ValueError, TypeError):
                self._parsers[suffix] = None
        return self._parsers[suffix]

    def symbols(self, path, text):
        suffix = Path(path).suffix
        if suffix not in (".py", ".pyi", ".ts", ".tsx", ".js", ".jsx"):
            return []
        parser = self.parser(suffix)
        if parser is None:
            return _python(path, text, bounded=self.bounded) if suffix in (".py", ".pyi") else []
        raw = text.encode()
        lines = text.splitlines()
        tree = parser.parse(raw)
        if tree.root_node.has_error and suffix in (".py", ".pyi"):
            return _python(path, text, bounded=self.bounded)
        definitions = {"function_definition", "class_definition", "function_declaration", "class_declaration",
                       "interface_declaration", "method_definition", "type_alias_declaration"}
        symbols = []
        pending = [(tree.root_node, "")]
        while pending and (not self.bounded or len(symbols) < _MAX_FILE_SYMBOLS):
            node, prefix = pending.pop()
            start_row = node.start_point.row
            if node.type == "decorated_definition":
                node = node.child_by_field_name("definition") or node
            named = node.child_by_field_name("name")
            value = node.child_by_field_name("value")
            is_arrow = node.type == "variable_declarator" and value is not None and value.type == "arrow_function"
            if named is not None and (node.type in definitions or is_arrow):
                name = prefix + raw[named.start_byte:named.end_byte].decode()
                first = start_row + 1
                end = node.end_point.row + int(node.end_point.column != 0)
                body = (value if is_arrow else node).child_by_field_name("body")
                header_end = body.start_byte if body is not None else node.end_byte
                signature = " ".join(raw[node.start_byte:header_end].decode().split())[:360]
                item = _symbol(path, name, lines, first, max(first, end), first, bounded=self.bounded)
                symbols.append(Symbol(path, name, first, max(first, end), signature, item.body, item.calls))
                prefix = name + "."
            pending.extend((child, prefix) for child in reversed(node.named_children))
        return symbols


class Index:
    def __init__(self, project, *, bounded=False):
        self.project = project
        self.parsers = Parsers(bounded=bounded)
        self.files = {}
        self.recent = ()
        self.refreshed = float("-inf")
        self.bounded = bounded
        self.excluded = excluded_descendants(project.root)

    def refresh(self, *, anchors=(), max_age=0, passive=False):
        now = time.monotonic()
        self.excluded = excluded_descendants(self.project.root)
        cached = now - self.refreshed < max_age and (not self.bounded or all(self.current(name) for name in anchors))
        if cached and self.bounded:
            return self
        if not cached:
            self.recent = () if passive else changed_paths(self.project)
            names = (*anchors, *source_paths(self.project, passive=passive), *self.recent)
            next_files = {}
        else:
            names = (*self.recent, *anchors)
            next_files = self.files.copy()
        remaining = _DAEMON_INDEX_BYTES
        for name in dict.fromkeys(names):
            try:
                name = relative(self.project.root, name, excluded=self.excluded)
                info = (self.project.root / name).stat()
                stamp = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)
                old = self.files.get(name)
                if old and old[0] == stamp:
                    symbols = old[1]
                elif not self.bounded or remaining > 0:
                    symbols = self.parsers.symbols(name, source(self.project.root, name, excluded=self.excluded))
                else:
                    continue
            except (ValueError, OSError):
                next_files.pop(name, None)
                continue
            except MemoryError:
                if not self.bounded:
                    raise
                continue
            if self.bounded:
                cost = sum(symbol.size for symbol in symbols)
                if cost > remaining:
                    continue
                remaining -= cost
            next_files[name] = (stamp, symbols)
        self.files = next_files
        if not cached:
            self.refreshed = now
        return self

    def current(self, name):
        try:
            name = relative(self.project.root, name, excluded=self.excluded)
            info = (self.project.root / name).stat()
            stamp = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)
            return name in self.files and self.files[name][0] == stamp
        except (OSError, ValueError):
            return False

    def persist(self):
        path = self.project.state(create=True) / "graph.db"
        with wal_database(path) as db:
            if self.bounded:
                db.execute("PRAGMA cache_size=-256")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS source_index (path TEXT PRIMARY KEY, stamp TEXT, symbols TEXT)")
            existing = {row["path"]: (row["stamp"], row["has_symbols"]) for row in db.execute(
                "SELECT path,stamp,symbols != '[]' AS has_symbols FROM source_index")}
            db.executemany("DELETE FROM source_index WHERE path=?", ((name,) for name in existing.keys() - self.files.keys()
                                                                   if not (self.project.root / name).is_file()))
            for name, (stamp, symbols) in self.files.items():
                serialized = json.dumps(stamp)
                previous_stamp, has_symbols = existing.get(name, (None, False))
                if (serialized != previous_stamp or (symbols and not has_symbols)) and self.current(name):
                    values = json.dumps([asdict(s) for s in symbols], ensure_ascii=True)
                    if len(values) <= _MAX_ROW_BYTES or not self.bounded:
                        db.execute("INSERT OR REPLACE INTO source_index VALUES (?,?,?)", (name, serialized, values))

    def load(self):
        try:
            path = self.project.state() / "graph.db"
        except FileNotFoundError:
            return self
        if path.is_file():
            with wal_database(path) as db:
                if self.bounded:
                    db.execute("PRAGMA cache_size=-256")
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_index'").fetchone():
                    return self  # Another process may have opened a new DB before populating it.
                sql = "SELECT path,stamp,symbols FROM source_index"
                if self.bounded:
                    sql += f" WHERE length(symbols) <= {_MAX_ROW_BYTES} LIMIT 500"
                remaining = _DAEMON_INDEX_BYTES
                for row in db.execute(sql):
                    values = json.loads(row["symbols"])
                    if not values and Path(row["path"]).suffix in (".ts", ".tsx", ".js", ".jsx"):
                        continue  # A later process may have Tree-sitter available.
                    for value in values:
                        value["calls"] = tuple(value["calls"])
                    symbols = [Symbol(**value) for value in values]
                    if self.bounded:
                        cost = sum(symbol.size for symbol in symbols)
                        if cost > remaining:
                            break
                        remaining -= cost
                    self.files[row["path"]] = (tuple(json.loads(row["stamp"])), symbols)
        return self

    @property
    def symbols(self):
        return [symbol for _, symbols in self.files.values() for symbol in symbols]
