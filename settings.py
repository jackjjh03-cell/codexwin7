"""Persist the app registration and account labels, with tokens kept in memory."""

import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from service import Account


class Settings:
    def __init__(self):
        self.directory = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".config") / "ProjectFileAssistant"
        self.directory.mkdir(parents=True, exist_ok=True)
        host_file = self.directory / "host-id"
        try:
            with host_file.open("x", encoding="ascii") as target:
                target.write("urn:uuid:" + str(uuid4()))
        except FileExistsError:
            pass
        self.host_id = host_file.read_text(encoding="ascii").strip()
        self.accounts_file = self.directory / "accounts.json"

    def accounts(self):
        try:
            with self.accounts_file.open(encoding="utf-8") as source:
                return [Account(**row) for row in json.load(source)]
        except FileNotFoundError:
            return []

    def save_account(self, account):
        accounts = [item for item in self.accounts() if item.client_id != account.client_id]
        accounts.append(account)
        fd, temporary = tempfile.mkstemp(dir=str(self.directory), prefix="accounts-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump([asdict(item) for item in accounts], target, indent=2)
            os.replace(temporary, self.accounts_file)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
