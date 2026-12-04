"""Read project filenames and apply reviewed text edits or file moves."""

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
PRIVATE_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".kdbx"}


@dataclass(frozen=True)
class Snapshot:
    path: Path
    raw: Optional[bytes]
    text: str


@dataclass(frozen=True)
class FileMove:
    source: Path
    target: Path
    signature: tuple


@dataclass(frozen=True)
class MoveReceipt:
    reverse: FileMove
    created_folders: tuple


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
    return attrs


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


def project_index(root, *, organizing=False):
    """Collect project filenames without reading their contents."""
    return sorted(name for _, name, _ in project_files(root, organizing=organizing, limit=INDEX_LIMIT))


def project_files(root, *, organizing=False, limit=None):
    for parent in (*reversed(root.parents), root):
        inspect_path(parent, directory=True)
    matches = 0
    excluded = PRIVATE_SUFFIXES if organizing else SKIP_SUFFIXES
    directories = [root]
    scanned = 0
    while directories:
        folder = directories.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    scanned += 1
                    if scanned > 20_000 or (limit is not None and matches >= limit):
                        return
                    if entry.name.startswith(".") or entry.name.lower() in SKIP_DIRECTORIES:
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        directories.append(Path(entry.path))
                    elif stat.S_ISREG(info.st_mode):
                        path = Path(entry.path)
                        name = path.relative_to(root).as_posix()
                        if ((organizing or info.st_size <= FILE_LIMIT)
                                and path.suffix.lower() not in excluded and len(name) <= 512):
                            matches += 1
                            yield path, name, info.st_size
        except OSError:
            if folder == root:
                raise


def search_project(root, query, *, contents=True, limit=80):
    """Search local filenames and small UTF-8 files. Nothing leaves the PC."""
    needle = query.strip().casefold()
    if not needle:
        raise ValueError("Enter a filename or text to search for.")
    names, lines = [], []
    remaining = 48 * 1024 * 1024
    for path, name, size in project_files(root, organizing=True):
        if needle in name.casefold() and len(names) < limit:
            names.append((name, None, ""))
        if len(names) == limit:
            break
        if (not contents or len(lines) >= limit or size > min(FILE_LIMIT, remaining)
                or path.suffix.lower() in SKIP_SUFFIXES):
            continue
        try:
            checked_path(root, path)
            with path.open("rb") as source:
                raw = source.read(min(FILE_LIMIT, remaining) + 1)
            if len(raw) > min(FILE_LIMIT, remaining):
                continue
            remaining -= len(raw)
            if b"\0" in raw:
                continue
            text = raw.decode("utf-8-sig")
        except (OSError, ValueError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if needle in line.casefold():
                lines.append((name, number, line.strip()[:240]))
                if len(lines) == limit:
                    break
    return sorted(names) + sorted(lines)[:max(0, limit - len(names))]


def move_signature(path):
    info = inspect_path(path)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def destination_folders(root, target, *, created=None):
    for parent in (*reversed(root.parents), root):
        inspect_path(parent, directory=True)
    folder = root
    for part in target.relative_to(root).parts[:-1]:
        folder /= part
        try:
            inspect_path(folder, directory=True)
        except FileNotFoundError:
            if created is None:
                return
            try:
                folder.mkdir()
            except FileExistsError:
                pass
                inspect_path(folder, directory=True)
            else:
                info = inspect_path(folder, directory=True)
                created.append((folder, info.st_dev, info.st_ino))


def check_move_target(root, target):
    destination_folders(root, target)
    try:
        target.lstat()
    except FileNotFoundError:
        return
    raise ValueError("The destination already exists.")


def parse_moves(output, root, names):
    try:
        result = json.loads(output)
        summary, proposals = result["summary"], result.get("moves", [])
        if not isinstance(summary, str) or not isinstance(proposals, list) or len(proposals) > INDEX_LIMIT:
            raise ValueError()
        known = set(names)
        targets = set()
        moves = {}
        for entry in proposals:
            old, new = entry["from"], entry["to"]
            source, target = relative_file(root, old), relative_file(root, new)
            if (old not in known or source == target or old in moves or target in targets
                    or any(part.startswith(".") for part in target.relative_to(root).parts)):
                raise ValueError()
            checked_path(root, source)
            check_move_target(root, target)
            moves[old] = FileMove(source, target, move_signature(source))
            targets.add(target)
        if any(parent in targets for target in targets for parent in target.parents):
            raise ValueError()
        return summary, moves
    except (ValueError, TypeError, KeyError, OSError, AttributeError):
        raise ValueError("The move plan contains a conflicting or unavailable path. Ask for a smaller plan.") from None


def remove_empty_folders(folders):
    for folder, device, inode in reversed(folders):
        try:
            for parent in reversed(folder.parents):
                inspect_path(parent, directory=True)
            info = inspect_path(folder, directory=True)
            if (info.st_dev, info.st_ino) == (device, inode):
                folder.rmdir()
        except (OSError, ValueError):
            pass


def apply_move(root, move):
    checked_path(root, move.source)
    if move_signature(move.source) != move.signature:
        raise ValueError("The source changed after review.")
    target = relative_file(root, move.target.relative_to(root).as_posix())
    check_move_target(root, target)
    created = []
    try:
        destination_folders(root, target, created=created)
        checked_path(root, target, new=True)
        if move_signature(move.source) != move.signature:
            raise ValueError("The source changed after review.")
        if os.name == "nt":
            # Windows rename is atomic and refuses an existing destination.
            move.source.rename(target)
        else:
            # POSIX rename can overwrite. Linking preserves the source if
            # destination creation fails.
            os.link(move.source, target, follow_symlinks=False)
            try:
                move.source.unlink()
            except OSError as error:
                raise OSError("The destination was created as a hard link and the source remains.") from error
    except (OSError, ValueError):
        remove_empty_folders(created)
        raise
    signature = move.signature
    try:
        moved = move_signature(target)
        if moved[:4] == signature[:4]:
            signature = moved
    except (OSError, ValueError):
        # Preserve the completed move even if an external change prevents undo.
        pass
    reverse = FileMove(target, move.source, signature)
    return MoveReceipt(reverse, tuple(created))


def undo_move(root, receipt):
    apply_move(root, receipt.reverse)
    remove_empty_folders(receipt.created_folders)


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


def parse_proposal(output, snapshots, root=None, index=(), *, local_plugins=None):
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
        plugin_id = result.get("plugin")
        if plugin_id is not None:
            if command is not None or not isinstance(plugin_id, str) or not local_plugins:
                raise ValueError()
            command = local_plugins[plugin_id]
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
