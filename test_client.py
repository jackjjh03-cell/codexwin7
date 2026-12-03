import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

import commands
import project
import service
from conversations import Conversations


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


class Workflows(unittest.TestCase):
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


class SignIn(unittest.TestCase):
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
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        identity = {"sub": "user", "iss": service.ISSUER, "aud": "app",
                    "exp": int(time.time()) + 300, "nonce": "nonce"}
        token = jwt.encode(identity, private, algorithm="RS256", headers={"kid": "fixture"})
        with patch.object(service.jwt, "PyJWKClient") as jwks:
            jwks.return_value.get_signing_key_from_jwt.return_value.key = private.public_key()
            self.assertEqual(service.verify_identity(token, "app", "nonce")["sub"], "user")
            for audience, nonce in [("app", "wrong"), ("wrong", "nonce")]:
                with self.subTest(audience=audience, nonce=nonce), self.assertRaises(service.ServiceError):
                    service.verify_identity(token, audience, nonce)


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


if __name__ == "__main__":
    unittest.main()
