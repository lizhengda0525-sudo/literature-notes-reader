"""Candidate merging and edits use disposable workspaces, never research notes."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "90_system/scripts"))
from literature import WorkspaceError
from literature_overview import build_overview, candidate_id, load_candidates, update_candidate


class OverviewTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".tmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="overview-tests-", dir=ROOT / ".tmp")
        self.root = Path(self.temp.name) / "工作区"
        for folder in ("00_project", "20_papers", "10_inbox", "90_system"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        (self.root / "90_system/workspace.json").write_text('{"schema_version":1}', "utf-8")
        self.cid = candidate_id("A candidate paper", 2026, "ICLR")
        self.candidate = {"candidate_id": self.cid, "title": "A candidate paper", "year": 2026,
                          "venue": "ICLR", "authors": ["First Author"], "categories": ["A"],
                          "priority": "high", "publication_status": "unverified",
                          "bibliography_status": "unverified", "source_url": None,
                          "provenance": [{"file": "00_project/search_log.md", "scope": "unverified lead"}]}
        self.pool = {"schema_version": 1, "candidates": [copy.deepcopy(self.candidate)]}
        self.pool_path = self.root / "00_project/candidates.json"
        self.write_pool()

    def tearDown(self):
        self.temp.cleanup()

    def write_pool(self):
        self.pool_path.write_text(json.dumps(self.pool, ensure_ascii=False), "utf-8")

    def add_paper(self, title="A candidate paper", year=2026):
        folder = self.root / "20_papers/P0001"
        folder.mkdir()
        (folder / "source.pdf").write_bytes(b"fixture PDF, not parsed")
        (folder / "close-reading.md").write_text("# Personal fixture\n", "utf-8")
        meta = {"paper_id": "P0001", "title": title, "year": year, "authors": ["First Author", "Coauthor"],
                "reading_status": "deep_read", "verification_status": "unreviewed", "priority": "medium",
                "source": {"current_version": "v1", "versions": [{"version": "v1", "file": "source.pdf"}]},
                "source_url": "https://example.org/paper", "publication": {"conference": "ICLR"},
                "note_path": "close-reading.md", "zotero_item_key": "ABCD1234", "zotero_library_type": "user",
                "zotero_library_id": 0}
        (folder / "paper.json").write_text(json.dumps(meta), "utf-8")
        return folder

    def test_overview_is_read_only_and_keeps_unverified_candidate_unread(self):
        before = self.pool_path.read_bytes()
        overview = build_overview(self.root)
        row = overview["rows"][0]
        self.assertEqual(overview["counts"]["candidates"], 1)
        self.assertEqual(row["reading_status"], "queued")
        self.assertEqual(row["verification_status"], "unreviewed")
        self.assertEqual(row["publication_status"], "unverified")
        self.assertIsNone(row["source_url"])
        self.assertEqual(before, self.pool_path.read_bytes())
        self.assertFalse(list(self.root.glob("20_papers/P*")))

    def test_registered_paper_replaces_candidate_without_double_count_or_losing_provenance(self):
        folder = self.add_paper()
        meta_before = (folder / "paper.json").read_bytes()
        note_before = (folder / "close-reading.md").read_bytes()
        overview = build_overview(self.root)
        self.assertEqual(overview["counts"]["total"], 1)
        self.assertEqual(overview["counts"]["registered"], 1)
        self.assertEqual(overview["counts"]["candidates"], 0)
        row = overview["rows"][0]
        self.assertEqual(row["candidate_id"], self.cid)
        self.assertEqual(row["id"], "P0001")
        self.assertEqual(row["authors"], ["First Author", "Coauthor"])
        self.assertEqual(row["reading_status"], "deep_read")
        self.assertEqual(row["verification_status"], "unreviewed")
        self.assertEqual(row["provenance"][0]["scope"], "unverified lead")
        self.assertTrue(row["zotero"]["linked"])
        self.assertEqual(row["zotero"]["item_url"], "zotero://select/library/items/ABCD1234")
        self.assertEqual(meta_before, (folder / "paper.json").read_bytes())
        self.assertEqual(note_before, (folder / "close-reading.md").read_bytes())

    def test_same_title_different_year_does_not_hide_candidate(self):
        self.add_paper(year=2025)
        self.assertEqual(build_overview(self.root)["counts"]["total"], 2)

    def test_stale_explicit_reference_is_visible_and_cannot_hide_another_paper(self):
        self.add_paper(title="Another paper")
        self.pool["candidates"][0]["paper_id"] = "P0001"
        self.write_pool()
        result = build_overview(self.root)
        self.assertEqual(result["counts"]["total"], 2)
        self.assertIn("关联失效", result["warnings"][0])

    def test_fulltext_claim_is_checked_against_actual_local_file(self):
        self.pool["candidates"][0]["fulltext_path"] = "10_inbox/fixture.pdf"
        self.write_pool()
        self.assertEqual(build_overview(self.root)["rows"][0]["fulltext_status"], "missing")
        (self.root / "10_inbox/fixture.pdf").write_bytes(b"fixture")
        row = build_overview(self.root)["rows"][0]
        self.assertEqual(row["fulltext_status"], "available")
        self.assertEqual(row["reading_status"], "queued")

    def test_candidate_edits_preserve_provenance_and_reject_stale_changes(self):
        _, digest = load_candidates(self.root)
        result = update_candidate(self.root, self.cid, {"priority": "low", "selection": "deferred"}, digest)
        self.assertTrue(result["ok"])
        after = self.pool_path.read_bytes()
        stale = update_candidate(self.root, self.cid, {"priority": "high"}, digest)
        self.assertTrue(stale["conflict"])
        self.assertEqual(after, self.pool_path.read_bytes())
        item = load_candidates(self.root)[0]["candidates"][0]
        self.assertEqual(item["provenance"], self.candidate["provenance"])
        self.assertEqual(item["title"], self.candidate["title"])
        self.assertEqual(item["priority"], "low")

    def test_edits_cannot_mark_read_reviewed_or_mutate_identity(self):
        before = self.pool_path.read_bytes()
        for changes in ({"reading_status": "deep_read"}, {"verification_status": "reviewed"},
                        {"title": "Forged title"}, {"paper_id": "P0001"}, {"source_url": "https://example.org"}):
            with self.subTest(changes=changes), self.assertRaises(WorkspaceError):
                update_candidate(self.root, self.cid, changes)
        self.assertEqual(before, self.pool_path.read_bytes())

    def test_auto_matched_registered_candidate_cannot_be_edited_as_a_separate_copy(self):
        self.add_paper()
        before = self.pool_path.read_bytes()
        with self.assertRaises(WorkspaceError):
            update_candidate(self.root, self.cid, {"priority": "low"})
        self.assertEqual(before, self.pool_path.read_bytes())

    def test_export_status_is_visible_without_copying_secrets_from_export_record(self):
        folder = self.add_paper()
        path = folder / "paper.json"
        meta = json.loads(path.read_text("utf-8"))
        meta["zotero_note_export"] = {"status": "partial", "md": "linked", "native": "exported",
                                       "exported_at": "2026-12-02T21:00:00+08:00", "token": "fixture-secret"}
        path.write_text(json.dumps(meta), "utf-8")
        row = build_overview(self.root)["rows"][0]
        self.assertEqual(row["zotero"]["md_status"], "linked")
        self.assertEqual(row["zotero"]["native_status"], "exported")
        self.assertEqual(row["zotero"]["sync_status"], "partial")
        self.assertNotIn("fixture-secret", json.dumps(row))

    def test_failed_atomic_save_preserves_pool_and_cleans_own_lock_and_temporary(self):
        before = self.pool_path.read_bytes()
        with patch("literature_overview.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                update_candidate(self.root, self.cid, {"priority": "low"})
        self.assertEqual(before, self.pool_path.read_bytes())
        self.assertFalse((self.pool_path.parent / "_candidates.lock").exists())
        self.assertFalse(list(self.pool_path.parent.glob("*.tmp")))

    def test_unsafe_paths_and_urls_never_escape_workspace(self):
        self.pool["candidates"][0]["fulltext_path"] = "../outside.pdf"
        self.write_pool()
        with self.assertRaises(WorkspaceError):
            build_overview(self.root)
        del self.pool["candidates"][0]["fulltext_path"]
        self.pool["candidates"][0]["source_url"] = "javascript:alert(1)"
        self.write_pool()
        self.assertIsNone(build_overview(self.root)["rows"][0]["source_url"])

    def test_old_workspace_without_candidate_pool_still_loads(self):
        self.pool_path.unlink()
        self.add_paper()
        result = build_overview(self.root)
        self.assertEqual(result["counts"]["registered"], 1)
        self.assertEqual(result["counts"]["candidates"], 0)
        self.assertIsNone(result["candidate_hash"])

    def test_duplicate_candidate_identifiers_fail_visibly(self):
        self.pool["candidates"].append(copy.deepcopy(self.candidate))
        self.write_pool()
        with self.assertRaises(WorkspaceError):
            build_overview(self.root)


if __name__ == "__main__":
    unittest.main()
