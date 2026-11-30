"""Read paper inventories for numbered study materials, research code and datasets."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


IDENTIFIER = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
IMAGE_TYPES = {".png", ".jpeg", ".jpg", ".webp"}


def _identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("编号标识有误")
    return value


def _text(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"缺少 {key} 字段")
    return value.strip()


def _file(directory, name, *, image=False):
    parts = name.split("/")
    if (not name or any(part in ("", ".", "..") for part in parts)
            or any(char in name for char in "\\:\x00")
            or (image and (len(parts) != 2 or parts[0] != "images"))
            or (not image and len(parts) != 1)):
        raise ValueError("文件位置不在本篇资料目录内")
    path = directory.joinpath(*parts)
    extensions = IMAGE_TYPES if image else {".pdf"}
    if path.suffix.lower() not in extensions or not path.resolve().is_relative_to(directory.resolve()):
        raise ValueError("文件类型或位置无效")
    if not path.is_file():
        raise ValueError(f"找不到文件 {name}")
    return path


def _read(directory, verify_pages):
    directory = Path(directory)
    manifest = directory / "resources.json"
    data = {"sources": [], "items": []}
    errors = []
    if not manifest.exists():
        return data, errors
    try:
        if not manifest.resolve().is_relative_to(directory.resolve()):
            raise ValueError("清单超出本篇目录")
        raw = json.loads(manifest.read_text("utf-8-sig"))
        if (not isinstance(raw, dict) or type(raw.get("schema_version")) is not int
                or raw["schema_version"] != 1
                or not all(isinstance(raw.get(k), list) for k in ("sources", "items"))):
            raise ValueError("资料清单版本或结构有误")
    except (ValueError, OSError) as exc:
        return data, [f"resources.json 无法读取（{exc}）"]

    if verify_pages:
        data["attachments"] = raw.get("attachments", [])
    sources = {}
    page_counts = {}
    for position, source in enumerate(raw["sources"], 1):
        try:
            if not isinstance(source, dict):
                raise ValueError("来源格式有误")
            key = _identifier(source.get("id"))
            scope, status = source.get("scope"), source.get("status")
            if key in sources or scope not in ("main", "supplement") or status not in ("available", "unavailable", "none"):
                raise ValueError("来源标识重复、范围或取得状态有误")
            entry = {"id": key, "label": _text(source, "label"), "scope": scope, "status": status}
            if status == "available":
                filename = _text(source, "file")
                pdf = _file(directory, filename)
                if verify_pages:
                    from pypdf import PdfReader
                    from pypdf.errors import PyPdfError
                    try:
                        page_counts[key] = len(PdfReader(pdf).pages)
                    except PyPdfError as exc:
                        raise ValueError(f"无法读取 {filename}") from exc
                    if "sha256" in source:
                        with pdf.open("rb") as stream:
                            if hashlib.file_digest(stream, "sha256").hexdigest() != source["sha256"]:
                                raise ValueError(f"{filename} 已变更，请重新核对资料")
                entry["file"] = filename
            if source.get("note"):
                entry["note"] = _text(source, "note")
            data["sources"].append(entry)
            sources[key] = entry
        except (ValueError, OSError) as exc:
            errors.append(f"来源 {position}（{exc}）")

    ids = set()
    for position, item in enumerate(raw["items"], 1):
        try:
            if not isinstance(item, dict):
                raise ValueError("条目格式有误")
            key = _identifier(item.get("id"))
            origin = _identifier(item.get("source"))
            kind, page = item.get("kind"), item.get("page")
            if key in ids or kind not in ("figure", "table", "equation"):
                raise ValueError("条目标识重复或资料类型有误")
            if origin not in sources or sources[origin]["status"] != "available":
                raise ValueError("缺少可读取的来源")
            if type(page) is not int or page < 1 or (origin in page_counts and page > page_counts[origin]):
                raise ValueError("原文物理页码有误")
            filename = _text(item, "image")
            _file(directory, filename, image=True)
            entry = {"id": key, "source": origin, "kind": kind, "page": page, "image": filename,
                     "number": _text(item, "number"), "title": _text(item, "title")}
            if item.get("description"):
                entry["description"] = _text(item, "description")
            ids.add(key)
            data["items"].append(entry)
        except (ValueError, OSError) as exc:
            errors.append(f"资料 {position}（{exc}）")
    return data, errors


def resource_catalog(directory):
    data, errors = _read(directory, verify_pages=False)
    if errors:
        data["error"] = "，".join(errors)
    return data


def _attachment_errors(directory, attachments, owner, digests):
    if not isinstance(attachments, list):
        return [f"{owner} 的 attachments 应为列表"]
    errors = []
    for number, record in enumerate(attachments, 1):
        try:
            if not isinstance(record, dict):
                raise ValueError("附件条目应为对象")
            status = record.get("status", "available")
            if status not in ("available", "unavailable", "none"):
                raise ValueError("取得状态有误")
            if status != "available":
                continue
            filename = _text(record, "file")
            path = asset_file(directory, filename)
            if "sha256" in record:
                expected = record["sha256"]
                if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
                    raise ValueError("SHA-256 格式有误")
                if path not in digests:
                    with path.open("rb") as stream:
                        digests[path] = hashlib.file_digest(stream, "sha256").hexdigest()
                if expected.lower() != digests[path]:
                    raise ValueError(f"{filename} 的 SHA-256 与登记值不符")
        except (ValueError, OSError, RuntimeError) as exc:
            errors.append(f"{owner} 附件 {number}（{exc}）")
    return errors


def validate_resource_catalog(directory, references=(), require_inventory=False, *, paper_meta=None):
    data, errors = _read(directory, verify_pages=True)
    digests = {}
    if paper_meta is not None and "attachments" in paper_meta:
        errors.extend(_attachment_errors(directory, paper_meta["attachments"], "paper.json", digests))
    errors.extend(_attachment_errors(directory, data.get("attachments", []), "resources.json", digests))
    if require_inventory:
        if not any(s["scope"] == "main" and s["status"] == "available" for s in data["sources"]):
            errors.append("请登记已核对的正文资料来源。")
        if not any(s["scope"] == "supplement" for s in data["sources"]):
            errors.append("请记录补充材料的收录情况。")
    missing = set(references) - {item["id"] for item in data["items"]}
    if missing:
        errors.append("正文对照链接缺少资料条目 " + "、".join(sorted(missing)))
    return errors


def asset_file(directory, filename):
    """Return a registered local file suitable for revealing in Windows Explorer."""
    directory = Path(directory)
    if directory.is_symlink() or directory.is_junction():
        raise ValueError("论文目录不能是链接")
    parts = filename.split("/")
    if (any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in parts)
            or re.search(r'[\x00-\x1f<>:"\\|?*]', filename)):
        raise ValueError("本地文件须使用论文目录内的相对路径")
    path = directory.joinpath(*parts).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("本地文件超出本篇目录")
    if not path.is_file():
        raise ValueError(f"找不到本地文件 {filename}")
    return path


def _asset_web_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or "@" in parsed.netloc
            or re.search(r"[\x00-\x20\x7f\\]", url)):
        raise ValueError("网址须为不含账号信息的 HTTPS 链接")
    # Accessing port also validates malformed or out-of-range port numbers.
    if parsed.port == 0:
        raise ValueError("网址端口无效")
    return url


def read_research_assets(directory):
    """Return usable entries and row-level diagnostics, even for a partially broken file."""
    directory = Path(directory)
    manifest = directory / "research_assets.json"
    try:
        if directory.is_symlink() or directory.is_junction() or manifest.is_symlink():
            raise ValueError("清单位置不能是链接")
        raw = json.loads(manifest.read_text("utf-8-sig"))
        if (not isinstance(raw, dict) or type(raw.get("schema_version")) is not int
                or raw["schema_version"] != 1 or not isinstance(raw.get("items"), list)):
            raise ValueError("清单版本或结构有误")
    except FileNotFoundError:
        return [], []
    except (OSError, ValueError, RecursionError) as exc:
        return [], [f"research_assets.json 无法读取（{exc}）"]

    entries, errors, seen = [], [], set()
    for position, item in enumerate(raw["items"], 1):
        label = f"research_assets.json 条目 {position}"
        try:
            if not isinstance(item, dict) or item.get("kind") not in ("code", "dataset"):
                raise ValueError("类型须为 code 或 dataset")
            key = (item["kind"], _identifier(item.get("id")))
            if key in seen:
                raise ValueError("同篇资源标识重复")
            entry = {"kind": key[0], "id": key[1], "name": _text(item, "name")}
            for field in ("description", "category", "availability", "license", "url", "local_file"):
                value = item.get(field, "")
                if not isinstance(value, str):
                    raise ValueError(f"{field} 应为文本")
                entry[field] = value.strip()
            models = item.get("models", [])
            if not isinstance(models, list) or not all(isinstance(m, str) and m.strip() for m in models):
                raise ValueError("models 须为模型名称列表")
            entry["models"] = list(dict.fromkeys(m.strip() for m in models))
        except ValueError as exc:
            errors.append(f"{label}（{exc}）")
            continue
        # A missing local copy must not remove the bibliographic entry or its website.
        for field, validate in (("url", _asset_web_url), ("local_file", lambda name: asset_file(directory, name))):
            if entry[field]:
                try:
                    validate(entry[field])
                except (OSError, ValueError, RuntimeError) as exc:
                    errors.append(f"{label} {field}（{exc}）")
                    entry[field] = ""
        entries.append(entry)
        seen.add(key)
    return entries, errors


def research_asset_catalog(papers_dir, papers):
    grouped, errors = {}, []
    for paper in papers:
        pid, title = paper["id"], paper["title"]
        entries, problems = read_research_assets(papers_dir / pid)
        errors.extend({"paper_id": pid, "message": message} for message in problems)
        for entry in entries:
            key = (entry["kind"], entry["id"])
            if key not in grouped:
                grouped[key] = {"kind": entry["kind"], "id": entry["id"], "name": entry["name"],
                                "models": [], "sources": []}
            group = grouped[key]
            group["sources"].append({**entry, "paper_id": pid, "paper_title": title})
            group["models"].extend(m for m in entry["models"] if m not in group["models"])
    return {"items": sorted(grouped.values(), key=lambda item: (item["kind"], item["name"].casefold(), item["id"])),
            "errors": errors}
