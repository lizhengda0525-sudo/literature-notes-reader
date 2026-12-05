"""Desktop saves, conflicts, recovery and lifecycle use disposable synthetic papers."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "90_system/scripts"))
from desktop_store import NoteStore, StateStore, fingerprint
from desktop import DesktopAPI
from literature import Workspace, WorkspaceError
from test_workflow import make_pdf


class DesktopTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".tmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="desktop-tests-", dir=ROOT / ".tmp")
        self.root = Path(self.temp.name) / "中文 项目"
        for folder in ("00_project", "10_inbox", "20_papers", "30_reviews", "40_ideas", "90_system/templates"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "90_system/workspace.json", self.root / "90_system/workspace.json")
        shutil.copy(ROOT / "90_system/templates/paper_note.md", self.root / "90_system/templates/paper_note.md")
        (self.root / "00_project/questions.md").write_text("## RQ01 Test\n", encoding="utf-8")
        (self.root / "00_project/sources.md").write_text("# Test sources\n", encoding="utf-8")
        self.pid = Workspace(self.root).register(make_pdf(self.root / "10_inbox/test.pdf", "desktop"))["paper_id"]
        self.state = StateStore(Path(self.temp.name) / "state")
        self.notes = NoteStore(self.root, self.state)
        self.path = self.notes.path(self.pid)

    def tearDown(self):
        self.temp.cleanup()

    def test_save_preserves_metadata_original_pdf_and_line_endings(self):
        meta = self.path.with_name("paper.json").read_bytes()
        pdf = self.path.with_name("source.pdf").read_bytes()
        self.path.write_bytes(b"# TEST\r\nPersonal fixture words\r\n")
        old = self.notes.read(self.pid)
        result = self.notes.save(self.pid, "# TEST\nPersonal fixture words\nNew paragraph\n", old["hash"])
        self.assertTrue(result["ok"])
        self.assertEqual(self.path.read_bytes(), b"# TEST\r\nPersonal fixture words\r\nNew paragraph\r\n")
        self.assertEqual(meta, self.path.with_name("paper.json").read_bytes())
        self.assertEqual(pdf, self.path.with_name("source.pdf").read_bytes())
        self.assertFalse((self.root / "00_project/_desktop-note.lock").exists())

    def test_external_edit_conflicts_without_overwrite_and_encrypts_recovery(self):
        before = self.notes.read(self.pid)
        self.path.write_text("# EXTERNAL VERSION\n", encoding="utf-8")
        result = self.notes.save(self.pid, "# UNSAVED PRIVATE FIXTURE\n", before["hash"])
        self.assertTrue(result["conflict"])
        self.assertEqual(self.path.read_text("utf-8"), "# EXTERNAL VERSION\n")
        restored = self.state.recovery(self.root, self.pid)
        self.assertEqual(restored["text"], "# UNSAVED PRIVATE FIXTURE\n")
        recovery = next((self.state.folder / "recovery").glob("*.bin"))
        self.assertNotIn(b"UNSAVED PRIVATE FIXTURE", recovery.read_bytes())

    def test_replace_failure_retains_original_and_latest_draft(self):
        before = self.notes.read(self.pid)
        real = os.replace
        def fail_note(source, destination):
            if Path(destination) == self.path:
                raise OSError("simulated full disk")
            return real(source, destination)
        with patch("desktop_store.os.replace", side_effect=fail_note):
            with self.assertRaises(OSError):
                self.notes.save(self.pid, "# DRAFT AFTER FAILURE\n", before["hash"])
        self.assertEqual(self.notes.read(self.pid)["hash"], before["hash"])
        self.assertEqual(self.state.recovery(self.root, self.pid)["text"], "# DRAFT AFTER FAILURE\n")

    def test_recovery_can_survive_project_drive_unavailable(self):
        moved = self.root.with_name("offline")
        self.root.rename(moved)
        self.notes.draft(self.pid, "unsaved while offline", "base")
        self.assertEqual(self.state.recovery(self.root, self.pid)["text"], "unsaved while offline")
        moved.rename(self.root)

    def test_controller_rejects_stale_project_and_arbitrary_paths(self):
        api = DesktopAPI(self.state, self.root)
        result = api.save_note(str(self.root / "wrong"), self.pid, "bad", "hash")
        self.assertFalse(result["ok"])
        self.assertFalse(api.read_note(str(self.root), "../../secret")["ok"])
        self.assertFalse(api.open_link("file:///C:/Windows/notepad.exe")["ok"])
        self.assertFalse(api.open_link("javascript:alert(1)")["ok"])

    def test_project_missing_is_not_recreated_and_recent_project_is_retained(self):
        self.state.data["last_project"] = str(self.root / "missing")
        self.state.flush()
        api = DesktopAPI(self.state)
        self.assertFalse(api.get_status()["available"])
        self.assertFalse((self.root / "missing").exists())
        self.assertEqual(self.state.data["last_project"], str(self.root / "missing"))

    def test_preferences_and_last_project_restore(self):
        api = DesktopAPI(self.state, self.root)
        ui = {"last_paper": self.pid, "positions": {self.pid: 333}, "font_size": 19, "private_key": "must not persist"}
        self.assertTrue(api.save_ui(str(self.root), ui)["ok"])
        reopened = DesktopAPI(StateStore(self.state.folder))
        value = reopened.get_status()
        self.assertEqual(value["ui"]["positions"][self.pid], 333)
        self.assertNotIn("private_key", value["ui"])

    def test_signature_detects_external_note_change(self):
        first = self.notes.signature()
        self.path.write_text("# External changes\n", encoding="utf-8")
        self.assertNotEqual(first, self.notes.signature())

    def test_link_refresh_does_not_hide_a_concurrent_external_edit(self):
        path = self.path.with_name("paper.json")
        before = path.stat()
        initial = self.notes.signature()
        path.write_bytes(path.read_bytes() + b" ")
        self.assertEqual(self.notes.link_signatures(self.pid, before)["previous_signature"], initial)
        self.path.write_text("# Externally updated", encoding="utf-8")
        delta = self.notes.link_signatures(self.pid, before)
        self.assertNotEqual(delta["previous_signature"], initial)
        self.assertEqual(delta["signature"], self.notes.signature())

    def test_close_keeps_latest_draft_and_cancel_does_not_close(self):
        api = DesktopAPI(self.state, self.root)
        snapshot = {"dirty": True, "project": str(self.root), "pid": self.pid,
                    "text": "last unsaved keystroke", "base_hash": "old", "ui": {}}
        api._window = SimpleNamespace(events=SimpleNamespace(loaded=SimpleNamespace(is_set=lambda: True)), evaluate_js=lambda _: snapshot,
            create_confirmation_dialog=lambda *_: False, width=1200, height=800)
        self.assertFalse(api._prepare_close())
        self.assertEqual(self.state.recovery(self.root, self.pid)["text"], snapshot["text"])

    def test_close_is_cancelled_when_recovery_cannot_be_written(self):
        api = DesktopAPI(self.state, self.root)
        snapshot = {"dirty": True, "project": str(self.root), "pid": self.pid,
                    "text": "last edit", "base_hash": "old", "ui": {}}
        api._window = SimpleNamespace(events=SimpleNamespace(loaded=SimpleNamespace(is_set=lambda: True)), evaluate_js=lambda _: snapshot,
            create_confirmation_dialog=lambda *_: True, width=1200, height=800)
        with patch.object(self.state, "recovery", side_effect=OSError("full disk")):
            self.assertFalse(api._prepare_close())

    def test_close_returns_to_message_pump_before_snapshot_and_second_close(self):
        api = DesktopAPI(self.state, self.root)
        loaded = threading.Event()
        loaded.set()
        entered, pump, closed = (threading.Event() for _ in range(3))
        snapshots, approvals = [], []
        ui_thread = threading.get_ident()

        def evaluate(script):
            snapshots.append(threading.get_ident())
            entered.set()
            if not pump.wait(2):
                raise RuntimeError("UI thread is blocked by the closing callback")
            return {"dirty": True, "project": str(self.root), "pid": self.pid,
                    "text": "final input", "base_hash": "old"}

        def destroy():
            approvals.append(api._closing())
            closed.set()

        api._window = SimpleNamespace(events=SimpleNamespace(loaded=loaded), evaluate_js=evaluate,
            create_confirmation_dialog=lambda *_: True, destroy=destroy, width=1000, height=700)
        self.assertFalse(api._closing())
        self.assertTrue(entered.wait(2))
        self.assertFalse(api._closing())   # A repeated click must not schedule a second snapshot.
        pump.set()
        self.assertTrue(closed.wait(3))
        self.assertEqual(len(snapshots), 1)
        self.assertNotEqual(snapshots[0], ui_thread)
        self.assertEqual(approvals, [True])
        self.assertEqual(self.state.recovery(self.root, self.pid)["text"], "final input")

    def test_cancel_resumes_editor_and_next_close_can_succeed(self):
        api = DesktopAPI(self.state, self.root)
        loaded = threading.Event()
        loaded.set()
        confirmations = iter((False, True))
        calls = []
        def evaluate(script):
            calls.append(script)
            return {"dirty": True, "project": str(self.root), "pid": self.pid,
                    "text": "draft", "base_hash": "old"}
        api._window = SimpleNamespace(events=SimpleNamespace(loaded=loaded), evaluate_js=evaluate,
            create_confirmation_dialog=lambda *_: next(confirmations),
            destroy=lambda: calls.append("closed"), width=1000, height=700)
        for attempt in range(2):
            self.assertFalse(api._closing())
            self.assertTrue(api._close_pending.acquire(timeout=3))
            api._close_pending.release()
            self.assertEqual("closed" in calls, attempt == 1)
        self.assertEqual(calls.count("document.body.inert = false"), 1)

    def test_drafts_for_two_papers_are_not_confused(self):
        second = Workspace(self.root).register(make_pdf(self.root / "10_inbox/two.pdf", "two"))["paper_id"]
        api = DesktopAPI(self.state, self.root)
        for pid in (self.pid, second):
            self.assertTrue(api.update_draft(str(self.root), pid, "identical text", "base", True)["ok"])
        api._flush_drafts()
        self.assertEqual(self.state.recovery(self.root, self.pid)["text"], "identical text")
        self.assertEqual(self.state.recovery(self.root, second)["text"], "identical text")

    def test_research_inventory_refreshes_and_combines_paper_specific_sources(self):
        ws = self.notes.workspace
        second = ws.register(make_pdf(self.root / "10_inbox/two.pdf", "second"), title="Second")["paper_id"]
        project = str(self.root)
        api = DesktopAPI(self.state, project)
        self.assertEqual(api.list_papers(project)["research_assets"], {"items": [], "errors": []})
        first_signature = api.get_status()["signature"]
        manifest = self.path.with_name("research_assets.json")
        entry = {"kind": "code", "id": "network", "name": "Network models", "models": ["MLP"],
                 "url": "https://example.org/network", "license": "MIT"}
        manifest.write_text(json.dumps({"schema_version": 1, "items": [entry]}), "utf-8")
        single_signature = api.get_status()["signature"]
        self.assertNotEqual(first_signature, single_signature)
        second_manifest = ws.papers / second / manifest.name
        (second_manifest.parent / "archive.zip").write_bytes(b"fixture")
        second_entry = {**entry, "name": "Network models v2", "models": ["RNN", "MLP"],
                        "url": "https://example.org/network-v2", "local_file": "archive.zip", "license": "Apache-2.0"}
        unlicensed = {**entry, "id": "unlicensed", "license": "未注明"}
        missing_link = {**entry, "id": "missing-link", "url": ""}
        dataset = {"kind": "dataset", "id": "network", "name": "Network series", "url": None}
        second_manifest.write_text(json.dumps({"schema_version": 1,
                                               "items": [second_entry, unlicensed, missing_link, dataset]}), "utf-8")
        catalog = api.list_papers(project)["research_assets"]
        self.assertEqual(catalog["errors"], [])
        code, data = catalog["items"]
        self.assertEqual(code["models"], ["MLP", "RNN"])
        self.assertEqual([s["paper_id"] for s in code["sources"]], [self.pid, second])
        self.assertEqual([(s["license"], s["local_file"]) for s in code["sources"]],
                         [("MIT", ""), ("Apache-2.0", "archive.zip")])
        self.assertEqual((data["kind"], data["id"]), ("dataset", "network"))
        self.assertEqual(data["sources"][0]["paper_title"], "Second")
        self.assertTrue(ws.check()["ok"])
        current_signature = api.get_status()["signature"]
        manifest.write_text(json.dumps({"schema_version": 1, "items": []}), "utf-8")
        self.assertNotEqual(api.get_status()["signature"], current_signature)
        self.assertEqual(api.list_papers(project)["research_assets"]["items"][0]["models"], ["RNN", "MLP"])
        second_manifest.unlink()
        self.assertEqual(api.list_papers(project)["research_assets"]["items"], [])

    def test_research_resource_launch_uses_current_paper_record_and_keeps_valid_entries(self):
        project = str(self.root)
        api = DesktopAPI(self.state, project)
        manifest = self.path.with_name("research_assets.json")
        local = self.path.parent / "my archive.zip"
        local.write_bytes(b"fixture")
        valid = {"kind": "code", "id": "shared", "name": "Model", "url": "https://example.org/model",
                 "local_file": local.name, "license": "BSD-3-Clause"}
        invalid = {"kind": "dataset", "id": "shared", "name": "Data", "url": "file:///test",
                   "local_file": "../other.zip"}
        manifest.write_text(json.dumps({"schema_version": 1, "items": [valid, invalid, valid, False]}), "utf-8")
        catalog = api.list_papers(project)["research_assets"]
        self.assertEqual(len(catalog["items"]), 2)
        self.assertEqual(len(catalog["errors"]), 4)
        self.assertTrue(all(e["paper_id"] == self.pid for e in catalog["errors"]))
        self.assertFalse(self.notes.workspace.check()["ok"])
        with patch("desktop.webbrowser.open", return_value=True) as browser, patch("desktop.subprocess.Popen") as reveal:
            self.assertTrue(api.open_research_asset(project, self.pid, "code", "shared", "web")["ok"])
            browser.assert_called_once_with(valid["url"])
            self.assertTrue(api.open_research_asset(project, self.pid, "code", "shared", "local")["ok"])
            args, = reveal.call_args.args
            self.assertEqual(Path(args[0]).name.lower(), "explorer.exe")
            self.assertEqual(args[1:], ["/select,", str(local)])
            local.unlink()
            for root, kind, target in ((project, "code", "local"), (project, "dataset", "web"),
                                       (project, "dataset", "local"), ("other", "code", "web")):
                self.assertFalse(api.open_research_asset(root, self.pid, kind, "shared", target)["ok"])
            manifest.write_text(json.dumps({"schema_version": 1, "items": [{**valid, "license": "待核"}]}), "utf-8")
            self.assertFalse(api.open_research_asset(project, self.pid, "code", "shared", "web")["ok"])
            manifest.write_text("not json", "utf-8")
            self.assertFalse(api.open_research_asset(project, self.pid, "code", "shared", "web")["ok"])
            invalid_list = api.list_papers(project)
            self.assertTrue(invalid_list["ok"])
            self.assertEqual(invalid_list["research_assets"]["items"], [])
            self.assertTrue(invalid_list["research_assets"]["errors"])
            self.assertEqual(browser.call_count, 1)
            self.assertEqual(reveal.call_count, 1)


if __name__ == "__main__":
    unittest.main()
