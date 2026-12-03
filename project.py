"""Read selected UTF-8 text files and apply individually reviewed replacements."""

import codecs
import ctypes
import difflib
import json
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

FILE_LIMIT = 96 * 1024
TOTAL_LIMIT = 256 * 1024
COUNT_LIMIT = 16


@dataclass(frozen=True)
class Snapshot:
    path: Path
    raw: bytes
    text: str


def inspect_path(path, *, directory=False):
    attrs = path.lstat()
    is_link = stat.S_ISLNK(attrs.st_mode) or (
        getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if is_link or not expected(attrs.st_mode):
        raise ValueError("Choose an ordinary {}. Links and junctions are excluded.".format(
            "folder" if directory else "file"
        ))


def checked_path(root, path):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Choose a file inside your project folder.")
    try:
        relative = path.relative_to(root)
    except ValueError:
        raise ValueError("Choose a file inside your project folder.") from None
    if not relative.parts or (os.name == "nt" and any(":" in part for part in relative.parts)):
        raise ValueError("Choose an ordinary file inside your project folder.")
    for parent in reversed(path.parents):
        inspect_path(parent, directory=True)
    inspect_path(path)
    return relative.as_posix()


def read_project(root, paths):
    if not 1 <= len(paths) <= COUNT_LIMIT:
        raise ValueError("Choose between 1 and {} files.".format(COUNT_LIMIT))
    snapshots = {}
    total = 0
    for path in paths:
        name = checked_path(root, path)
        with path.open("rb") as source:
            raw = source.read(FILE_LIMIT + 1)
        if len(raw) > FILE_LIMIT:
            raise ValueError("{} exceeds the 96 KiB per-file limit.".format(name))
        total += len(raw)
        if total > TOTAL_LIMIT:
            raise ValueError("The selected files exceed the 256 KiB total limit.")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("{} must be UTF-8 text.".format(name)) from None
        if "\x00" in text:
            raise ValueError("{} contains binary data.".format(name))
        snapshots[name] = Snapshot(path, raw, text)
    return snapshots


def parse_proposal(output, snapshots):
    try:
        result = json.loads(output)
        summary, entries = result["summary"], result["edits"]
        if not isinstance(summary, str) or not isinstance(entries, list):
            raise ValueError()
        changes = {}
        seen = set()
        for edit in entries:
            name, content = edit["path"], edit["content"]
            if name not in snapshots or name in seen or not isinstance(content, str) or "\x00" in content:
                raise ValueError()
            seen.add(name)
            raw = content.encode("utf-8")
            if len(raw) > FILE_LIMIT:
                raise ValueError()
            if content != snapshots[name].text:
                changes[name] = content
        return summary, changes
    except (ValueError, TypeError, KeyError):
        raise ValueError("The model returned an invalid proposal. Try asking for a smaller edit.") from None


def diff_text(name, before, after):
    def lines(text):
        # Keep line-ending and control-character changes distinguishable in the review.
        return [ascii(line) + "\n" for line in text.splitlines(keepends=True)]

    return "".join(difflib.unified_diff(lines(before), lines(after), "Before/" + name, "After/" + name))


def apply_edit(root, snapshot, content):
    path = snapshot.path
    checked_path(root, path)
    encoding = "utf-8-sig" if snapshot.raw.startswith(codecs.BOM_UTF8) else "utf-8"
    fd, temporary = tempfile.mkstemp(prefix=".project-file-assistant-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(content.encode(encoding))
            output.flush()
            os.fsync(output.fileno())
        checked_path(root, path)
        with path.open("rb") as current:
            if current.read(len(snapshot.raw) + 1) != snapshot.raw:
                raise ValueError("This file changed since the proposal. Request a new edit before saving.")
        if os.name == "nt":
            # ReplaceFileW keeps the destination's Windows ACL and file attributes.
            replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
            replace.argtypes = [ctypes.c_wchar_p] * 3 + [ctypes.c_uint32] + [ctypes.c_void_p] * 2
            replace.restype = ctypes.c_int
            if not replace(str(path), temporary, None, 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            shutil.copymode(path, temporary)
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
