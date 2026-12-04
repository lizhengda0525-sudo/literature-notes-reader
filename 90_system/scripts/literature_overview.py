"""One overview of research candidates and registered papers, without parallel notes."""
from __future__ import annotations

from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from urllib.parse import urlsplit

from literature import Workspace, WorkspaceError, now, safe_path

CATEGORY_LABELS = {
    "A": "时变或动态因果图", "B": "Granger 与神经 Granger",
    "C": "非平稳、状态切换与可识别性", "D": "评测基准与脑数据验证",
    "E": "脑网络有效连接应用",
}
PRIORITIES = ("high", "medium", "low")
SELECTIONS = ("candidate", "shortlisted", "deferred", "excluded")
EDITABLE = {"priority", "relevance", "selection", "tags"}


def _norm(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value or "").casefold()
                   if c.isalnum())


def candidate_id(title, year=None, venue=""):
    """A stable candidate identity, unrelated to the reserved P-number history."""
    value = f"{_norm(title)}|{year or ''}|{_norm(venue)}"
    return "C" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _url(value):
    if not isinstance(value, str):
        return None
    parts = urlsplit(value)
    return value if parts.scheme in {"http", "https"} and parts.netloc else None


def _candidate_path(root):
    root = Path(root).resolve()
    path = root / "00_project" / "candidates.json"
    for part in (path, path.parent):
        if part.is_symlink() or part.is_junction():
            raise WorkspaceError("候选记录路径不能是链接或目录联接。")
    if not path.resolve().is_relative_to(root):
        raise WorkspaceError("候选记录路径超出项目。")
    return path


def load_candidates(root):
    """Return an empty pool for old workspaces; malformed pools fail visibly."""
    path = _candidate_path(root)
    if not path.exists():
        return {"schema_version": 1, "candidates": [], "supplemental_leads": []}, None
    raw = path.read_bytes()
    if len(raw) > 4 * 1024 * 1024:
        raise WorkspaceError("候选记录超过支持的 4 MB。")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("candidates"), list):
        raise WorkspaceError("候选记录格式无效。")
    seen = set()
    for entry in data["candidates"]:
        if not isinstance(entry, dict):
            raise WorkspaceError("候选条目格式无效。")
        cid = entry.get("candidate_id", "")
        if not isinstance(cid, str) or not re.fullmatch(r"C[0-9a-f]{12}", cid) or cid in seen:
            raise WorkspaceError("候选编号无效或重复。")
        if not isinstance(entry.get("title"), str) or not entry["title"].strip():
            raise WorkspaceError("候选条目缺少题名。")
        if not isinstance(entry.get("authors", []), list) or not all(isinstance(a, str) for a in entry.get("authors", [])):
            raise WorkspaceError("候选作者格式无效。")
        if entry.get("priority", "medium") not in PRIORITIES or entry.get("selection", "candidate") not in SELECTIONS:
            raise WorkspaceError("候选优先级或筛选状态无效。")
        seen.add(cid)
    return data, hashlib.sha256(raw).hexdigest()


def _scope(meta):
    key = meta.get("zotero_item_key")
    valid = isinstance(key, str) and re.fullmatch(r"[A-Z0-9]{8}", key)
    kind, ident = meta.get("zotero_library_type"), meta.get("zotero_library_id")
    scope = "library" if kind == "user" else f"groups/{ident}" if kind == "group" and str(ident).isdecimal() else None
    note_sync = meta.get("zotero_note_export", {})
    if not isinstance(note_sync, dict):
        note_sync = {}
    # Keep the payload small and never copy credentials from any synchronization record.
    return {"linked": bool(valid and scope), "item_key": key if valid else None,
            "library_type": kind, "library_id": ident,
            "item_url": f"zotero://select/{scope}/items/{key}" if valid and scope else None,
            "md_status": note_sync.get("md", "not_linked"),
            "native_status": note_sync.get("native", "not_exported"),
            "sync_status": note_sync.get("status", "pending"),
            "last_synced_at": note_sync.get("exported_at"),
            "last_attempted_at": note_sync.get("attempted_at")}


def _candidate_row(entry, root):
    row = copy.deepcopy(entry)
    row.update({"id": entry["candidate_id"], "paper_id": None, "kind": "candidate",
                "reading_status": "queued", "verification_status": "unreviewed",
                "note_path": None, "zotero": _scope({})})
    row.setdefault("priority", "medium")
    row.setdefault("selection", "candidate")
    row.setdefault("relevance", "")
    row.setdefault("categories", [])
    row.setdefault("tags", [])
    row.setdefault("research_questions", [])
    row["source_url"] = _url(row.get("source_url"))
    row["fulltext_status"] = "not_obtained"
    row["fulltext_path"] = None
    relative = entry.get("fulltext_path")
    if relative:
        file = safe_path(root, relative)
        if file.is_file():
            row["fulltext_status"], row["fulltext_path"] = "available", relative
        else:
            row["fulltext_status"] = "missing"
    return row


def _venue(meta):
    pub = meta.get("publication") or {}
    conference = pub.get("conference", "")
    for short in ("NeurIPS", "ICML", "ICLR", "CLeaR", "AISTATS", "UAI", "KDD", "AAAI", "IJCAI", "ICASSP", "MICCAI"):
        if short.lower() in conference.lower():
            return short
    if "Learning Representations" in conference:
        return "ICLR"
    return pub.get("journal") or conference or "未填写"


def _registered_row(ws, meta, candidate=None):
    row = _candidate_row(candidate, ws.root) if candidate else {}
    pid = meta["paper_id"]
    folder = safe_path(ws.root, f"20_papers/{pid}")
    note = safe_path(folder, meta.get("note_path", "close-reading.md"))
    source = ws.source(meta)
    pdf = safe_path(folder, source["file"])
    row.update({"id": pid, "paper_id": pid, "kind": "registered",
                "candidate_id": candidate.get("candidate_id") if candidate else None,
                "title": meta["title"], "authors": meta.get("authors", []),
                "author_scope": "registered_metadata", "year": meta.get("year"),
                "venue": candidate.get("venue") if candidate else _venue(meta),
                "doi": meta.get("doi"), "source_url": _url(meta.get("source_url")),
                "priority": meta.get("priority", "medium"),
                "reading_status": meta.get("reading_status", "queued"),
                "verification_status": meta.get("verification_status", "unreviewed"),
                "bibliography_status": "registered",
                "publication_status": candidate.get("publication_status", "unverified") if candidate else
                "published" if (meta.get("publication") or {}).get("journal") or
                (meta.get("publication") or {}).get("conference") else "unverified",
                "publication": copy.deepcopy(meta.get("publication") or {}),
                "fulltext_status": "available" if pdf.is_file() else "missing",
                "fulltext_path": pdf.relative_to(ws.root).as_posix(),
                "note_path": note.relative_to(ws.root).as_posix() if note.is_file() else None,
                "tags": meta.get("tags", []), "research_questions": meta.get("research_questions", []),
                "zotero": _scope(meta), "updated_at": meta.get("updated_at")})
    row.setdefault("categories", [])
    row.setdefault("relevance", "")
    row.setdefault("selection", "candidate")
    row.setdefault("provenance", [])
    return row


def _match(entry, metas):
    explicit = entry.get("paper_id")
    if explicit:
        if explicit not in metas:
            return None
        # Explicit stale references must never cause an unrelated paper to hide a candidate.
        title = _norm(re.sub(r"（[^）]+）$", "", entry["title"]))
        if title == _norm(metas[explicit].get("title")):
            return explicit
        if entry.get("doi") and entry["doi"].casefold() == (metas[explicit].get("doi") or "").casefold():
            return explicit
        return None
    doi = (entry.get("doi") or "").casefold()
    title = _norm(re.sub(r"（[^）]+）$", "", entry["title"]))
    matches = []
    for pid, meta in metas.items():
        same_doi = bool(doi and doi == (meta.get("doi") or "").casefold())
        same_title = title == _norm(meta.get("title"))
        same_year = entry.get("year") is None or meta.get("year") is None or entry["year"] == meta["year"]
        if same_doi or same_title and same_year:
            matches.append(pid)
    return matches[0] if len(matches) == 1 else None


def build_overview(root):
    """Build the current merged view. This function performs no writes or network calls."""
    ws = Workspace(root)
    data, digest = load_candidates(ws.root)
    metas = {pid: ws.paper(pid) for pid in ws.ids()}
    matched, rows, warnings = {}, [], list(data.get("warnings", []))
    for entry in data["candidates"]:
        pid = _match(entry, metas)
        if pid and pid not in matched:
            matched[pid] = entry
        elif pid:
            warnings.append(f"候选 {entry['candidate_id']} 与 {pid} 重复，已合并显示。")
        else:
            if entry.get("paper_id"):
                warnings.append(f"候选 {entry['candidate_id']} 的登记关联失效，请核对。")
            rows.append(_candidate_row(entry, ws.root))
    rows.extend(_registered_row(ws, meta, matched.get(pid)) for pid, meta in metas.items())
    rank = {"high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda row: (rank.get(row["priority"], 1), -(row.get("year") or 0), row["title"].casefold()))
    reading = Counter(row["reading_status"] for row in rows)
    publication = Counter(row.get("publication_status", "unverified") for row in rows)
    counts = {"total": len(rows), "registered": len(metas),
              "candidates": sum(row["kind"] == "candidate" for row in rows),
              "fulltext_available": sum(row["fulltext_status"] == "available" for row in rows),
              "deep_read": reading.get("deep_read", 0),
              "zotero_linked": sum(row["zotero"]["linked"] for row in rows),
              "needs_recheck": sum(row.get("bibliography_status") in {"needs_recheck", "unverified"} for row in rows),
              "reading": dict(reading), "publication": dict(publication),
              "supplemental_leads": len(data.get("supplemental_leads", []))}
    return {"schema_version": 1, "rows": rows, "counts": counts, "candidate_hash": digest,
            "filters": {"venues": sorted({row.get("venue", "未填写") for row in rows}),
                        "years": sorted({row["year"] for row in rows if row.get("year") is not None}, reverse=True),
                        "categories": CATEGORY_LABELS, "priorities": list(PRIORITIES),
                        "selections": list(SELECTIONS)},
            "supplemental_leads": copy.deepcopy(data.get("supplemental_leads", [])),
            "warnings": warnings}


def update_candidate(root, cid, changes, expected_hash=None):
    """Edit reading choices only; bibliography, registration and review remain protected."""
    if not isinstance(cid, str) or not re.fullmatch(r"C[0-9a-f]{12}", cid):
        raise WorkspaceError("无效候选编号。")
    if not isinstance(changes, dict) or not changes or set(changes) - EDITABLE:
        raise WorkspaceError("只能修改候选优先级、研究关联、筛选状态和标签。")
    if "priority" in changes and changes["priority"] not in PRIORITIES:
        raise WorkspaceError("无效候选优先级。")
    if "selection" in changes and changes["selection"] not in SELECTIONS:
        raise WorkspaceError("无效候选筛选状态。")
    if "relevance" in changes and (not isinstance(changes["relevance"], str) or len(changes["relevance"]) > 4000):
        raise WorkspaceError("研究关联须为不超过 4000 字的文字。")
    if "tags" in changes and (not isinstance(changes["tags"], list) or len(changes["tags"]) > 40
                              or any(not isinstance(tag, str) or not tag.strip() or len(tag) > 100 for tag in changes["tags"])):
        raise WorkspaceError("标签须为不超过 40 项的文字列表，每项最多 100 字。")
    path = _candidate_path(root)
    lock = path.with_name("_candidates.lock")
    if lock.is_symlink() or lock.is_junction():
        raise WorkspaceError("候选保存锁路径异常。")
    try:
        fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    except FileExistsError as error:
        raise WorkspaceError("候选记录正在保存，或保存锁需要检查。") from error
    temporary = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"pid": os.getpid(), "at": now()}))
        data, digest = load_candidates(root)
        if expected_hash is not None and expected_hash != digest:
            return {"ok": False, "conflict": True, "candidate_hash": digest,
                    "error": "候选记录已在其他位置修改，请刷新后重试。"}
        item = next((entry for entry in data["candidates"] if entry["candidate_id"] == cid), None)
        if item is None:
            raise WorkspaceError("未找到候选条目。")
        workspace = Workspace(root)
        metas = {pid: workspace.paper(pid) for pid in workspace.ids()}
        if item.get("paper_id") or _match(item, metas):
            raise WorkspaceError("已登记论文请维护 paper.json 中的阅读信息。")
        item.update(copy.deepcopy(changes))
        item["updated_at"] = now()
        encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        with tempfile.NamedTemporaryFile(prefix="candidates-", suffix=".tmp", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        return {"ok": True, "candidate_id": cid, "candidate_hash": hashlib.sha256(encoded).hexdigest()}
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)
