"""Read text conversations from a ChatGPT export without extracting the archive."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

FILE_LIMIT = 64 * 1024 * 1024
ARCHIVE_LIMIT = 256 * 1024 * 1024
CONVERSATION_FILE = re.compile(r"conversations(?:[-_]?\d+)?\.json\Z", re.IGNORECASE)


@dataclass(frozen=True)
class ExportedChat:
    source_id: str
    title: str
    entries: tuple


def clean_text(value):
    # Preserve text and Windows line breaks, with no embedded NUL or lone surrogate.
    return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")


def message_entry(node):
    message = node.get("message")
    if not isinstance(message, Mapping):
        return None
    author = message.get("author")
    author_role = author.get("role") if isinstance(author, Mapping) else None
    role = {"user": "You", "assistant": "Assistant"}.get(author_role) if isinstance(author_role, str) else None
    metadata = message.get("metadata")
    if not role or (isinstance(metadata, Mapping) and metadata.get("is_visually_hidden_from_conversation")):
        return None
    content = message.get("content")
    if not isinstance(content, Mapping):
        return None
    parts = content.get("parts")
    if isinstance(parts, list):
        text = "\n".join(part for part in parts if isinstance(part, str))
    else:
        text = content.get("text")
    return (role, clean_text(text)) if isinstance(text, str) and text.strip() else None


def read_chat(record):
    if not isinstance(record, Mapping):
        return None
    nodes = record.get("mapping")
    if not isinstance(nodes, Mapping):
        return None
    current = record.get("current_node")
    if not isinstance(current, str) or current not in nodes:
        # Some exports have no current_node. Start from the last dated message.
        def time_of(item):
            _, node = item
            message = node.get("message") if isinstance(node, Mapping) else None
            timestamp = message.get("create_time") if isinstance(message, Mapping) else None
            return timestamp if isinstance(timestamp, (int, float)) else float("-inf")

        candidates = [item for item in nodes.items() if isinstance(item[1], Mapping) and message_entry(item[1])]
        if not candidates:
            return None
        current = max(reversed(candidates), key=time_of)[0]
    seen = set()
    entries = []
    while isinstance(current, str) and current not in seen:
        seen.add(current)
        node = nodes.get(current)
        if not isinstance(node, Mapping):
            break
        entry = message_entry(node)
        if entry:
            entries.append(entry)
        current = node.get("parent")
    if not entries:
        return None
    entries.reverse()
    title = record.get("title")
    title = " ".join(clean_text(title).split())[:120] if isinstance(title, str) else ""
    identifier = record.get("id") or record.get("conversation_id")
    if not isinstance(identifier, str):
        identity_text = json.dumps([title, entries], ensure_ascii=True)
        identifier = hashlib.sha256(identity_text.encode("ascii")).hexdigest()
    return ExportedChat(clean_text(identifier), title or "Imported conversation", tuple(entries))


def read_records(stream):
    data = stream.read(FILE_LIMIT + 1)
    if len(data) > FILE_LIMIT:
        raise ValueError("This conversation JSON exceeds 64 MiB. Select a smaller numbered export file.")
    records = json.loads(data.decode("utf-8-sig"))
    if isinstance(records, Mapping):
        records = records.get("conversations")
    if not isinstance(records, list):
        raise ValueError("Choose a ChatGPT conversation export ZIP or JSON file.")
    return [chat for record in records if (chat := read_chat(record)) is not None]


def load_export(path):
    chats = {}
    try:
        if path.suffix.lower() == ".zip":
            with ZipFile(path) as archive:
                files = [entry for entry in archive.infolist()
                         if not entry.is_dir() and CONVERSATION_FILE.fullmatch(PurePosixPath(entry.filename).name)]
                if not files:
                    raise ValueError("This ZIP has no ChatGPT conversation JSON files.")
                if sum(entry.file_size for entry in files) > ARCHIVE_LIMIT:
                    raise ValueError("This export is too large for one import. Select the extracted JSON files separately.")
                for file in files:
                    with archive.open(file) as stream:
                        chats.update((chat.source_id, chat) for chat in read_records(stream))
        else:
            with path.open("rb") as stream:
                chats.update((chat.source_id, chat) for chat in read_records(stream))
    except (BadZipFile, UnicodeError, json.JSONDecodeError, RuntimeError, NotImplementedError, RecursionError):
        raise ValueError("The archive could not be read as a ChatGPT conversation export.") from None
    if not chats:
        raise ValueError("The export has no readable text conversations.")
    return sorted(chats.values(), key=lambda chat: chat.title.casefold())
