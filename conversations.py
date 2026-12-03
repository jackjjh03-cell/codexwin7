"""Local, account-scoped conversation history."""

import json
import os
import sqlite3
import time
from contextlib import closing
from uuid import NAMESPACE_URL, uuid4, uuid5

CONTEXT_LIMIT = 24_000
GENERAL_CHAT = "@general-chat"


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

    def create(self, account, folder, title):
        thread = uuid4().hex
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO threads VALUES (?, ?, ?, ?)",
                (thread, account, os.path.normcase(str(folder)), title),
            )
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
            db.execute("DELETE FROM threads WHERE id = ?", (thread,))

    def append(self, thread, *entries):
        with closing(self.connect()) as db, db:
            db.executemany(
                "INSERT INTO entries (thread, role, text) VALUES (?, ?, ?)",
                ((thread, role, text) for role, text in entries),
            )

    def checkpoint(self, thread):
        with closing(self.connect()) as db:
            row = db.execute("SELECT payload FROM project_checkpoints WHERE thread = ?", (thread,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_checkpoint(self, thread, payload, entries=()):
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

    def page(self, thread, before=None, limit=50, include_imported=True):
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT id, role, text FROM entries WHERE thread = ? AND id < ?
                   AND (? OR id > COALESCE((SELECT last_imported FROM imports WHERE thread = ?), 0))
                   ORDER BY id DESC LIMIT ?""",
                (thread, before if before is not None else 2 ** 63 - 1, include_imported, thread, limit),
            ).fetchall()
        return list(reversed(rows))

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
