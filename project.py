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
from pathlib import Path, PureWindowsPath
from typing import Optional

FILE_LIMIT = 96 * 1024
TOTAL_LIMIT = 256 * 1024
COUNT_LIMIT = 16
INDEX_LIMIT = 350
SKIP_DIRECTORIES = {"node_modules", "vendor", "__pycache__", "dist", "build", "target", "venv"}
SKIP_SUFFIXES = {".exe", ".dll", ".bin", ".zip", ".pdf", ".png", ".jpg", ".gif", ".ico", ".pem", ".key", ".pfx"}


@dataclass(frozen=True)
class Snapshot:
    path: Path
    raw: Optional[bytes]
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


def checked_path(root, path, *, new=False):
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
    if new:
        try:
            path.lstat()
        except FileNotFoundError:
            return relative.as_posix()
        raise ValueError("A file already exists at that path.")
    inspect_path(path)
    return relative.as_posix()


def relative_file(root, name):
    if not isinstance(name, str) or not name or len(name) > 512:
        raise ValueError("Use a project-relative file path.")
    parts = name.split("/")
    if any(
        not part or part in (".", "..") or part.endswith((".", " "))
        or any(character in '<>:"\\|?*' or not character.isprintable() for character in part)
        or PureWindowsPath(part).is_reserved() or part.lower() in (".git", ".hg", ".svn")
        for part in parts
    ):
        raise ValueError("Use a project-relative file path.")
    return root.joinpath(*parts)


def project_index(root):
    """Collect a bounded list of small project filenames without reading them."""
    for parent in (*reversed(root.parents), root):
        inspect_path(parent, directory=True)
    matches = []
    directories = [root]
    scanned = 0
    while directories:
        folder = directories.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    scanned += 1
                    if scanned > 5000 or len(matches) >= INDEX_LIMIT:
                        return sorted(matches)
                    if entry.name.startswith(".") or entry.name.lower() in SKIP_DIRECTORIES:
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        directories.append(Path(entry.path))
                    elif stat.S_ISREG(info.st_mode) and info.st_size <= FILE_LIMIT:
                        path = Path(entry.path)
                        name = path.relative_to(root).as_posix()
                        if path.suffix.lower() not in SKIP_SUFFIXES and len(name) <= 512:
                            matches.append(name)
        except OSError:
            if folder == root:
                raise
    return sorted(matches)


def read_project(root, paths):
    if len(paths) > COUNT_LIMIT:
        raise ValueError("Choose up to {} files.".format(COUNT_LIMIT))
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


def parse_proposal(output, snapshots, root=None, index=()):
    try:
        result = json.loads(output)
        summary, entries = result["summary"], result["edits"]
        if not isinstance(summary, str) or not isinstance(entries, list) or len(entries) > COUNT_LIMIT:
            raise ValueError()
        changes = {}
        seen = set()
        destinations = {}
        for edit in entries:
            name, content = edit["path"], edit["content"]
            if not isinstance(name, str) or not isinstance(content, str) or "\x00" in content:
                raise ValueError()
            key = os.path.normcase(name)
            if key in seen:
                raise ValueError()
            seen.add(key)
            raw = content.encode("utf-8")
            if len(raw) > FILE_LIMIT:
                raise ValueError()
            if name in snapshots:
                if content != snapshots[name].text:
                    changes[name] = content
            elif root is not None and edit.get("create") is True:
                path = relative_file(root, name)
                checked_path(root, path, new=True)
                destinations[name] = Snapshot(path, None, "")
                changes[name] = content
            else:
                raise ValueError()
        requested = result.get("read", [])
        command = result.get("command")
        if (not isinstance(requested, list) or len(requested) > COUNT_LIMIT
                or any(not isinstance(name, str) or name not in index for name in requested)):
            raise ValueError()
        if root is None:
            return summary, changes
        return summary, changes, destinations, list(dict.fromkeys(requested)), command
    except (ValueError, TypeError, KeyError, OSError):
        raise ValueError("The model returned an invalid proposal. Try asking for a smaller edit.") from None


def diff_text(name, before, after):
    def lines(text):
        # Keep line-ending and control-character changes distinguishable in the review.
        return [ascii(line) + "\n" for line in text.splitlines(keepends=True)]

    return "".join(difflib.unified_diff(lines(before), lines(after), "Before/" + name, "After/" + name))


def apply_edit(root, snapshot, content):
    write_file(root, snapshot, encode_text(snapshot, content))


def encode_text(snapshot, content):
    encoding = "utf-8-sig" if snapshot.raw and snapshot.raw.startswith(codecs.BOM_UTF8) else "utf-8"
    return content.encode(encoding)


def write_file(root, snapshot, raw):
    path = snapshot.path
    new = snapshot.raw is None
    checked_path(root, path, new=new)
    fd, temporary = tempfile.mkstemp(prefix=".project-file-assistant-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        checked_path(root, path, new=new)
        if new:
            if os.name == "nt":
                # Windows rename fails when the destination already exists.
                os.rename(temporary, path)
            else:
                os.link(temporary, path)
            return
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


def undo_edit(root, original, saved_content):
    path = original.path
    saved = encode_text(original, saved_content)
    if original.raw is None:
        checked_path(root, path)
        with path.open("rb") as current:
            if current.read(len(saved) + 1) != saved:
                raise ValueError("This file was edited after creation. Its contents were kept.")
        path.unlink()
    else:
        write_file(root, Snapshot(path, saved, saved_content), original.raw)
