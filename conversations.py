"""Local, account-scoped conversation history."""

import os
import sqlite3
from contextlib import closing
from uuid import uuid4

CONTEXT_LIMIT = 24_000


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

    def delete(self, thread):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM threads WHERE id = ?", (thread,))

    def append(self, thread, *entries):
        with closing(self.connect()) as db, db:
            db.executemany(
                "INSERT INTO entries (thread, role, text) VALUES (?, ?, ?)",
                ((thread, role, text) for role, text in entries),
            )

    def read(self, thread, limit=50):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT role, text FROM entries WHERE thread = ? ORDER BY id DESC LIMIT ?",
                (thread, limit),
            ).fetchall()
        return list(reversed(rows))

    def context(self, thread):
        remaining = CONTEXT_LIMIT
        messages = []
        for role, text in reversed(self.read(thread)):
            if remaining == 0:
                break
            messages.append({"speaker": role, "text": text[-remaining:]})
            remaining -= len(messages[-1]["text"])
        return list(reversed(messages))
