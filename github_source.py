"""Read one user-selected GitHub repository through the REST API."""

import base64
import json
import re
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request

from service import OPENER

API = "https://api.github.com"
PAGE_SIZE = 12
FILE_LIMIT = 24_000
RESPONSE_LIMIT = 2 * 1024 * 1024


def repository_name(value):
    value = value.strip()
    if "://" in value:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.netloc.lower() != "github.com" or parsed.query or parsed.fragment:
            raise ValueError("Enter a github.com repository URL or owner/repository.")
        value = parsed.path.strip("/")
    owner, _, name = value.partition("/")
    if name.endswith(".git"):
        name = name[:-4]
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", owner)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name) or name in (".", "..")):
        raise ValueError("Enter a github.com repository URL or owner/repository.")
    return owner + "/" + name


def contents_path(value):
    if value == "":
        return "/contents"
    if (not isinstance(value, str) or len(value) > 1024 or "\\" in value
            or not value.isprintable() or any(part in ("", ".", "..") for part in value.split("/"))):
        raise ValueError("Use a path relative to the repository root.")
    return "/contents/" + quote(value, safe="/")


@dataclass(frozen=True)
class Repository:
    name: str
    token: str = field(default="", repr=False)

    def __post_init__(self):
        object.__setattr__(self, "name", repository_name(self.name))
        if self.token and not re.fullmatch(r"[A-Za-z0-9_]{1,512}", self.token):
            raise ValueError("Enter a valid GitHub personal access token.")

    def _get(self, path, params=None):
        endpoint = API + path
        if params:
            endpoint += "?" + urlencode(params)
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "codexwin7"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        try:
            with OPENER.open(Request(endpoint, headers=headers), timeout=20) as response:
                data = response.read(RESPONSE_LIMIT + 1)
            if len(data) > RESPONSE_LIMIT:
                raise ValueError("GitHub returned too much data. Choose a smaller file or folder.")
            return json.loads(data)
        except HTTPError as error:
            code = error.code
            limited = error.headers.get("X-RateLimit-Remaining") == "0"
            error.close()
            if code == 401:
                raise ValueError("GitHub rejected the access token.") from None
            if limited or code == 429:
                raise ValueError("GitHub's request limit was reached. Try again later.") from None
            if code in (403, 404):
                raise ValueError("GitHub could not find this item or allow access. Check the repository and read permissions.") from None
            raise ValueError("GitHub returned HTTP {}.".format(code)) from None
        except (URLError, OSError):
            raise ValueError("Could not reach GitHub over HTTPS.") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("GitHub returned an unreadable response.") from None

    def verify(self):
        metadata = self._repo_get()
        if not isinstance(metadata, dict) or metadata.get("full_name", "").casefold() != self.name.casefold():
            raise ValueError("GitHub could not verify this repository.")

    def _repo_get(self, suffix="", params=None):
        return self._get("/repos/" + self.name + suffix, params)

    def contents(self, path):
        data = self._repo_get(contents_path(path))
        if isinstance(data, list):
            return {"path": path, "entries": [{"path": item["path"], "type": item["type"]} for item in data[:160]],
                    "truncated": len(data) > 160}
        if not isinstance(data, dict) or data.get("type") != "file" or data.get("encoding") != "base64":
            raise ValueError("GitHub did not return a UTF-8 text file or directory.")
        raw = base64.b64decode(data.get("content", ""))
        try:
            data_text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("The requested GitHub file is not UTF-8 text.") from None
        if "\x00" in data_text:
            raise ValueError("The requested GitHub file contains binary data.")
        return {"path": path, "text": data_text[:FILE_LIMIT], "truncated": len(data_text) > FILE_LIMIT,
                "url": data.get("html_url", "")}

    def activity(self, kind, number):
        if kind not in ("issues", "pulls") or (number is not None and (type(number) is not int or number < 1)):
            raise ValueError("Choose issues or pulls and provide a positive number, or null for a list.")
        if number is not None:
            item = self._repo_get("/{}/{}".format(kind, number))
            return {**activity_item(item), "body": (item.get("body") or "")[:10_000]}
        items = self._repo_get("/" + kind, {"state": "all", "sort": "updated", "per_page": PAGE_SIZE})
        return [activity_item(item) for item in items if kind == "pulls" or "pull_request" not in item]

    def search(self, query):
        if not self.token:
            raise ValueError("GitHub code search requires a token. You can browse directories and open files without one.")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 128 or not query.isprintable() or any(
            character in query for character in ('"', "\\")
        ):
            raise ValueError("Use a short code search phrase without quotation marks or backslashes.")
        data = self._get("/search/code", {"q": '"{}" repo:{}'.format(query.strip(), self.name), "per_page": PAGE_SIZE})
        items = [
            {"path": item["path"], "url": item["html_url"]} for item in data["items"]
            if item.get("repository", {}).get("full_name", "").casefold() == self.name.casefold()
        ]
        return {"matches": items, "incomplete": data.get("incomplete_results", False)}

    def run(self, call):
        if call.get("namespace") not in (None, "github"):
            raise ValueError("Unknown connected app.")
        arguments = json.loads(call.get("arguments", ""))
        if isinstance(arguments, dict):
            if call.get("name") == "repository_contents" and set(arguments) == {"path"}:
                return self.contents(arguments["path"])
            if call.get("name") == "repository_activity" and set(arguments) == {"kind", "number"}:
                return self.activity(arguments["kind"], arguments["number"])
            if call.get("name") == "search_repository_code" and set(arguments) == {"query"}:
                return self.search(arguments["query"])
        raise ValueError("The GitHub tool request was invalid.")


def activity_item(item):
    return {key: item.get(key) for key in ("number", "title", "state", "updated_at", "html_url")}


def function_tool(name, description, properties):
    return {"type": "function", "name": name, "description": description, "strict": True,
            "parameters": {"type": "object", "properties": properties,
                           "required": list(properties), "additionalProperties": False}}


CONTENTS_TOOL = function_tool(
    "repository_contents", "List a directory or read a UTF-8 file on the default branch.",
    {"path": {"type": "string", "description": "Relative path. Use an empty string for the root."}},
)
ACTIVITY_TOOL = function_tool(
    "repository_activity", "List recently updated issues or pull requests, or read one by number.",
    {"kind": {"type": "string", "enum": ["issues", "pulls"]},
     "number": {"type": ["integer", "null"], "description": "Item number, or null to list."}},
)
SEARCH_TOOL = function_tool(
    "search_repository_code", "Find files containing a short search phrase on the default branch.",
    {"query": {"type": "string", "description": "Search phrase without qualifiers."}},
)


def tool(authenticated):
    tools = [CONTENTS_TOOL, ACTIVITY_TOOL]
    if authenticated:
        tools.append(SEARCH_TOOL)
    return {"type": "namespace", "name": "github", "description": "Read the repository selected by the user.",
            "tools": tools}
