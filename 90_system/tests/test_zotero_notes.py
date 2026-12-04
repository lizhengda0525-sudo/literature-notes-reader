"""Exercise local export state, rendering, authorization, and failure boundaries."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import builtins

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "90_system/scripts"))
from literature import dump
from zotero_notes import export_notes, render_note, fallback_markdown, LocalZoteroAPI, ExportError, NoRedirect


class FakeClient:
    def __init__(self):
        self.authorized = False
        self.calls = []
        self.children = {}
        self.fail = None

    def authorize(self, root):
        self.authorized = True

    def export(self, payload):
        if self.fail:
            raise ExportError(*self.fail)
        if not self.authorized:
            raise ExportError("needs_authorization", "请授权")
        self.calls.append(copy.deepcopy(payload))
        # Simulate stable identities, including retries after a dropped response.
        key = (payload["library_type"], payload["library_id"], payload["parent_key"])
        old = self.children.setdefault(key, {"md_key": "MDKEY001", "native_key": "NOTE0001"})
        return {**old, "status": "synced", "md": "linked", "native": "exported", "native_hash": "a" * 64, "server_id": "profile1"}


class NoteExportTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".tmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / ".tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        dump(self.root / "90_system/workspace.json", {})
        self.folder = self.root / "20_papers/P0001"
        self.folder.mkdir(parents=True)
        self.meta = {"paper_id": "P0001", "title": "Paper", "note_path": "close-reading.md",
                     "zotero_item_key": "PARENT01", "zotero_library_type": "user", "zotero_library_id": None}
        self.write_meta()
        (self.folder / "close-reading.md").write_text("# 正式笔记\n内容 $x_t$\n", encoding="utf-8")
        self.client = FakeClient()

    def write_meta(self):
        dump(self.folder / "paper.json", self.meta)

    def test_explicit_authorization_and_state_patch(self):
        result = export_notes(self.root, "P0001", self.client, allow_authorize=True)
        self.assertEqual(result["status"], "synced")
        self.assertEqual(result["state"]["parent_key"], "PARENT01")
        self.assertEqual(result["state"]["native_key"], "NOTE0001")
        self.assertIn("exported_at", result["state"])
        self.assertEqual(json.loads((self.folder / "paper.json").read_text("utf-8")), self.meta)

    def test_background_export_never_authorizes(self):
        result = export_notes(self.root, "P0001", self.client)
        self.assertEqual(result["status"], "needs_authorization")
        self.assertFalse(self.client.authorized)

    def test_retry_reuses_parent_and_never_adds_second_note(self):
        self.client.authorized = True
        first = export_notes(self.root, "P0001", self.client)
        second = export_notes(self.root, "P0001", self.client)
        self.assertEqual(first["native_key"], second["native_key"])
        self.assertEqual(len(self.client.children), 1)

    def test_previous_native_baseline_and_profile_passed(self):
        self.meta["zotero_note_export"] = {"native_hash": "old", "server_id": "profile1"}
        self.write_meta()
        export_notes(self.root, "P0001", self.client, allow_authorize=True)
        self.assertEqual(self.client.calls[0]["expected_native_hash"], "old")
        self.assertEqual(self.client.calls[0]["expected_server_id"], "profile1")

    def test_user_conflict_preserved(self):
        self.client.fail = ("conflict", "笔记已修改")
        result = export_notes(self.root, "P0001", self.client)
        self.assertEqual(result["status"], "conflict")
        self.assertNotIn("exported_at", result["state"])

    def test_missing_identity_never_calls_client(self):
        self.meta.pop("zotero_item_key")
        self.write_meta()
        self.assertEqual(export_notes(self.root, "P0001", self.client)["status"], "needs_link")
        self.assertEqual(self.client.calls, [])

    def test_network_failure_nonfatal(self):
        self.client.fail = ("unavailable", "离线")
        self.assertEqual(export_notes(self.root, "P0001", self.client)["status"], "unavailable")
        self.assertTrue((self.folder / "close-reading.md").is_file())

    def test_note_path_escape_refused(self):
        self.meta["note_path"] = "../paper.json"
        self.write_meta()
        self.assertEqual(export_notes(self.root, "P0001", self.client)["status"], "failed")

    def test_images_are_explicit_payload_not_external_fetch(self):
        (self.folder / "images").mkdir()
        (self.folder / "images/a.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        rendered = render_note("![图](images/a.png)", self.folder)
        self.assertIn('data-literature-image="LNIMAGE0"', rendered["html"])
        self.assertEqual(len(rendered["images"]), 1)
        self.assertEqual(len(rendered["images"][0]["sha256"]), 64)

    def test_missing_image_refused(self):
        (self.folder / "close-reading.md").write_text("![图](images/missing.png)", encoding="utf-8")
        self.assertEqual(export_notes(self.root, "P0001", self.client)["status"], "failed")
        self.assertEqual(self.client.calls, [])

    def test_dangerous_html_and_links_removed(self):
        rendered = render_note('<script>secret()</script><p onclick="a()">safe</p><a href="javascript:bad()">bad</a>', self.folder)
        self.assertNotIn("secret", rendered["html"])
        self.assertNotIn("onclick", rendered["html"])
        self.assertNotIn("javascript", rendered["html"])

    def test_external_image_warning(self):
        rendered = render_note("![remote](https://example.org/a.png)", self.folder)
        self.assertTrue(rendered["warnings"])
        self.assertEqual(rendered["images"], [])

    def test_without_optional_renderer_strips_active_html(self):
        original = builtins.__import__
        def no_markdown(name, *args, **kwargs):
            if name == "markdown_it":
                raise ImportError("renderer unavailable")
            return original(name, *args, **kwargs)
        with patch("builtins.__import__", side_effect=no_markdown):
            rendered = render_note('<script>secret()</script><p onclick="bad()">safe</p><a href="javascript:bad()">bad</a>', self.folder)
        self.assertNotIn("secret", rendered["html"])
        self.assertNotIn("onclick", rendered["html"])
        self.assertNotIn("javascript", rendered["html"])
        self.assertIn("safe", rendered["html"])

    def test_cross_paper_links_remain_local(self):
        rendered = render_note("[目录](../../00_project/catalog.md)", self.folder)
        self.assertIn("file:///", rendered["html"])

    def test_external_image_makes_sync_partial(self):
        (self.folder / "close-reading.md").write_text("![remote](https://example.org/a.png)", encoding="utf-8")
        result = export_notes(self.root, "P0001", self.client, allow_authorize=True)
        self.assertEqual(result["status"], "partial")

    def test_fallback_preserves_table_and_tex(self):
        result = fallback_markdown("# 标题\n| a | b |\n|---|---|\n| $x$ | 2 |\n````\n")
        self.assertIn("<table>", result)
        self.assertIn("$x$", result)

    def test_tex_is_not_changed_by_markdown_emphasis_or_escapes(self):
        expression = r"\[ x_t = a_1 * b_2 \]"
        rendered = render_note(expression, self.folder)
        self.assertIn(expression, rendered["html"])
        self.assertNotIn("<em>", rendered["html"])

    def test_probe_offline_and_missing_bridge(self):
        client = LocalZoteroAPI(credential_dir=self.root / "credentials")
        with patch.object(client.opener, "open", side_effect=urllib.error.URLError("offline")):
            self.assertEqual(client.probe()["status"], "unavailable")
        with patch.object(client.opener, "open", side_effect=urllib.error.HTTPError("local", 404, "missing", {}, None)):
            self.assertEqual(client.probe()["status"], "bridge_required")
        self.assertFalse(client.credential_dir.exists())

    def test_redirect_refused(self):
        with self.assertRaises(ExportError):
            NoRedirect().redirect_request(None, None, None, None, None, None)

    def test_credentials_encrypted_and_survive_process_restart(self):
        directory = self.root / "credentials"
        client = LocalZoteroAPI(credential_dir=directory)
        root = str(self.root.resolve())
        secret = "test-secret-token-012345678901234567890"
        with patch.object(client, "request", return_value={"token": secret}):
            client.authorize(root)
        stored = client.credential_path(root).read_bytes()
        self.assertNotIn(secret.encode(), stored)
        self.assertEqual(LocalZoteroAPI(credential_dir=directory).load_token(root), secret)


if __name__ == "__main__":
    unittest.main()
