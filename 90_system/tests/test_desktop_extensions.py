"""Desktop integration uses synthetic project files and never writes a real Zotero library."""
import json
import io
from http.client import HTTPMessage
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "90_system/scripts"))
from desktop import DesktopAPI
import test_desktop
from reader import ReaderHandler


class DesktopExtensionsTests(unittest.TestCase):
    def setUp(self):
        test_desktop.DesktopTests.setUp(self)
        path = self.root / "90_system/workspace.json"
        config = json.loads(path.read_text("utf-8"))
        config.setdefault("zotero", {}).setdefault("notes", {})["enabled"] = True
        path.write_text(json.dumps(config), "utf-8")
    tearDown = test_desktop.DesktopTests.tearDown

    def test_overview_combines_candidates_without_registering_them(self):
        candidates = {"schema_version": 1, "candidates": [{
            "candidate_id": "C123456789abc", "title": "Candidate", "authors": [],
            "year": 2026, "venue": "Test", "priority": "medium"}]}
        path = self.root / "00_project/candidates.json"
        path.write_text(json.dumps(candidates), "utf-8")
        api = DesktopAPI(self.state, self.root)
        overview = api.get_overview(str(self.root))
        self.assertTrue(overview["ok"])
        self.assertEqual(overview["counts"]["total"], 2)
        self.assertEqual(overview["counts"]["registered"], 1)
        updated = api.update_candidate(str(self.root), "C123456789abc", {"priority": "high"}, overview["candidate_hash"])
        self.assertTrue(updated["ok"])
        self.assertEqual(api._workspace.ids(), [self.pid])
        self.assertFalse(api.update_candidate(str(self.root), "C123456789abc", {"verification_status": "reviewed"})["ok"])

    def test_export_status_is_read_only_and_uses_current_project(self):
        api = DesktopAPI(self.state, self.root)
        original = self.path.with_name("paper.json").read_bytes()
        client = Mock()
        api._note_client = client
        result = api.get_note_export_status(str(self.root), self.pid)
        self.assertEqual(result["export"]["status"], "not_exported")
        self.assertEqual(original, self.path.with_name("paper.json").read_bytes())
        client.assert_not_called()
        self.assertFalse(api.get_note_export_status("another project", self.pid)["ok"])

    def test_explicit_authorization_and_probe_are_separate(self):
        api = DesktopAPI(self.state, self.root)
        client = Mock()
        client.probe.return_value = {"status": "bridge_required"}
        api._note_client = client
        self.assertEqual(api.probe_note_export(str(self.root))["status"], "bridge_required")
        client.authorize.assert_not_called()
        with patch.object(api._workspace, "export_notes", return_value={"ok": True, "status": "needs_authorization"}) as export:
            self.assertEqual(api.export_zotero_notes(str(self.root), self.pid, True)["status"], "needs_authorization")
            export.assert_called_once_with(self.pid, client=client, allow_authorize=True)
        self.assertFalse(api.export_zotero_notes(str(self.root), self.pid, "true")["ok"])

    def test_successful_local_save_keeps_zotero_failure_separate(self):
        meta = api_meta = self.notes.workspace.paper(self.pid)
        meta["reading_status"] = "deep_read"
        self.path.with_name("paper.json").write_text(json.dumps(meta), "utf-8")
        api = DesktopAPI(self.state, self.root)
        api._note_client = Mock()
        with patch.object(api._notes, "save", return_value={"ok": True, "hash": "new", "validation": {"ok": True}}), \
             patch.object(api._workspace, "auto_export_notes", return_value={"ok": True, "status": "unavailable"}) as export:
            result = api.save_note(str(self.root), self.pid, "saved", "old")
        self.assertTrue(result["ok"])
        self.assertEqual(result["note_export"]["status"], "unavailable")
        export.assert_called_once()

    def test_failed_validation_does_not_start_export(self):
        api = DesktopAPI(self.state, self.root)
        with patch.object(api._notes, "save", return_value={"ok": True, "validation": {"ok": False}}), \
             patch.object(api._workspace, "auto_export_notes") as export:
            self.assertTrue(api.save_note(str(self.root), self.pid, "text", "old")["ok"])
            export.assert_not_called()

    def test_batch_only_uses_completed_papers_and_never_authorizes(self):
        api = DesktopAPI(self.state, self.root)
        api._note_client = Mock()
        ws = api._workspace
        with patch.object(ws, "ids", return_value=["P0001", "P0002"]), \
             patch.object(ws, "paper", side_effect=lambda pid: {"reading_status": "deep_read" if pid == "P0001" else "queued"}), \
             patch.object(ws, "export_notes", return_value={"status": "unavailable"}) as export:
            result = api.export_completed_notes(str(self.root))
            self.assertEqual([row["paper_id"] for row in result["results"]], ["P0001"])
            export.assert_called_once_with("P0001", client=api._note_client)

    def test_pending_retries_stop_offline_and_do_not_touch_conflicts(self):
        api = DesktopAPI(self.state, self.root)
        api._note_client = Mock()
        ws = api._workspace
        with patch.object(ws, "ids", return_value=["P0001", "P0002", "P0003"]), \
             patch.object(ws, "paper", return_value={"reading_status": "deep_read"}), \
             patch.object(ws, "note_export_status", side_effect=lambda pid: {"status": "conflict" if pid == "P0001" else "pending"}), \
             patch.object(ws, "auto_export_notes", return_value={"status": "unavailable"}) as export:
            result = api.retry_pending_notes(str(self.root))
            self.assertEqual([row["paper_id"] for row in result["results"]], ["P0002"])
            export.assert_called_once_with("P0002", client=api._note_client)

    def test_pending_retry_respects_configuration_changed_after_open(self):
        api = DesktopAPI(self.state, self.root)
        path = self.root / "90_system/workspace.json"
        config = json.loads(path.read_text("utf-8"))
        config["zotero"]["notes"]["enabled"] = False
        path.write_text(json.dumps(config), "utf-8")
        with patch.object(api._workspace, "auto_export_notes") as export:
            self.assertEqual(api.retry_pending_notes(str(self.root))["status"], "disabled")
            export.assert_not_called()

    def test_read_status_does_not_hide_a_stale_note_behind_old_success(self):
        api = DesktopAPI(self.state, self.root)
        with patch.object(api._workspace, "note_export_status", return_value={
                "ok": True, "status": "stale", "stale": True, "state": {"status": "synced"}}):
            result = api.get_note_export_status(str(self.root), self.pid)
        self.assertEqual(result["export"]["status"], "stale")

    def memory_request(self, path, host="127.0.0.1:1234"):
        api = DesktopAPI(self.state, self.root)
        handler = ReaderHandler.__new__(ReaderHandler)
        handler.assets = ROOT / "90_system/reader"
        handler.server = SimpleNamespace(controller=api, server_port=1234)
        handler.headers = HTTPMessage()
        handler.headers["Host"] = host
        handler.command, handler.path, handler.request_version = "GET", path, "HTTP/1.1"
        handler.requestline = "GET " + path + " HTTP/1.1"
        handler.wfile = io.BytesIO()
        handler.do_GET()
        header, _, body = handler.wfile.getvalue().partition(b"\r\n\r\n")
        return int(header.split(b" ")[1]), body

    def test_static_handler_boundaries_without_a_network_socket(self):
        self.assertEqual(self.memory_request("/assets/overview.mjs")[0], 200)
        for path in ("/api/papers", "/paper/" + self.pid + "/source.pdf", "/assets/%2e%2e/scripts/literature.py"):
            self.assertEqual(self.memory_request(path)[0], 404)
        self.assertEqual(self.memory_request("/", host="untrusted.example")[0], 403)

    def test_local_image_handler_without_a_network_socket(self):
        image = self.path.parent / "images/test.png"
        image.parent.mkdir(exist_ok=True)
        image.write_bytes(b"synthetic image bytes")
        self.assertEqual(self.memory_request("/paper/" + self.pid + "/images/test.png"),
                         (200, b"synthetic image bytes"))


if __name__ == "__main__":
    unittest.main()
