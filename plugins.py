"""Local plugins declare a fixed command for the app's Review workflow."""

import json
import re
from dataclasses import dataclass

import commands
from settings import write_json

MANIFEST_LIMIT = 64 * 1024
PLUGIN_LIMIT = 40


@dataclass(frozen=True)
class Plugin:
    id: str
    name: str
    description: str
    command: tuple

    def metadata(self):
        return {"id": self.id, "name": self.name, "description": self.description}


def parse_manifest(data):
    if not isinstance(data, dict) or set(data) != {"id", "name", "description", "command"}:
        raise ValueError("A plugin needs id, name, description, and command fields.")
    identifier, name, description = data["id"], data["name"], data["description"]
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", identifier):
        raise ValueError("Use up to 40 lowercase letters, numbers, or hyphens for the plugin ID.")
    if (not isinstance(name, str) or not 1 <= len(name) <= 60 or not name.strip() or not name.isprintable()
            or not isinstance(description, str) or not 1 <= len(description) <= 300
            or not description.strip() or not description.isprintable()):
        raise ValueError("Give the plugin a name and a one-line description.")
    return Plugin(identifier, name, description, tuple(commands.validate(data["command"])))


class Registry:
    def __init__(self, directory):
        self.path = directory / "plugins.json"

    def load(self):
        try:
            with self.path.open(encoding="utf-8") as source:
                rows = json.load(source)
        except FileNotFoundError:
            return {}
        if not isinstance(rows, list) or len(rows) > PLUGIN_LIMIT:
            raise ValueError("The installed plugins file is invalid.")
        return {plugin.id: plugin for plugin in map(parse_manifest, rows)}

    def install(self, path):
        with path.open("rb") as source:
            raw = source.read(MANIFEST_LIMIT + 1)
        if len(raw) > MANIFEST_LIMIT:
            raise ValueError("Plugin manifests can be up to 64 KB.")
        plugin = parse_manifest(json.loads(raw.decode("utf-8-sig")))
        installed = self.load()
        if plugin.id in installed:
            raise ValueError("That plugin ID is already installed. Remove it before installing a new version.")
        if len(installed) >= PLUGIN_LIMIT:
            raise ValueError("You can install up to {} plugins.".format(PLUGIN_LIMIT))
        installed[plugin.id] = plugin
        self.save(installed)
        return plugin

    def remove(self, identifier):
        installed = self.load()
        installed.pop(identifier, None)
        self.save(installed)

    def save(self, installed):
        write_json(self.path, [dict(plugin.metadata(), command=plugin.command) for plugin in installed.values()])
