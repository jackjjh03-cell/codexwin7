"""Recover project actions without replaying writes after a restart."""

import base64
import json
from contextlib import closing
from pathlib import PurePosixPath
from uuid import uuid4

import project
from bootstrap import setup_lock


def local_path(root, name):
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts or any(
        ":" in part or "\\" in part for part in relative.parts
    ):
        raise ValueError("Invalid saved project path.")
    return root.joinpath(*relative.parts)


def pack_snapshot(root, snapshot):
    raw = snapshot.raw
    return [snapshot.path.relative_to(root).as_posix(), None if raw is None else base64.b64encode(raw).decode("ascii")]


def unpack_snapshot(root, packed):
    path, encoded = packed
    raw = None if encoded is None else base64.b64decode(encoded, validate=True)
    return project.Snapshot(local_path(root, path), raw, raw.decode("utf-8-sig") if raw is not None else "")


def pack_move(root, move):
    return [move.source.relative_to(root).as_posix(), move.target.relative_to(root).as_posix(), list(move.signature)]


def unpack_move(root, packed):
    source, target, signature = packed
    return project.FileMove(project.relative_file(root, source), project.relative_file(root, target), tuple(signature))


def pack_receipt(root, receipt):
    return {
        "reverse": pack_move(root, receipt.reverse),
        "created": [[path.relative_to(root).as_posix(), device, inode]
                    for path, device, inode in receipt.created_folders],
    }


def unpack_receipt(root, packed):
    return project.MoveReceipt(
        unpack_move(root, packed["reverse"]),
        tuple((local_path(root, path), device, inode) for path, device, inode in packed["created"]),
    )


class Journal:
    def __init__(self, conversations, directory):
        self.connect = conversations.connect
        self.lock_path = directory / "project-actions.lock"

    def locked(self):
        return setup_lock(self.lock_path, "Another window is updating project files. Try again when it finishes.")

    def apply_edit(self, thread, plan, root, name, snapshot, text):
        record = {"edit": pack_snapshot(root, snapshot), "text": text}
        return self.apply(thread, plan, uuid4().hex, root, name, record, lambda: project.apply_edit(root, snapshot, text))

    def apply_move(self, thread, plan, batch, root, name, move):
        record = {"move": pack_move(root, move)}
        return self.apply(thread, plan, batch, root, name, record, lambda: project.apply_move(root, move))

    def apply(self, thread, plan, batch, root, name, record, mutate):
        with self.locked():
            with closing(self.connect()) as db, db:
                prior = db.execute(
                    "SELECT phase FROM project_operations WHERE thread=? AND plan=? AND name=?",
                    (thread, plan, name),
                ).fetchone()
                if prior:
                    raise ValueError("This action already exists in the project journal. Reopen the conversation.")
                cursor = db.execute(
                    """INSERT INTO project_operations (thread,plan,batch,name,phase,payload)
                       VALUES (?,?,?,?,'applying',?)""",
                    (thread, plan, batch, name, json.dumps(record, ensure_ascii=True)),
                )
                identifier = cursor.lastrowid
            try:
                receipt = mutate()
            except (OSError, ValueError):
                self.recover(thread, root, only=identifier)
                raise
            if receipt is not None:
                record["receipt"] = pack_receipt(root, receipt)
            self.set_phase(identifier, "applied", record)
            return receipt

    def set_phase(self, identifier, phase, record):
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE project_operations SET phase=?, payload=? WHERE id=?",
                (phase, json.dumps(record, ensure_ascii=True), identifier),
            )

    def recover(self, thread, root, only=None):
        """Classify interrupted operations from the disk without making writes to the project."""
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT id, phase, payload FROM project_operations
                   WHERE thread=? AND phase IN ('applying','undoing') AND (? IS NULL OR id=?)""",
                (thread, only, only),
            ).fetchall()
        for identifier, phase, packed in rows:
            record = json.loads(packed)
            try:
                before, after = self.on_disk(root, record)
            except (OSError, ValueError):
                before = after = False
            if before and phase == "applying":
                with closing(self.connect()) as db, db:
                    db.execute("DELETE FROM project_operations WHERE id=?", (identifier,))
            elif before:
                self.set_phase(identifier, "undone", record)
            elif after:
                self.set_phase(identifier, "applied", record)

    @staticmethod
    def on_disk(root, record):
        if "edit" in record:
            snapshot = unpack_snapshot(root, record["edit"])
            expected = project.encode_text(snapshot, record["text"])
            try:
                project.checked_path(root, snapshot.path)
                with snapshot.path.open("rb") as file:
                    current = file.read(max(len(snapshot.raw or b""), len(expected)) + 1)
            except FileNotFoundError:
                current = None
            return current == snapshot.raw, current == expected
        move = unpack_move(root, record["move"])
        signatures = []
        for path in (move.source, move.target):
            try:
                project.checked_path(root, path)
                signatures.append(project.move_signature(path))
            except FileNotFoundError:
                signatures.append(None)
        original, destination = signatures
        expected = move.signature[:4]
        before = original is not None and original[:4] == expected and destination is None
        after = destination is not None and destination[:4] == expected and original is None
        if after and "receipt" not in record:
            reverse = project.FileMove(move.target, move.source, destination)
            record["receipt"] = pack_receipt(root, project.MoveReceipt(reverse, ()))
        return before, after

    def restore(self, thread, root, plan):
        with self.locked():
            self.recover(thread, root)
            with closing(self.connect()) as db:
                resolved = db.execute(
                    "SELECT name, phase FROM project_operations WHERE thread=? AND plan=?",
                    (thread, plan),
                ).fetchall()
                uncertain = db.execute(
                    "SELECT COUNT(*) FROM project_operations WHERE thread=? AND phase IN ('applying','undoing')",
                    (thread,),
                ).fetchone()[0]
            return dict(resolved), uncertain, self.latest_undo(thread)

    def latest_undo(self, thread):
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT id,name,payload FROM project_operations WHERE thread=? AND phase='applied'
                   AND batch=(SELECT batch FROM project_operations WHERE thread=? AND phase='applied'
                              ORDER BY id DESC LIMIT 1) ORDER BY id DESC""",
                (thread, thread),
            ).fetchall()
        return [(identifier, name, json.loads(payload)) for identifier, name, payload in rows]

    def undo(self, thread, root, identifier, record):
        with self.locked():
            with closing(self.connect()) as db, db:
                result = db.execute(
                    "UPDATE project_operations SET phase='undoing' WHERE id=? AND thread=? AND phase='applied'",
                    (identifier, thread),
                )
                if not result.rowcount:
                    raise ValueError("This action is no longer available to undo.")
            try:
                if "edit" in record:
                    project.undo_edit(root, unpack_snapshot(root, record["edit"]), record["text"])
                else:
                    project.undo_move(root, unpack_receipt(root, record["receipt"]))
            except (OSError, ValueError):
                self.recover(thread, root, only=identifier)
                raise
            self.set_phase(identifier, "undone", record)
