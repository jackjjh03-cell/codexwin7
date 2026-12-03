"""Local, account-scoped conversation history."""

import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from typing import Optional
from uuid import NAMESPACE_URL, uuid4, uuid5

CONTEXT_LIMIT = 24_000
GENERAL_CHAT = "@general-chat"


@dataclass(frozen=True)
class ChatMatch:
    thread: str
    folder: str
    title: str
    entry: Optional[int]
    role: str
    excerpt: str


class Conversations:
    def __init__(self, directory):
        self.database = str(directory / "conversations.sqlite3")
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS threads (
                    id TEXT PRIMARY KEY,
                    account TEXT NOT NULL,
                    folder TEXT NOT NULL,
                    title TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY,
                    thread TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS thread_location ON threads(account, folder);
                CREATE INDEX IF NOT EXISTS thread_entries ON entries(thread, id);
                CREATE TABLE IF NOT EXISTS imports (
                    thread TEXT PRIMARY KEY REFERENCES threads(id) ON DELETE CASCADE,
                    last_imported INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    account TEXT NOT NULL,
                    folder TEXT NOT NULL,
                    path TEXT NOT NULL,
                    accessed REAL NOT NULL,
                    PRIMARY KEY (account, folder)
                );
                CREATE TABLE IF NOT EXISTS project_checkpoints (
                    thread TEXT PRIMARY KEY REFERENCES threads(id) ON DELETE CASCADE,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS project_operations (
                    id INTEGER PRIMARY KEY,
                    thread TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
                    plan TEXT NOT NULL,
                    batch TEXT NOT NULL,
                    name TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    UNIQUE (thread, plan, name)
                );
                CREATE TABLE IF NOT EXISTS conversation_drafts (
                    account TEXT NOT NULL,
                    folder TEXT NOT NULL,
                    thread TEXT NOT NULL,
                    text TEXT NOT NULL,
                    PRIMARY KEY (account, folder, thread)
                );
                CREATE TABLE IF NOT EXISTS conversation_pins (
                    thread TEXT PRIMARY KEY REFERENCES threads(id) ON DELETE CASCADE
                );
            """)

    def connect(self):
        db = sqlite3.connect(self.database)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def list(self, account, folder):
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT id, title FROM threads WHERE account = ? AND folder = ? ORDER BY rowid DESC",
                (account, os.path.normcase(str(folder))),
            ).fetchall()

    def pins(self, account, folder):
        with closing(self.connect()) as db:
            return {row[0] for row in db.execute(
                "SELECT t.id FROM threads t JOIN conversation_pins p ON p.thread=t.id WHERE t.account=? AND t.folder=?",
                (account, os.path.normcase(str(folder))),
            )}

    def pin(self, thread, enabled):
        with closing(self.connect()) as db, db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO conversation_pins VALUES (?)", (thread,))
            else:
                db.execute("DELETE FROM conversation_pins WHERE thread=?", (thread,))

    def search(self, account, query, folder=None, limit=80):
        needle = query.strip().casefold()
        if not needle:
            raise ValueError("Enter a title or some message text to find.")
        scope = None if folder is None else os.path.normcase(str(folder))
        with closing(self.connect()) as db:
            db.create_function("fold", 1, str.casefold, deterministic=True)
            titles = db.execute(
                """SELECT id, folder, title FROM threads
                   WHERE account=? AND (? IS NULL OR folder=?) AND instr(fold(title), ?) > 0
                   ORDER BY rowid DESC LIMIT ?""",
                (account, scope, scope, needle, limit),
            ).fetchall()
            messages = db.execute(
                """SELECT t.id, t.folder, t.title, e.id, e.role, e.text
                   FROM threads t JOIN entries e ON e.thread=t.id
                   WHERE t.account=? AND (? IS NULL OR t.folder=?) AND instr(fold(e.text), ?) > 0
                   ORDER BY e.id DESC LIMIT ?""",
                (account, scope, scope, needle, max(0, limit - len(titles))),
            )
            results = [ChatMatch(thread, folder, title, None, "Title", title) for thread, folder, title in titles]
            results.extend(ChatMatch(thread, folder, title, entry, role, match_excerpt(text, needle))
                           for thread, folder, title, entry, role, text in messages)
        return results

    def create(self, account, folder, title, *, draft=None):
        thread = uuid4().hex
        scope = os.path.normcase(str(folder))
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO threads VALUES (?, ?, ?, ?)",
                (thread, account, scope, title),
            )
            if draft is not None:
                db.execute("DELETE FROM conversation_drafts WHERE account=? AND folder=? AND thread=''",
                           (account, scope))
                db.execute("INSERT INTO conversation_drafts VALUES (?, ?, ?, ?)", (account, scope, thread, draft))
        return thread

    def recent_projects(self, account):
        with closing(self.connect()) as db:
            projects = db.execute(
                "SELECT path FROM projects WHERE account = ? ORDER BY accessed DESC LIMIT 20",
                (account,),
            ).fetchall()
            older = db.execute(
                "SELECT folder FROM threads WHERE account = ? AND folder <> ? "
                "GROUP BY folder ORDER BY MAX(rowid) DESC LIMIT 20",
                (account, GENERAL_CHAT),
            ).fetchall()
        folders = {}
        for (path,) in projects + older:
            folders.setdefault(os.path.normcase(path), path)
        return list(folders.values())[:20]

    def remember_project(self, account, folder):
        path = str(folder)
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO projects VALUES (?, ?, ?, ?)",
                (account, os.path.normcase(path), path, time.time()),
            )

    def rename(self, thread, title):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE threads SET title = ? WHERE id = ?", (title, thread))

    def import_chats(self, account, folder, chats):
        folder = os.path.normcase(str(folder))
        added = []
        with closing(self.connect()) as db, db:
            for chat in chats:
                identity = json.dumps([account, folder, chat.source_id], ensure_ascii=True)
                thread = uuid5(NAMESPACE_URL, identity).hex
                inserted = db.execute(
                    "INSERT OR IGNORE INTO threads VALUES (?, ?, ?, ?)",
                    (thread, account, folder, chat.title),
                )
                if not inserted.rowcount:
                    continue
                db.executemany(
                    "INSERT INTO entries (thread, role, text) VALUES (?, ?, ?)",
                    ((thread, role, text) for role, text in chat.entries),
                )
                db.execute(
                    "INSERT INTO imports SELECT ?, MAX(id) FROM entries WHERE thread = ?", (thread, thread)
                )
                added.append(thread)
        return added

    def is_imported(self, thread):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM imports WHERE thread = ?", (thread,)).fetchone() is not None

    def delete(self, thread):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM conversation_drafts WHERE thread = ?", (thread,))
            db.execute("DELETE FROM threads WHERE id = ?", (thread,))

    def draft(self, account, folder, thread):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT text FROM conversation_drafts WHERE account=? AND folder=? AND thread=?",
                (account, os.path.normcase(str(folder)), thread or ""),
            ).fetchone()
        return row[0] if row else ""

    def save_draft(self, account, folder, thread, text):
        key = (account, os.path.normcase(str(folder)), thread or "")
        with closing(self.connect()) as db, db:
            if text and thread:
                db.execute(
                    """INSERT OR REPLACE INTO conversation_drafts
                       SELECT account, folder, id, ? FROM threads WHERE account=? AND folder=? AND id=?""",
                    (text, *key),
                )
            elif text:
                db.execute("INSERT OR REPLACE INTO conversation_drafts VALUES (?, ?, ?, ?)", (*key, text))
            else:
                db.execute("DELETE FROM conversation_drafts WHERE account=? AND folder=? AND thread=?", key)

    def append(self, thread, *entries, sent_draft=None):
        with closing(self.connect()) as db, db:
            db.executemany(
                "INSERT INTO entries (thread, role, text) VALUES (?, ?, ?)",
                ((thread, role, text) for role, text in entries),
            )
            if sent_draft is not None:
                db.execute("DELETE FROM conversation_drafts WHERE thread=? AND text=?", (thread, sent_draft))

    def checkpoint(self, thread):
        with closing(self.connect()) as db:
            row = db.execute("SELECT payload FROM project_checkpoints WHERE thread = ?", (thread,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_checkpoint(self, thread, payload, entries=(), sent_draft=None):
        with closing(self.connect()) as db, db:
            if payload is None:
                db.execute("DELETE FROM project_checkpoints WHERE thread = ?", (thread,))
            else:
                db.execute("INSERT OR REPLACE INTO project_checkpoints VALUES (?, ?)",
                           (thread, json.dumps(payload, ensure_ascii=True)))
            db.executemany(
                "INSERT INTO entries (thread, role, text) VALUES (?, ?, ?)",
                ((thread, role, text) for role, text in entries),
            )
            if sent_draft is not None:
                db.execute("DELETE FROM conversation_drafts WHERE thread=? AND text=?", (thread, sent_draft))

    def latest_reply(self, thread):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT text FROM entries WHERE thread=? AND role='Assistant' ORDER BY id DESC LIMIT 1", (thread,),
            ).fetchone()
        return row[0] if row else ""

    def transcript(self, thread, stream, *, markdown=False):
        with closing(self.connect()) as db:
            row = db.execute("SELECT title FROM threads WHERE id=?", (thread,)).fetchone()
            if row is None:
                raise ValueError("The conversation is unavailable.")
            stream.write(("# " if markdown else "") + row[0] + "\n\n")
            for role, text in db.execute(
                "SELECT role,text FROM entries WHERE thread=? ORDER BY id", (thread,),
            ):
                stream.write(("## " if markdown else "") + role + "\n\n" + text + "\n\n")

    def page(self, thread, before=None, limit=50, include_imported=True):
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT id, role, text FROM entries WHERE thread = ? AND id < ?
                   AND (? OR id > COALESCE((SELECT last_imported FROM imports WHERE thread = ?), 0))
                   ORDER BY id DESC LIMIT ?""",
                (thread, before if before is not None else 2 ** 63 - 1, include_imported, thread, limit),
            ).fetchall()
        return list(reversed(rows))

    def around(self, thread, entry):
        with closing(self.connect()) as db:
            older = db.execute(
                "SELECT id,role,text FROM entries WHERE thread=? AND id<=? ORDER BY id DESC LIMIT 27",
                (thread, entry),
            ).fetchall()
            if not older or older[0][0] != entry:
                return [], False, False
            newer = db.execute(
                "SELECT id,role,text FROM entries WHERE thread=? AND id>? ORDER BY id LIMIT 26",
                (thread, entry),
            ).fetchall()
        return list(reversed(older[:26])) + newer[:25], len(older) > 26, len(newer) > 25

    def read(self, thread, limit=50):
        return [(role, text) for _, role, text in self.page(thread, limit=limit)]

    def context(self, thread, include_imported=False):
        remaining = CONTEXT_LIMIT
        messages = []
        for _, role, text in reversed(self.page(thread, include_imported=include_imported)):
            if remaining == 0:
                break
            messages.append({"speaker": role, "text": text[-remaining:]})
            remaining -= len(messages[-1]["text"])
        return list(reversed(messages))


def match_excerpt(text, needle):
    folded = text.casefold()
    position = folded.find(needle)
    if len(folded) != len(text):
        length = 0
        for index, character in enumerate(text):
            length += len(character.casefold())
            if length > position:
                position = index
                break
    start, end = max(0, position - 28), min(len(text), position + len(needle) + 70)
    excerpt = " ".join(text[start:end].split())
    return ("…" if start else "") + excerpt + ("…" if end < len(text) else "")
