"""Completion/export boundaries use disposable papers and a fake local client."""
from pathlib import Path
import json
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "90_system/scripts"))
from literature import Workspace, WorkspaceError, dump, load
from test_workflow import make_pdf


class NoteExportWorkflowTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".tmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="note-export-workflow-", dir=ROOT / ".tmp")
        self.root = Path(self.temp.name)
        for folder in ("00_project", "10_inbox", "20_papers", "30_reviews", "40_ideas", "90_system/templates"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        config = load(ROOT / "90_system/workspace.json")
        config.setdefault("zotero", {})["notes"] = {"enabled": True, "md_link": True, "native_note": True}
        dump(self.root / "90_system/workspace.json", config)
        shutil.copy(ROOT / "90_system/templates/paper_note.md", self.root / "90_system/templates/paper_note.md")
        (self.root / "00_project/questions.md").write_text("## RQ01 Test\n", "utf-8")
        (self.root / "00_project/sources.md").write_text("# Test sources\n", "utf-8")
        self.ws = Workspace(self.root)
        self.pid = self.ws.register(make_pdf(self.root / "10_inbox/test.pdf", "export"))["paper_id"]
        self.metadata = self.root / "20_papers" / self.pid / "paper.json"
        self.note = self.metadata.with_name("close-reading.md")
        chunks = ["# Synthetic complete note"]
        for heading in config["required_note_sections"]:
            chunks.extend(["", "## " + heading])
            if heading in ("摘要", "结论"):
                chunks.extend(["研究讨论了时间序列。", "<details>", "<summary>英文原文</summary>",
                               "", "We studied time series.", "", "</details>"])
            else:
                chunks.append("未找到作者原图，待你决定。" if heading == "主方法框架图" else "Synthetic analysis.")
        self.note.write_text("\n".join(chunks) + "\n", "utf-8")
        dump(self.note.with_name("resources.json"), {
            "schema_version": 1,
            "sources": [{"id": "main", "label": "正文", "scope": "main", "status": "available", "file": "source.pdf"},
                        {"id": "appendix", "label": "补充材料", "scope": "supplement", "status": "none"}],
            "items": []})
        self.export = Mock(return_value={"status": "awaiting_link", "state": {"status": "awaiting_link"}})
        self.module = patch.dict(sys.modules, {"zotero_notes": SimpleNamespace(export_notes=self.export)})
        self.module.start()

    def tearDown(self):
        self.module.stop()
        self.temp.cleanup()

    def complete(self):
        return self.ws.status(self.pid, reading="deep_read")

    def test_completion_queues_export_without_marking_human_reviewed(self):
        self.complete()
        self.export.assert_called_once_with(self.root, self.pid, client=None, allow_authorize=False,
                                            native=True, md=True)
        meta = self.ws.paper(self.pid)
        self.assertEqual(meta["verification_status"], "unreviewed")
        self.assertEqual(meta["reading_status"], "deep_read")
        self.assertEqual(meta["zotero_note_export"]["status"], "awaiting_link")
        self.assertFalse((self.root / ".tmp/zotero-notes").exists())

    def test_query_is_read_only_and_repeated_completion_does_not_grow_history(self):
        first = self.complete()
        saved = self.metadata.read_bytes()
        self.export.reset_mock()
        with patch.object(self.ws, "index", side_effect=AssertionError("unexpected index")):
            self.assertEqual(self.ws.status(self.pid), first)
            self.assertEqual(self.ws.note_export_status(self.pid)["status"], "awaiting_link")
            self.export.assert_not_called()
            self.assertEqual(self.complete(), first)
        self.export.assert_called_once()
        self.assertEqual(self.metadata.read_bytes(), saved)

    def test_incomplete_note_does_not_call_zotero(self):
        with self.assertRaises(WorkspaceError):
            self.note.write_text("# Incomplete\n", "utf-8")
            self.complete()
        self.assertEqual(self.ws.export_notes(self.pid)["status"], "not_ready")
        self.export.assert_not_called()

    def test_edited_deep_note_must_pass_validation_again(self):
        self.complete()
        self.export.reset_mock()
        self.note.write_text("# New unfinished text\n", "utf-8")
        result = self.ws.export_notes(self.pid)
        self.assertEqual(result["status"], "validation_failed")
        self.export.assert_not_called()

    def test_original_version_change_blocks_export(self):
        self.complete()
        self.export.reset_mock()
        self.ws.add_version(self.pid, make_pdf(self.root / "10_inbox/new.pdf", "different"), "new", activate=True)
        self.assertEqual(self.ws.export_notes(self.pid)["status"], "not_ready")
        self.export.assert_not_called()

    def test_disabled_auto_never_contacts_client_but_explicit_export_works(self):
        self.ws.config["zotero"]["notes"]["enabled"] = False
        dump(self.root / "90_system/workspace.json", self.ws.config)
        self.complete()
        self.export.assert_not_called()
        self.assertNotIn("zotero_note_export", self.ws.paper(self.pid))
        self.assertEqual(self.ws.export_notes(self.pid)["status"], "awaiting_link")
        self.export.assert_called_once()

    def test_failed_retry_retains_successful_child_keys_and_conflict_baseline(self):
        self.export.return_value = {"status": "synced", "state": {
            "status": "synced", "native_key": "NOTEKEY1", "md_key": "MDLINK01",
            "native_hash": "native baseline", "server_id": "library instance"}}
        self.complete()
        self.export.return_value = {"status": "unavailable", "state": {"status": "unavailable"}}
        result = self.ws.export_notes(self.pid)
        self.assertEqual(result["status"], "unavailable")
        stored = self.ws.paper(self.pid)["zotero_note_export"]
        self.assertEqual(stored["native_key"], "NOTEKEY1")
        self.assertEqual(stored["md_key"], "MDLINK01")
        self.assertEqual(stored["native_hash"], "native baseline")
        self.assertEqual(stored["server_id"], "library instance")

    def test_export_flags_are_forwarded_without_changing_human_status(self):
        self.ws.config["zotero"]["notes"].update({"md_link": False, "native_note": True})
        dump(self.root / "90_system/workspace.json", self.ws.config)
        self.complete()
        self.assertEqual(self.export.call_args.kwargs["md"], False)
        self.assertEqual(self.export.call_args.kwargs["native"], True)
        self.assertEqual(self.ws.paper(self.pid)["verification_status"], "unreviewed")

    def test_read_only_export_status_marks_changed_disk_note_as_stale(self):
        self.complete()
        original_metadata = self.metadata.read_bytes()
        self.note.write_text(self.note.read_text("utf-8") + "\nExternal edit\n", "utf-8")
        self.export.reset_mock()
        self.assertEqual(self.ws.note_export_status(self.pid)["status"], "stale")
        self.assertEqual(self.metadata.read_bytes(), original_metadata)
        self.export.assert_not_called()

    def test_export_failure_does_not_roll_back_local_completion(self):
        self.export.side_effect = OSError("fixture secret should not be exposed")
        self.complete()
        meta = self.ws.paper(self.pid)
        self.assertEqual(meta["reading_status"], "deep_read")
        self.assertEqual(meta["verification_status"], "unreviewed")
        self.assertEqual(meta["zotero_note_export"]["status"], "failed")
        self.assertNotIn("fixture secret", self.metadata.read_text("utf-8"))
        self.assertTrue(self.note.exists())

    def test_concurrent_unrelated_metadata_is_preserved(self):
        def change_metadata(*args, **kwargs):
            meta = self.ws.paper(self.pid)
            meta["priority"] = "high"
            meta["tags"] = ["user-added"]
            dump(self.metadata, meta)
            return {"status": "synced", "state": {"status": "synced", "native_key": "ABCDEFGH"}}
        self.export.side_effect = change_metadata
        self.complete()
        meta = self.ws.paper(self.pid)
        self.assertEqual(meta["priority"], "high")
        self.assertEqual(meta["tags"], ["user-added"])
        self.assertEqual(meta["zotero_note_export"]["status"], "synced")

    def test_note_change_during_export_does_not_stamp_stale_success(self):
        self.complete()
        before = self.ws.paper(self.pid)["zotero_note_export"]
        def change_note(*args, **kwargs):
            self.note.write_text(self.note.read_text("utf-8") + "\nUser edit\n", "utf-8")
            return {"status": "synced", "state": {"status": "synced"}}
        self.export.side_effect = change_note
        self.assertEqual(self.ws.export_notes(self.pid)["status"], "stale")
        self.assertEqual(self.ws.paper(self.pid)["zotero_note_export"], before)
        self.assertIn("User edit", self.note.read_text("utf-8"))

    def test_rebind_during_export_does_not_attach_state_to_new_parent(self):
        self.complete()
        def change_binding(*args, **kwargs):
            meta = self.ws.paper(self.pid)
            meta["zotero_item_key"] = "NEWTARGT"
            dump(self.metadata, meta)
            return {"status": "synced", "state": {"status": "synced"}}
        self.export.side_effect = change_binding
        self.assertEqual(self.ws.export_notes(self.pid)["status"], "stale")
        meta = self.ws.paper(self.pid)
        self.assertEqual(meta["zotero_item_key"], "NEWTARGT")
        self.assertEqual(meta["zotero_note_export"]["status"], "awaiting_link")

    def test_concurrent_export_is_not_repeated(self):
        self.complete()
        self.export.reset_mock()
        folder = self.root / ".tmp/zotero-notes"
        folder.mkdir(parents=True)
        (folder / (self.pid + ".lock")).write_text("fixture owner", "utf-8")
        self.assertEqual(self.ws.export_notes(self.pid)["status"], "busy")
        self.export.assert_not_called()

    def test_auto_hook_preserves_completed_work_when_state_cannot_be_written(self):
        self.ws.config["zotero"]["notes"]["enabled"] = False
        dump(self.root / "90_system/workspace.json", self.ws.config)
        self.complete()
        self.ws.config["zotero"]["notes"]["enabled"] = True
        dump(self.root / "90_system/workspace.json", self.ws.config)
        with patch.object(self.ws, "registration_lock", side_effect=WorkspaceError("fixture lock busy")):
            result = self.ws.auto_export_notes(self.pid)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.ws.paper(self.pid)["reading_status"], "deep_read")


if __name__ == "__main__":
    unittest.main()
