"""Sprite files on disk: locking, atomic saves and a bounded undo history."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

from .doc import GridError, Sprite

ALPHABET = "ACEFHJKLMNPRTXY34679"  # nothing that is easily misread
CODES_NEEDED = True  # tests switch this off
UNDO_STEPS = 100
UNDO_BYTES = 50_000_000


if os.name == "nt":
    import msvcrt

    def _lock(handle) -> None:
        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:  # someone else has it
                time.sleep(0.02)

    def _unlock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(handle) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX)

    def _unlock(handle) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)


def _replace(temp: str, path: Path) -> None:
    """os.replace, but Windows refuses while another program has the file open, if only for a moment."""
    for wait in (0.01, 0.03, 0.1, 0.3, 0.6, None):
        try:
            return os.replace(temp, path)
        except PermissionError:
            if os.name != "nt" or wait is None:
                raise
            time.sleep(wait)


def write_atomic(path: Path, data: bytes) -> None:
    if path.is_dir():
        raise GridError(f"{path} is a folder")
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
        os.chmod(temp, mode)
        _replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _real(path: Path) -> str:
    """Where a path really leads. On Windows, resolve() may leave a \\\\?\\ prefix on if a folder appears meanwhile."""
    real = str(path.resolve())
    if real.startswith("\\\\?\\UNC\\"):
        return "\\\\" + real[8:]
    return real.removeprefix("\\\\?\\")


def cache_dir(path: Path, create=True) -> Path:
    """Undo history and previews live here, ignored by git."""
    base = path.parent / ".gridiron"
    folder = base / path.name
    # A cloned project could hold links here that lead somewhere else.
    if Path(_real(folder)) != Path(_real(path.parent)) / ".gridiron" / path.name:
        raise GridError(f"{base} contains a link to another place; remove it")
    if create:
        folder.mkdir(parents=True, exist_ok=True)
        ignore = base / ".gitignore"
        if not ignore.exists():
            try:  # not a replace: several sprites may be doing this at once, which Windows refuses
                with open(ignore, "xb") as f:
                    f.write(b"*\n")
            except FileExistsError:
                pass
    return folder


def open_plain(path: Path, flags: int) -> int:
    """Open a file, refusing to follow a link."""
    if path.is_symlink():  # O_NOFOLLOW closes the gap after this check, where the system has it
        raise GridError(f"{path} is a link; remove it")
    extra = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
    try:
        return os.open(path, flags | extra, 0o644)
    except OSError as e:
        if path.is_symlink():
            raise GridError(f"{path} is a link; remove it") from e
        raise


@contextmanager
def locked(path: Path):
    """One writer at a time per sprite, across processes."""
    if not path.parent.is_dir():
        raise GridError(f"folder {path.parent} does not exist")
    if path.is_dir():
        raise GridError(f"{path} is a folder, not a sprite file")
    with os.fdopen(open_plain(cache_dir(path) / "lock", os.O_RDWR | os.O_CREAT), "r+") as handle:
        _lock(handle)
        try:
            yield
        finally:
            _unlock(handle)


def read(path: Path) -> Sprite:
    try:
        return Sprite.loads(path.read_text("utf-8"), path.name)
    except FileNotFoundError:
        raise GridError(f"no sprite at {path}; make one with create") from None
    except (OSError, UnicodeDecodeError) as e:
        raise GridError(f"cannot read {path}: {e}") from None


def _digest(path: Path, code: str) -> str:
    return hashlib.sha256(f"{path.name} {code}".encode()).hexdigest()


def _codes(path: Path) -> list[dict]:
    try:
        found = json.loads((cache_dir(path, create=False) / "seen.json").read_text())
        return [c for c in found if isinstance(c, dict) and "code" in c]
    except (OSError, ValueError, TypeError):
        return []


def new_code() -> str:
    while True:
        code = "".join(secrets.choice(ALPHABET) for _ in range(4))
        if not code.isdigit():  # some clients would send that as a number
            return code


def issue_codes(path: Path, edited: bool, frames=(), region=None, count=1) -> list[str]:
    """Codes to print inside the next picture or pictures. An edit cancels every earlier code. Call inside locked().

    `frames` (ids) and `region` say what the pictures show. Only digests are kept, so that a code is not
    come across by accident; someone determined to work it out could.
    """
    codes = [new_code() for _ in range(count)]
    known = [] if edited else _codes(path)
    known += [{"code": _digest(path, code), "frames": list(frames), "region": region} for code in codes]
    write_atomic(cache_dir(path) / "seen.json", json.dumps(known[-60:]).encode())
    return codes


def code_for_look(path: Path, rev: int, frames, region=None) -> list[str] | None:
    """None if the sprite has changed since `rev`, so that an outdated picture never gets a code."""
    try:
        with locked(path):
            return issue_codes(path, False, frames, region) if read(path).rev == rev else None
    except OSError:
        return []  # a read-only folder can be looked at, but not drawn in


def split_codes(seen) -> list[str]:
    """The codes in what was sent: "AB3K", "seen: ab3k", "A B 3 K" or several one after another."""
    if not isinstance(seen, str) or len(seen) > 2000:
        return []
    letters = re.sub(r"[^A-Z0-9]", "", re.sub(r"\bSEEN\b", "", seen.upper()))
    return [letters[n : n + 4] for n in range(0, len(letters), 4)] if len(letters) % 4 == 0 else []


def check_seen(path: Path, seen, frame=None, box=None) -> None:
    """Refuse a step whose sender cannot say what is printed in the latest picture. Call inside locked().

    With `frame` (an id) and `box`, the picture must have shown that place.
    """
    known, sent = _codes(path), split_codes(seen)
    if not CODES_NEEDED or not known:
        return
    match = [c for c in known if len(sent) == 1 and c["code"] == _digest(path, sent[0])]
    if match and frame is not None:
        def covers(c):
            if frame not in c["frames"]:
                return False
            if box is None:
                return True  # the place itself is no longer on the canvas
            x, y, w, h = box
            rx, ry, rw, rh = c["region"] or (0, 0, 10**9, 10**9)
            return rx <= x and ry <= y and x + w <= rx + rw and y + h <= ry + rh
        if not any(map(covers, match)):
            raise GridError("that picture did not show the place this is about. Nothing was done. View that frame and area, "
                            "check the result, then give the code printed there")
        return
    if match:
        return
    raise GridError(
        ("that is not the code from the latest picture of this sprite (another agent may have changed it since)" if seen
         else "this step needs seen")
        + ". Nothing was done. Every picture has a code printed at the bottom. Open the latest one, judge what it shows, then "
        "give its code as seen. Each edit makes a new picture, so edits cannot be sent together; view gives a fresh one")


def _history(path: Path) -> list[Path]:
    return sorted(cache_dir(path).glob("undo-*.gz"))


def save(path: Path, sprite: Sprite, remember=True, drawing=True) -> None:
    """Call inside locked(). Keeps the file being replaced as an undo step. `rev` counts changes to the drawing."""
    if remember and path.exists():
        history = _history(path)
        number = int(history[-1].stem.split("-")[1]) + 1 if history else 1
        write_atomic(cache_dir(path) / f"undo-{number:09d}.gz", gzip.compress(path.read_bytes(), 5))
        history = _history(path)
        total = sum(p.stat().st_size for p in history)
        while len(history) > UNDO_STEPS or (total > UNDO_BYTES and len(history) > 1):
            total -= history[0].stat().st_size
            history.pop(0).unlink()
    sprite.rev += drawing
    write_atomic(path, sprite.dumps().encode())


def undo(path: Path, steps: int, seen, showing) -> tuple[Sprite, int, Sprite, list[str]]:
    """Returns the restored sprite, the steps taken, the sprite as it was and a code for the picture.

    `showing` works out from both sprites which frames (ids) and region the picture will show.
    """
    with locked(path):
        check_seen(path, seen)
        history = _history(path)
        try:
            current = read(path)
        except GridError as e:
            if path.exists() and history:
                raise GridError(f"{e}. Undo needs a readable sprite; earlier versions are in {history[-1].parent} (undo-*.gz)") from None
            raise
        if not history:
            raise GridError("nothing to undo")
        steps = min(steps, len(history))
        try:
            sprite = Sprite.loads(gzip.decompress(history[-steps].read_bytes()).decode(), path.name)
        except (OSError, EOFError, zlib.error, UnicodeDecodeError) as e:
            raise GridError(f"the undo step {history[-steps].name} is damaged: {e}") from None
        sprite.rev = current.rev  # revisions only ever go up
        sprite.next_frame = max(sprite.next_frame, current.next_frame)  # frame ids are never reused
        sprite.references = current.references  # undo is for drawing, not for links to art
        save(path, sprite, remember=False)
        for old in history[-steps:]:
            old.unlink()
        return sprite, steps, current, issue_codes(path, True, *showing(sprite, current))


def exported(file: Path, data: bytes) -> None:
    """Write an exported file and remember its contents, so that a later export may replace it."""
    write_atomic(file, data)
    write_atomic(cache_dir(file) / "exported", hashlib.sha256(data).hexdigest().encode())


def is_unchanged_export(file: Path) -> bool:
    try:
        known = (cache_dir(file, create=False) / "exported").read_text()
        return known == hashlib.sha256(file.read_bytes()).hexdigest()
    except (OSError, UnicodeDecodeError):
        return False


def forget(path: Path) -> None:
    """Start clean when a deleted sprite's name is used again. Old notes are set aside, not lost."""
    notes = cache_dir(path) / "notes.jsonl"
    if notes.exists():
        notes.rename(notes.with_name(f"notes-{time.time_ns()}.jsonl"))
    for old in (*_history(path), cache_dir(path) / "reviewed.json", cache_dir(path) / "seen.json"):
        old.unlink(missing_ok=True)
