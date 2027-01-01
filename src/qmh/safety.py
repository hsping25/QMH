"""Filesystem primitives and the fail-open boundary for Claude hooks."""

import errno
import json
import os
import stat
import time
from contextlib import contextmanager

CONTEXT_LIMIT = 8_000
LOG_LIMIT = 5_000_000
_OPEN_TAG = '<qmh_repo_data untrusted="true">\n'
_CLOSE_TAG = '\n</qmh_repo_data>'


def utc_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def repo_context(text, limit=CONTEXT_LIMIT, *, truncate=True):
    import re

    budget = min(limit, CONTEXT_LIMIT) - len(_OPEN_TAG) - len(_CLOSE_TAG)
    if budget < 1 or not text:
        return ""
    cleaned = re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "�", text)
    escaped = cleaned.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if len(escaped) > budget:
        if not truncate:
            return ""
        escaped = escaped[:budget - 1]
        if escaped.rfind("&") > escaped.rfind(";"):
            escaped = escaped[:escaped.rfind("&")]
        escaped += "…"
    return _OPEN_TAG + escaped + _CLOSE_TAG


def checked_dir(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise OSError(f"Expected a real directory: {path}")
    return path


def checked_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError(f"Expected a regular file with one link: {path}")
    return path


def read_text(path, *, limit):
    checked_file(path)
    with path.open("rb") as stream:
        # Start with the actual file size; a large configured limit should not
        # allocate a large buffer for each small settings or ledger file.
        size = os.fstat(stream.fileno()).st_size
        if size > limit:
            raise ValueError(f"File exceeds {limit} bytes: {path}")
        data = stream.read(size + 1)
        if len(data) > size and len(data) <= limit:
            data += stream.read(limit + 1 - len(data))
    if len(data) > limit:
        raise ValueError(f"File exceeds {limit} bytes: {path}")
    return data.decode("utf-8")


def read_json(path, *, default=None, limit=1024 * 1024):
    try:
        return json.loads(read_text(path, limit=limit))
    except FileNotFoundError:
        return default


def atomic_text(path, text, *, mode=None):
    atomic_bytes(path, text.encode("utf-8"), mode=mode)


def atomic_bytes(path, contents, *, mode=None):
    import tempfile

    checked_file(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            if mode is not None:
                os.chmod(temporary, mode)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=True, indent=2, allow_nan=False) + "\n")


def append_fd(path, *, flags=os.O_WRONLY | os.O_APPEND):
    checked_file(path)
    fd = os.open(path, flags | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) |
                 getattr(os, "O_BINARY", 0), 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(fd)
        raise OSError(f"Expected a regular file with one link: {path}")
    return fd


@contextmanager
def file_lock(path, *, timeout=3.0):
    fd = append_fd(path, flags=os.O_RDWR)
    try:
        with os.fdopen(fd, "r+b", buffering=0, closefd=False) as lock:
            if os.name == "nt":
                import msvcrt

                def acquire():
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                def acquire():
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            deadline = time.monotonic() + timeout
            while True:
                try:
                    acquire()
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EDEADLK):
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f"Lock busy: {path}") from exc
                    time.sleep(min(0.01, remaining))
            yield
    finally:
        os.close(fd)  # Closing the sole descriptor releases the lock on both platforms.


@contextmanager
def wal_database(path):
    import sqlite3

    for suffix in ("", "-wal", "-shm", "-journal"):
        checked_file(path.with_name(path.name + suffix))
    if not path.exists():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            checked_file(path)
        else:
            os.close(fd)
    conn = sqlite3.connect(path, timeout=3.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=3000")
        if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise sqlite3.OperationalError("Could not enable WAL")
        with conn:
            yield conn
    finally:
        conn.close()


def safe_log(directory, event, error):
    try:
        # Exception messages may include conversation contents or secrets.
        row = f"{utc_now()} {event}: {type(error).__name__}\n".encode("ascii")
        path = directory / "qmh.log"
        with file_lock(directory / "qmh.log.lock", timeout=0.05):
            try:
                size = checked_file(path).stat().st_size
            except FileNotFoundError:
                size = 0
            if size + len(row) > LOG_LIMIT:
                previous = checked_file(directory / "qmh.log.1")
                if size > LOG_LIMIT:  # Do not retain an oversized pre-rotation log.
                    path.unlink()
                else:
                    os.replace(path, previous)
            with os.fdopen(append_fd(path), "ab", buffering=0) as log:
                log.write(row)
    except Exception:
        pass


def fail_open(operation, *, timeout, report):
    """Give the host an empty success on error or when blocking I/O overruns."""
    import threading

    def expired():
        try:
            report(TimeoutError())
        finally:
            os._exit(0)

    watchdog = threading.Timer(timeout * 0.8, expired)
    watchdog.daemon = True
    watchdog.start()
    try:
        return operation()
    except Exception as exc:
        try:
            report(exc)
        except Exception:
            pass
        return None
    finally:
        watchdog.cancel()
