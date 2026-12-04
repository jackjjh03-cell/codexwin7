import base64
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler
from zipfile import ZipFile

import rsa

import chat_files
import chat_import
import commands
import desktop
import github_source
import plugins
import project
import service
import workspace_state
from conversations import GENERAL_CHAT, Conversations
from settings import Settings


class LocalEdits(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = self.root / "draft.txt"
        self.file.write_bytes(b"\xef\xbb\xbfdraft\r\n")
        self.snapshot = project.read_project(self.root, [self.file])["draft.txt"]

    def test_review_and_save_preserves_bom(self):
        output = '{"summary":"Ready","edits":[{"path":"draft.txt","content":"ready\\r\\n"}]}'
        summary, edits = project.parse_proposal(output, {"draft.txt": self.snapshot})
        self.assertEqual(summary, "Ready")
        diff = project.diff_text("draft.txt", self.snapshot.text, edits["draft.txt"])
        self.assertIn("-'draft\\r\\n'", diff)
        self.assertIn("+'ready\\r\\n'", diff)
        project.apply_edit(self.root, self.snapshot, edits["draft.txt"])
        self.assertEqual(self.file.read_bytes(), b"\xef\xbb\xbfready\r\n")

    def test_declines_stale_snapshot(self):
        self.file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed since"):
            project.apply_edit(self.root, self.snapshot, "ready")
        self.assertEqual(self.file.read_bytes(), b"changed")
        self.assertEqual(list(self.root.iterdir()), [self.file])

    def test_rejects_unselected_and_duplicate_edits(self):
        for paths in (["other.txt"], ["draft.txt", "draft.txt"], ["../draft.txt"]):
            with self.subTest(paths=paths), self.assertRaisesRegex(ValueError, "invalid proposal"):
                payload = {"summary": "edit", "edits": [{"path": name, "content": ""} for name in paths]}
                project.parse_proposal(json.dumps(payload), {"draft.txt": self.snapshot})

    def test_rejects_symlinks(self):
        link = self.root / "link.txt"
        try:
            link.symlink_to(self.file)
        except OSError:
            self.skipTest("Symlinks are unavailable")
        with self.assertRaisesRegex(ValueError, "Links and junctions"):
            project.read_project(self.root, [link])

    def test_filename_only_discovery_and_reviewed_creation(self):
        (self.root / ".env").write_text("private")
        index = project.project_index(self.root)
        self.assertEqual(index, ["draft.txt"])
        payload = {"summary": "Need the draft", "edits": [], "read": ["draft.txt"]}
        _, edits, destinations, requested, _ = project.parse_proposal(
            json.dumps(payload), {}, root=self.root, index=index,
        )
        self.assertEqual((edits, destinations, requested), ({}, {}, ["draft.txt"]))
        payload = {"summary": "Add a note", "edits": [
            {"path": "new.txt", "content": "hello", "create": True},
        ]}
        _, edits, destinations, _, _ = project.parse_proposal(json.dumps(payload), {}, root=self.root)
        snapshot = destinations["new.txt"]
        self.assertFalse(snapshot.path.exists())
        project.apply_edit(self.root, snapshot, edits["new.txt"])
        self.assertEqual(snapshot.path.read_bytes(), b"hello")
        with self.assertRaisesRegex(ValueError, "already exists"):
            project.apply_edit(self.root, snapshot, "overwrite")
        project.undo_edit(self.root, snapshot, "hello")
        self.assertFalse(snapshot.path.exists())

    def test_rejects_unsafe_destinations(self):
        for name in ("../outside.txt", "x/../../outside", ".git/config", "C:/test.txt", "NUL.txt", "file.txt."):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "invalid proposal"):
                payload = {"summary": "Create", "edits": [{"path": name, "content": "", "create": True}]}
                project.parse_proposal(json.dumps(payload), {}, root=self.root)

    def test_undo_restores_bytes_and_refuses_external_changes(self):
        project.apply_edit(self.root, self.snapshot, "saved")
        project.undo_edit(self.root, self.snapshot, "saved")
        self.assertEqual(self.file.read_bytes(), self.snapshot.raw)
        project.apply_edit(self.root, self.snapshot, "saved")
        self.file.write_bytes(b"external edit")
        with self.assertRaisesRegex(ValueError, "changed since"):
            project.undo_edit(self.root, self.snapshot, "saved")
        self.assertEqual(self.file.read_bytes(), b"external edit")


class LocalPlugins(unittest.TestCase):
    def test_fixed_command_is_installed_and_uninstalled(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = Path(__file__).parent / "examples" / "python-tests.json"
            registry = plugins.Registry(folder)
            plugin = registry.install(source)
            self.assertEqual(plugins.Registry(folder).load(), {plugin.id: plugin})
            self.assertNotIn("command", plugin.metadata())
            with self.assertRaisesRegex(ValueError, "already installed"):
                registry.install(source)
            registry.remove(plugin.id)
            self.assertEqual(registry.load(), {})

    def test_proposal_resolves_only_the_installed_plugin(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            plugin = plugins.Plugin("tests", "Tests", "Run project tests", ("python", "-m", "unittest"))
            installed = {plugin.id: plugin}
            proposal = {"summary": "Run tests", "edits": [], "plugin": "tests"}
            result = project.parse_proposal(json.dumps(proposal), {}, folder, local_plugins=installed)
            self.assertEqual(result[-1].command, ("python", "-m", "unittest"))
            for fields in ({"plugin": "uninstalled"}, {"command": ["different-command"]}):
                with self.assertRaisesRegex(ValueError, "invalid proposal"):
                    project.parse_proposal(json.dumps(dict(proposal, **fields)), {}, folder, local_plugins=installed)

    def test_manifest_requires_fixed_arguments_and_an_executable_name(self):
        manifest = {"id": "tests", "name": "Test", "description": "Run tests", "command": ["python"]}
        for fields in ({"command": "python -m unittest"}, {"command": ["../python"]}, {"id": "../test"}):
            with self.assertRaises(ValueError):
                plugins.parse_manifest(dict(manifest, **fields))


class GitHubSource(unittest.TestCase):
    def test_connects_and_reads_a_selected_repository_with_github_only_credentials(self):
        repository = github_source.Repository("https://github.com/example/project.git", "fixture_token")
        contents = {"type": "file", "encoding": "base64", "content": "SGVsbG8=",
                    "html_url": "https://github.com/example/project/blob/main/docs/quick%20start.md"}
        response = io.BytesIO(json.dumps(contents).encode("utf-8"))
        with patch.object(github_source.OPENER, "open", return_value=response) as opened:
            file = repository.contents("docs/quick start.md")
        request = opened.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, "https://api.github.com/repos/example/project/contents/docs/quick%20start.md")
        self.assertEqual(request.get_header("Authorization"), "Bearer fixture_token")
        self.assertEqual(file["text"], "Hello")
        self.assertNotIn("fixture_token", repr(repository))
        with patch.object(github_source.OPENER, "open") as opened:
            for wrong in ("../secret", "//elsewhere", "a/../b", "docs\\other"):
                with self.assertRaises(ValueError):
                    repository.contents(wrong)
            opened.assert_not_called()
        with self.assertRaises(ValueError):
            github_source.Repository("https://github.com@elsewhere.test/example/project")

    def test_code_search_enforces_repo_scope_and_requires_authentication(self):
        repository = github_source.Repository("example/project", "fixture_token")
        response = io.BytesIO(json.dumps({"items": [
            {"repository": {"full_name": "example/project"}, "path": "app.py", "html_url": "https://github.com/1"},
            {"repository": {"full_name": "other/project"}, "path": "unsafe.py", "html_url": "https://github.com/2"},
        ]}).encode("utf-8"))
        with patch.object(github_source.OPENER, "open", return_value=response) as opened:
            result = repository.search("startup timeout")
        query = parse_qs(urlsplit(opened.call_args.args[0].full_url).query)
        self.assertEqual(query["q"], ['"startup timeout" repo:example/project'])
        self.assertEqual(result["matches"], [{"path": "app.py", "url": "https://github.com/1"}])
        with self.assertRaisesRegex(ValueError, "requires a token"):
            github_source.Repository("example/project").search("timeout")


class Workflows(unittest.TestCase):
    def test_theme_and_thinking_preferences_survive_restart(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"LOCALAPPDATA": temporary}):
            settings = Settings()
            self.assertEqual(settings.preferences(), {})
            settings.save_preferences({"dark_mode": True, "thinking": "xhigh"})
            self.assertEqual(Settings().preferences(), {"dark_mode": True, "thinking": "xhigh"})
    def test_conversations_persist_and_are_scoped_to_account_and_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            store = Conversations(folder)
            thread = store.create("a", folder, "First task")
            store.append(thread, ("You", "Draft it"), ("Assistant", "Prepared"))
            store = Conversations(folder)
            self.assertEqual(store.list("a", folder), [(thread, "First task")])
            self.assertEqual(store.list("b", folder), [])
            self.assertEqual(store.list("a", folder / "another"), [])
            self.assertEqual(store.context(thread)[-1], {"speaker": "Assistant", "text": "Prepared"})
            store.delete(thread)
            self.assertEqual(store.read(thread), [])

    def test_command_runs_in_project_directory_with_captured_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            path = folder / "check.txt"
            path.write_text("command ran in project")
            result = commands.run([sys.executable, "-c", "print(open('check.txt').read())"], folder)
            self.assertIn("Exit code 0", result)
            self.assertIn("command ran in project", result)

    def test_stop_keeps_output_received_before_termination(self):
        with tempfile.TemporaryDirectory() as temporary:
            stop, received = threading.Event(), threading.Event()
            chunks, results = [], []

            def output(part):
                chunks.append(part)
                received.set()

            def run():
                results.append(commands.run(
                    [sys.executable, "-u", "-c", "import time; print('started'); time.sleep(30)"],
                    Path(temporary), stop=stop, on_output=output,
                ))

            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            try:
                self.assertTrue(received.wait(5))
            finally:
                stop.set()
                worker.join(6)
            self.assertFalse(worker.is_alive())
            self.assertIn("started", "".join(chunks))
            self.assertTrue(results[0].startswith("Stopped by user"))

    def test_search_finds_names_and_lines_in_eligible_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "Needle.jpg").write_bytes(b"binary")
            (folder / "notes.txt").write_text("One\nNeedle below\n")
            (folder / ".env").write_text("hidden needle")
            (folder / "node_modules").mkdir()
            (folder / "node_modules" / "needle.js").write_text("dependency")
            self.assertEqual(project.search_project(folder, "needle"),
                             [("Needle.jpg", None, ""), ("notes.txt", 2, "Needle below")])
            self.assertEqual(project.search_project(folder, "needle", contents=False), [("Needle.jpg", None, "")])


class ProjectRecovery(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "local-state"
        self.data.mkdir()
        self.path = self.root / "draft.txt"
        self.path.write_text("before")
        self.db = Conversations(self.data)
        self.thread = self.db.create("account", self.root, "Project recovery")
        self.journal = workspace_state.Journal(self.db, self.data)

    def test_completed_edit_remains_undoable_when_completion_record_is_interrupted(self):
        snapshot = project.read_project(self.root, [self.path])["draft.txt"]
        with patch.object(self.journal, "set_phase", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.journal.apply_edit(self.thread, "plan", self.root, "draft.txt", snapshot, "after")
        self.assertEqual(self.path.read_text(), "after")
        reopened = workspace_state.Journal(Conversations(self.data), self.data)
        resolved, uncertain, undo = reopened.restore(self.thread, self.root, "plan")
        self.assertEqual(resolved, {"draft.txt": "applied"})
        self.assertEqual(uncertain, 0)
        identifier, _, record = undo[0]
        reopened.undo(self.thread, self.root, identifier, record)
        self.assertEqual(self.path.read_text(), "before")
        self.assertEqual(reopened.restore(self.thread, self.root, "plan"), ({"draft.txt": "undone"}, 0, []))

    def test_interrupted_batch_does_not_move_unapplied_files(self):
        other = self.root / "second.txt"
        other.write_text("second")
        output = json.dumps({"summary": "Batch", "moves": [
            {"from": "draft.txt", "to": "sorted/draft.txt"},
            {"from": "second.txt", "to": "sorted/second.txt"},
        ]})
        _, moves = project.parse_moves(output, self.root, [self.path.name, other.name])
        with patch.object(self.journal, "set_phase", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.journal.apply_move(self.thread, "plan", "batch", self.root, self.path.name, moves[self.path.name])
        self.assertTrue(other.exists())
        resolved, uncertain, undo = self.journal.restore(self.thread, self.root, "plan")
        self.assertEqual((resolved, uncertain), ({"draft.txt": "applied"}, 0))
        self.assertEqual(len(undo), 1)
        self.journal.undo(self.thread, self.root, undo[0][0], undo[0][2])
        self.assertTrue(self.path.exists())
        self.assertFalse((self.root / "sorted" / "second.txt").exists())


class FileOrganization(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.source = self.folder / "photo.jpg"
        self.contents = b"\xff\xd8photo"
        self.source.write_bytes(self.contents)

    def plan(self, target="Images/2026/photo.jpg", source="photo.jpg"):
        return project.parse_moves(json.dumps({
            "summary": "Group images", "moves": [{"from": source, "to": target}],
        }), self.folder, project.project_index(self.folder, organizing=True))[1]

    def test_binary_file_can_be_organized_and_restored(self):
        self.assertNotIn("photo.jpg", project.project_index(self.folder))
        (self.folder / "credential.pem").write_bytes(b"omitted")
        self.assertEqual(project.project_index(self.folder, organizing=True), ["photo.jpg"])
        move = self.plan()["photo.jpg"]
        self.assertFalse(move.target.parent.exists())
        receipt = project.apply_move(self.folder, move)
        self.assertEqual(move.target.read_bytes(), self.contents)
        self.assertFalse(self.source.exists())
        project.undo_move(self.folder, receipt)
        self.assertEqual(self.source.read_bytes(), self.contents)
        self.assertFalse((self.folder / "Images").exists())

    def test_invalid_paths_and_existing_destination_are_rejected(self):
        (self.folder / "existing.jpg").write_bytes(b"existing")
        for source, target in (("missing.jpg", "x.jpg"), ("photo.jpg", "../x.jpg"),
                               ("photo.jpg", ".git/x.jpg"), ("photo.jpg", "existing.jpg")):
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                self.plan(target, source)

    def test_move_preserves_both_files_when_destination_changes_after_preview(self):
        move = self.plan("other.jpg")["photo.jpg"]
        move.target.write_bytes(b"existing")
        with self.assertRaisesRegex(ValueError, "already exists"):
            project.apply_move(self.folder, move)
        self.assertEqual(self.source.read_bytes(), self.contents)
        self.assertEqual(move.target.read_bytes(), b"existing")
        move.target.unlink()
        self.source.write_bytes(b"updated")
        with self.assertRaisesRegex(ValueError, "changed after review"):
            project.apply_move(self.folder, move)


class GeneralChatTools(unittest.TestCase):
    def test_general_chat_is_not_a_recent_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            store = Conversations(folder)
            thread = store.create("account", GENERAL_CHAT, "A general chat")
            store.append(thread, ("You", "Hello"))
            self.assertEqual(store.list("account", GENERAL_CHAT), [(thread, "A general chat")])
            self.assertEqual(store.recent_projects("account"), [])

    def test_new_chat_draft_is_promoted_and_a_newer_draft_survives_a_reply(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Conversations(Path(temporary))
            store.save_draft("account", GENERAL_CHAT, None, "First draft")
            store.save_draft("another", GENERAL_CHAT, None, "Separate draft")
            thread = store.create("account", GENERAL_CHAT, "First chat", draft="First draft")
            self.assertEqual(store.draft("account", GENERAL_CHAT, None), "")
            self.assertEqual(store.draft("account", GENERAL_CHAT, thread), "First draft")
            self.assertEqual(store.draft("another", GENERAL_CHAT, None), "Separate draft")
            store.save_draft("account", GENERAL_CHAT, thread, "Newer draft")
            store.append(thread, ("You", "First draft"), ("Assistant", "First answer"), sent_draft="First draft")
            self.assertEqual(store.draft("account", GENERAL_CHAT, thread), "Newer draft")
            store.append(thread, ("You", "Newer draft"), ("Assistant", "Second answer"), sent_draft="Newer draft")
            self.assertEqual(store.draft("account", GENERAL_CHAT, thread), "")

    def test_transcript_exports_messages_beyond_the_visible_page(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Conversations(Path(temporary))
            thread = store.create("account", GENERAL_CHAT, "A long chat")
            store.append(thread, *(("You", "Message {}".format(index)) for index in range(60)),
                         ("Assistant", "Final answer"))
            document = io.StringIO()
            store.transcript(thread, document, markdown=True)
            result = document.getvalue()
            self.assertIn("# A long chat\n", result)
            self.assertIn("## You\n\nMessage 0\n", result)
            self.assertIn("## Assistant\n\nFinal answer\n", result)
            self.assertEqual(store.latest_reply(thread), "Final answer")

    def test_chat_search_keeps_accounts_separate_and_finds_unicode_message_text(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = Conversations(root)
            general = store.create("account", GENERAL_CHAT, "Straße overview")
            project_chat = store.create("account", root, "Project chat")
            other = store.create("another", root, "Straße private")
            store.append(project_chat, ("Assistant", "The example address is Straße 42."))
            store.append(other, ("Assistant", "Private Straße message"))
            results = store.search("account", "STRASSE")
            self.assertEqual([match.thread for match in results], [general, project_chat])
            self.assertIsNone(results[0].entry)
            self.assertEqual(results[1].role, "Assistant")
            self.assertIn("Straße 42", results[1].excerpt)
            self.assertEqual(store.search("account", "STRASSE", GENERAL_CHAT), results[:1])
            self.assertEqual(store.search("account", "%"), [])

    def test_old_search_match_opens_a_window_around_the_message(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Conversations(Path(temporary))
            thread = store.create("account", GENERAL_CHAT, "Long chat")
            store.append(thread, *(("You", "Item {}".format(i)) for i in range(120)))
            [match] = store.search("account", "Item 32")
            rows, earlier, later = store.around(thread, match.entry)
            self.assertTrue(earlier and later)
            self.assertEqual(rows[25][2], "Item 32")
            self.assertNotIn("Item 119", [row[2] for row in rows])
            separate = store.create("account", GENERAL_CHAT, "Separate chat")
            self.assertEqual(store.around(separate, match.entry), ([], False, False))

    def test_pins_persist_and_are_scoped_to_the_conversation(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            store = Conversations(folder)
            thread = store.create("account", folder, "Pinned project")
            store.pin(thread, True)
            reopened = Conversations(folder)
            self.assertEqual(reopened.pins("account", folder), {thread})
            self.assertEqual(reopened.pins("another", folder), set())
            self.assertEqual(reopened.pins("account", GENERAL_CHAT), set())
            reopened.pin(thread, False)
            self.assertEqual(reopened.pins("account", folder), set())

    def test_files_become_only_the_expected_message_parts(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            text, image, pdf = (folder / name for name in ("note.txt", "image.png", "report.pdf"))
            text.write_text("Reference", encoding="utf-8")
            image.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
            pdf.write_bytes(b"%PDF-fixture")
            parts = chat_files.attachment_parts([text, image, pdf])
        self.assertEqual(json.loads(parts[0]["text"]), {"filename": "note.txt", "text": "Reference"})
        self.assertTrue(parts[1]["image_url"].startswith("data:image/png;base64,"))
        self.assertTrue(parts[2]["file_data"].startswith("data:application/pdf;base64,"))

    def test_administrator_launch_defers_to_windows_and_handles_cancellation(self):
        with tempfile.TemporaryDirectory() as temporary:
            program = Path(temporary) / "fixture.exe"
            program.touch()
            cancelled = OSError("Cancelled")
            cancelled.winerror = 1223
            with patch.object(desktop, "available", return_value=True), \
                    patch.object(desktop.os, "startfile", create=True, side_effect=[None, cancelled]) as start:
                self.assertTrue(desktop.open_item(program))
                start.assert_called_once_with(str(program), "open")
                self.assertFalse(desktop.open_item(program, administrator=True))
                self.assertEqual(start.call_count, 2)
                start.assert_called_with(str(program), "runas")


class ChatHistoryImport(unittest.TestCase):
    @staticmethod
    def record():
        def node(role, text, parent=None, hidden=False):
            return {"parent": parent, "message": {"author": {"role": role},
                    "content": {"parts": [text, {"content_type": "image_asset_pointer"}]},
                    "metadata": {"is_visually_hidden_from_conversation": hidden}}}

        return {
            "id": "exported-1", "title": "Trip notes", "current_node": "answer",
            "mapping": {
                "prompt": node("user", "Plan a route"),
                "unused": node("assistant", "An unused branch", "prompt"),
                "hidden": node("assistant", "Hidden text", "prompt", hidden=True),
                "answer": node("assistant", "Take the train", "hidden"),
            },
        }

    def test_numbered_zip_preserves_only_visible_messages_in_active_branch(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            path = folder / "export.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("export/conversations-001.json", json.dumps([self.record()]))
                archive.writestr("chat.html", "<html/>")
            [chat] = chat_import.load_export(path)
        self.assertEqual(chat.title, "Trip notes")
        self.assertEqual(chat.entries, (("You", "Plan a route"), ("Assistant", "Take the train")))

    def test_import_is_idempotent_and_requires_opt_in_for_model_context(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            store = Conversations(folder)
            chat = chat_import.read_chat(self.record())
            [thread] = store.import_chats("account", folder, [chat])
            self.assertTrue(store.is_imported(thread))
            self.assertEqual(store.import_chats("account", folder, [chat]), [])
            self.assertEqual(store.list("different account", folder), [])
            store.append(thread, ("You", "A new local message"))
            self.assertEqual(store.context(thread), [{"speaker": "You", "text": "A new local message"}])
            self.assertEqual(store.context(thread, include_imported=True)[0]["text"], "Plan a route")
            newest = store.page(thread, limit=1)[0]
            self.assertEqual(store.page(thread, before=newest[0], limit=1)[0][2], "Take the train")
            store.delete(thread)
            self.assertFalse(store.is_imported(thread))


class SignIn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.public, cls.private = rsa.newkeys(2048)

    @staticmethod
    def encode(raw):
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    def token(self, audience, nonce):
        header = {"alg": "RS256", "kid": "fixture"}
        claims = {"sub": "user", "iss": service.ISSUER, "aud": audience,
                  "exp": int(time.time()) + 300, "nonce": nonce}
        data = ".".join(self.encode(json.dumps(part).encode("ascii")) for part in (header, claims))
        signature = rsa.sign(data.encode("ascii"), self.private, "SHA-256")
        return data + "." + self.encode(signature)

    def jwks(self):
        def encode_number(number):
            return self.encode(number.to_bytes((number.bit_length() + 7) // 8, "big"))

        return {"keys": [{"kty": "RSA", "kid": "fixture", "use": "sig",
                          "n": encode_number(self.public.n), "e": encode_number(self.public.e)}]}

    def test_dynamic_registration_uses_issued_id_and_exact_callback(self):
        class BrowserCallback:
            def __init__(self, address, handler):
                self.server_port = 31234

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def handle_request(self):
                self.result = {"state": [self.state], "code": ["example-code"], "client_id": ["oaiapp_new"]}

        tokens = {"id_token": "signed", "access_token": "access", "refresh_token": "refresh",
                  "scope": service.PLAN_SCOPE, "expires_in": 3600}
        with patch.object(service, "HTTPServer", BrowserCallback), \
                patch.object(service.webbrowser, "open", return_value=True) as browser, \
                patch.object(service, "get_json", return_value=tokens) as exchange, \
                patch.object(service, "verify_identity", return_value={"sub": "user"}) as verify:
            result = service.sign_in("urn:uuid:test")

        params = parse_qs(urlsplit(browser.call_args.args[0]).query)
        form = exchange.call_args.kwargs["form"]
        self.assertEqual(params["client_id"], ["dynamic_agent_client"])
        self.assertEqual(params["redirect_uri"], [form["redirect_uri"]])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(form["client_id"], "oaiapp_new")
        self.assertEqual(result.account.client_id, "oaiapp_new")
        verify.assert_called_once_with("signed", "oaiapp_new", params["nonce"][0])

    def test_rejects_bad_nonce_and_audience(self):
        token = self.token("app", "nonce")
        with patch.object(service, "get_json", return_value=self.jwks()):
            self.assertEqual(service.verify_identity(token, "app", "nonce")["sub"], "user")
            for audience, nonce in [("app", "wrong"), ("wrong", "nonce")]:
                with self.subTest(audience=audience, nonce=nonce), self.assertRaises(service.ServiceError):
                    service.verify_identity(token, audience, nonce)
            header, payload, signature = token.split(".")
            wrong_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
            with self.assertRaises(service.ServiceError):
                service.verify_identity(".".join((header, payload, wrong_signature)), "app", "nonce")

    def test_browser_loopback_and_plan_catalog(self):
        opened = {}
        statuses = []
        browser_worker = []
        session_id = "oaiapp_integration_fixture"

        def browser(url):
            opened.update({key: values[0] for key, values in parse_qs(urlsplit(url).query).items()})

            def callback():
                client = build_opener(ProxyHandler({}))
                for state in ("incorrect-state", opened["state"]):
                    query = urlencode({"state": state, "code": "fixture-code", "client_id": session_id})
                    try:
                        with client.open(opened["redirect_uri"] + "?" + query, timeout=2) as response:
                            statuses.append(response.status)
                    except HTTPError as error:
                        statuses.append(error.code)
                        error.close()

            worker = threading.Thread(target=callback, daemon=True)
            browser_worker.append(worker)
            worker.start()
            return True

        def json_fixture(url, **kwargs):
            if url == service.TOKEN:
                form = kwargs["form"]
                self.assertEqual(form["client_id"], session_id)
                self.assertEqual(form["redirect_uri"], opened["redirect_uri"])
                challenge = self.encode(hashlib.sha256(form["code_verifier"].encode("ascii")).digest())
                self.assertEqual(challenge, opened["code_challenge"])
                return {"id_token": self.token(session_id, opened["nonce"]), "access_token": "fixture",
                        "scope": service.PLAN_SCOPE, "expires_in": 3600}
            if url.endswith("/jwks.json"):
                return self.jwks()
            self.assertEqual(url, service.RESOURCE + "/models")
            self.assertEqual(kwargs["bearer"], "fixture")
            return {"models": [{"slug": "fixture", "visibility": "list"}]}

        # Skip when a test sandbox does not permit binding a loopback socket.
        try:
            with service.HTTPServer(("127.0.0.1", 0), service.CallbackHandler):
                pass
        except PermissionError:
            self.skipTest("Loopback sockets are unavailable")
        with patch.object(service.webbrowser, "open", side_effect=browser), \
                patch.object(service, "get_json", side_effect=json_fixture):
            session = service.sign_in("urn:uuid:fixture")
            self.assertEqual(session.account.client_id, session_id)
            self.assertEqual(service.models(session), {"fixture": "fixture"})
        browser_worker[0].join(timeout=3)
        self.assertEqual(statuses, [400, 200])


class ModelRequest(unittest.TestCase):
    def setUp(self):
        account = service.Account("fixture", "id", "Test")
        self.session = service.Session(account, "test", "", time.monotonic() + 3600)

    def test_completes_stream(self):
        response = io.BytesIO(
            b'data: {"type":"response.output_text.delta","delta":"first"}\r\n\r\n'
            b'data: {"type":"response.output_text.delta","delta":" second"}\n\n'
            b'data: {"type":"response.completed"}\n\n'
        )
        with patch.object(service, "request", return_value=response) as request:
            self.assertEqual(service.propose(self.session, "test-model", "edit", {},
                                             index=["a", "b"]), "first second")
        args = request.call_args.kwargs
        self.assertEqual(args["bearer"], "test")
        self.assertTrue(args["body"]["stream"])
        self.assertFalse(args["body"]["store"])
        payload = json.loads(args["body"]["input"][0]["content"])
        self.assertEqual(payload["files"], {})
        self.assertEqual(payload["project_index"], ["a", "b"])
        self.assertEqual(payload["command_output"], "")

    def test_rejects_interrupted_response(self):
        with patch.object(service, "request", return_value=io.BytesIO(b"")):
            with self.assertRaisesRegex(service.ServiceError, "before completion"):
                service.propose(self.session, "test-model", "edit", {"a": "text"})

    def test_thinking_effort_is_used_for_chat_and_project_requests(self):
        with patch.object(service, "stream_response", return_value="Answer") as stream:
            service.chat(self.session, "gpt-6.2-sol", "Question", effort="xhigh")
            self.assertEqual(stream.call_args.args[1]["reasoning"], {"effort": "xhigh"})
            plugin = {"id": "tests", "name": "Tests", "description": "Run project tests"}
            service.propose(self.session, "gpt-6.1-sol", "Edit", {}, effort="high", local_plugins=[plugin])
            body = stream.call_args.args[1]
            self.assertEqual(body["reasoning"], {"effort": "high"})
            self.assertEqual(json.loads(body["input"][0]["content"])["local_plugins"], [plugin])
            service.chat(self.session, "test-model", "Question", effort="auto")
            self.assertNotIn("reasoning", stream.call_args.args[1])
            with self.assertRaisesRegex(service.ServiceError, "unavailable"):
                service.chat(self.session, "gpt-6.2-sol", "Question", effort="none")
        self.assertEqual(service.thinking_levels("test-model"), ("auto",))
        self.assertIn("none", service.thinking_levels("gpt-6.1-terra"))

    def test_research_requires_web_search_and_keeps_progress_and_citations(self):
        events = [
            {"type": "response.web_search_call.searching"},
            {"type": "response.output_text.delta", "delta": "Research report"},
            {"type": "response.completed", "response": {"output": [
                {"type": "message", "content": [{"annotations": [
                    {"type": "url_citation", "title": "Primary source", "url": "https://example.com/reference"},
                ]}]},
            ]}},
        ]
        progress = []
        stream = io.BytesIO("".join("data: " + json.dumps(event) + "\n\n" for event in events).encode("utf-8"))
        with patch.object(service, "request", return_value=stream) as request:
            reply = service.chat(self.session, "gpt-6.2-sol", "Research this", research=True,
                                 on_progress=progress.append)
        body = request.call_args.kwargs["body"]
        self.assertEqual(body["tool_choice"], "required")
        self.assertEqual(body["tools"], [{"type": "web_search"}])
        self.assertEqual(body["reasoning"], {"effort": "xhigh"})
        self.assertTrue(progress)
        self.assertIn("Primary source  https://example.com/reference", reply)

    def test_github_tool_result_is_replayed_without_sending_github_credentials(self):
        github = github_source.Repository("example/project", "github_pat_fixture")
        call = {"type": "function_call", "namespace": "github", "name": "repository_contents", "call_id": "c1",
                "arguments": '{"path":"README.md"}'}
        reasoning = {"type": "reasoning", "id": "r1", "summary": [], "encrypted_content": "fixture"}
        payloads = []

        def response(session, body, **options):
            payloads.append(json.loads(json.dumps(body)))
            if len(payloads) == 1:
                return "", {"output": [reasoning, call]}
            return "The README describes the project.", {"output": []}

        with patch.object(service, "read_response", side_effect=response), patch.object(
            github_source.Repository, "contents", return_value={"text": "A project"}
        ) as contents:
            reply = service.chat(self.session, "gpt-6.2-sol", "Read the README", github=github)
        contents.assert_called_once_with("README.md")
        self.assertIn("README", reply)
        self.assertEqual(payloads[0]["tools"][0]["name"], "github")
        self.assertFalse(payloads[0]["store"])
        self.assertNotIn(github.token, json.dumps(payloads))
        self.assertEqual(payloads[1]["input"][-3:], [reasoning, call, {
            "type": "function_call_output", "call_id": "c1", "output": '{"text": "A project"}',
        }])
        with self.assertRaisesRegex(service.ServiceError, "GitHub or web search"):
            service.chat(self.session, "gpt-6.2-sol", "Search", research=True, github=github)

    def test_task_followup_sends_local_results_without_command_output_by_default(self):
        response = io.BytesIO(b'data: {"type":"response.completed"}\n\n')
        actions = ["Saved draft.txt", "Ran python. Exit code 0."]
        with patch.object(service, "request", return_value=response) as request:
            service.propose(self.session, "test-model", "Edit and verify", {"draft.txt": "Ready"},
                            task_progress=actions)
        body = request.call_args.kwargs["body"]
        payload = json.loads(body["input"][0]["content"])
        self.assertEqual(payload["task"], "Edit and verify")
        self.assertEqual(payload["completed_actions"], actions)
        self.assertEqual(payload["command_output"], "")

    def test_organization_request_sends_names_and_omits_file_and_command_contents(self):
        response = io.BytesIO(b'data: {"type":"response.completed"}\n\n')
        with patch.object(service, "request", return_value=response) as request:
            service.propose(self.session, "test-model", "Group documents", {"a.txt": "private"},
                            command_output="private", move_index=["a.txt", "photo.jpg"], task_progress=[])
        body = request.call_args.kwargs["body"]
        payload = json.loads(body["input"][0]["content"])
        self.assertEqual(payload, {"task": "Group documents", "filenames": ["a.txt", "photo.jpg"],
                                   "completed_actions": []})

    def test_general_chat_uses_typed_attachments_and_returns_web_sources(self):
        annotation = {"type": "url_citation", "title": "Example source", "url": "https://example.com/"}
        answer = {"type": "response.completed", "response": {"output": [
            {"type": "message", "content": [{"annotations": [annotation]}]},
        ]}}
        response = io.BytesIO(
            b'data: {"type":"response.output_text.delta","delta":"Answer"}\n\n'
            + ("data: " + json.dumps(answer) + "\n\n").encode("utf-8")
        )
        image = {"type": "input_image", "image_url": "data:image/png;base64,AA=="}
        history = [{"speaker": "You", "text": "Earlier message"}, {"speaker": "Local action", "text": "Private"}]
        with patch.object(service, "request", return_value=response) as request:
            text = service.chat(self.session, "test-model", "What is this?", history=history,
                                attachments=[image], search=True)
        body = request.call_args.kwargs["body"]
        self.assertEqual(body["tools"], [{"type": "web_search"}])
        self.assertEqual(body["input"][0], {"role": "user", "content": "Earlier message"})
        self.assertEqual(body["input"][1]["content"][-1], image)
        self.assertIn("Answer\n\nSources", text)
        self.assertIn("https://example.com/", text)

    def test_chat_stream_stops_between_events(self):
        cancelled = threading.Event()
        response = io.BytesIO(
            b'data: {"type":"response.output_text.delta","delta":"First"}\n\n'
            b'data: {"type":"response.output_text.delta","delta":"Second"}\n\n'
            b'data: {"type":"response.completed"}\n\n'
        )
        received = []

        def on_delta(delta):
            received.append(delta)
            cancelled.set()

        with patch.object(service, "request", return_value=response):
            with self.assertRaises(service.ReplyStopped):
                service.chat(self.session, "test-model", "Answer in sections", on_delta=on_delta,
                             cancelled=cancelled)
        self.assertEqual(received, ["First"])
        self.assertTrue(response.closed)


if __name__ == "__main__":
    unittest.main()
