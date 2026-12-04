"""Single-direction, local Zotero note export. No database writes or cloud requests.

Bridge protocol 1 uses Zotero's JavaScript API (Zotero 7+). Workspace-scoped
grants use hashed tokens in Zotero and Windows DPAPI locally; background export never authorizes.
"""
from __future__ import annotations

import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit

from literature import Workspace, WorkspaceError, safe_path, now

BASE = "http://127.0.0.1:23119"
PREFIX = "/literature-notes/"


class ExportError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ExportError("failed", "本地 Zotero 接口发生重定向，已停止。")


class LocalZoteroAPI:
    """Only a fixed loopback origin. Tokens never enter project files or results."""
    def __init__(self, timeout=5, credential_dir=None):
        self.timeout = timeout
        self.tokens = {}
        self.credential_dir = Path(credential_dir) if credential_dir else Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LiteratureNotes/zotero-links"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, method, endpoint, payload=None, token=None, timeout=None):
        if not re.fullmatch(r"[a-z]+", endpoint):
            raise ValueError("Invalid local endpoint")
        headers = {"Content-Type": "application/json", "X-Literature-Client": "1"}
        if token:
            headers["X-Literature-Token"] = token
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(BASE + PREFIX + endpoint, data, headers, method=method)
        try:
            with self.opener.open(req, timeout=timeout or self.timeout) as result:
                return json.loads(result.read(8 * 1024 * 1024).decode("utf-8"))
        except urllib.error.HTTPError as error:
            status = {401: "needs_authorization", 403: "denied", 404: "bridge_required",
                      409: "conflict", 412: "conflict"}.get(error.code, "failed")
            raise ExportError(status, {"needs_authorization": "请先连接并授权 Zotero。",
                "denied": "Zotero 未允许本次操作。", "bridge_required": "请安装项目附带的 Zotero 笔记桥接插件。",
                "conflict": "Zotero 笔记或关联已更改，已保留原内容。"}.get(status, "Zotero 导出失败，请重试。")) from None
        except (OSError, ValueError, urllib.error.URLError):
            raise ExportError("unavailable", "无法连接本机 Zotero，请打开 Zotero 后重试。") from None

    def probe(self):
        try:
            result = self.request("GET", "status")
            if result.get("protocol") != 1:
                return {"status": "unsupported", "message": "Zotero 桥接插件版本不兼容。"}
            return {"status": "ready", **result}
        except ExportError as error:
            return {"status": error.status, "message": str(error)}

    def authorize(self, root):
        root = str(Path(root).resolve())
        result = self.request("POST", "authorize", {"root": root}, timeout=120)
        token = result.get("token")
        if not isinstance(token, str) or len(token) < 24:
            raise ExportError("denied", "Zotero 未授予有效连接。")
        self.tokens[root] = token
        from desktop_store import crypt
        self.credential_dir.mkdir(parents=True, exist_ok=True)
        path = self.credential_path(root)
        data = crypt(json.dumps({"root": root, "token": token}).encode("utf-8"))
        from desktop_store import atomic_bytes
        atomic_bytes(path, data)
        return {"status": "authorized", "message": "已连接 Zotero；授权仅保存在本机。"}

    def credential_path(self, root):
        return self.credential_dir / (hashlib.sha256(root.encode("utf-8")).hexdigest() + ".bin")

    def load_token(self, root):
        token = self.tokens.get(root)
        if token:
            return token
        try:
            from desktop_store import crypt
            value = json.loads(crypt(self.credential_path(root).read_bytes(), decrypt=True).decode("utf-8"))
            if value.get("root") == root and isinstance(value.get("token"), str):
                self.tokens[root] = value["token"]
                return value["token"]
        except (OSError, ValueError):
            pass
        return None

    def export(self, payload):
        probe = self.probe()
        if probe["status"] != "ready":
            raise ExportError(probe["status"], probe.get("message", "Zotero 接口不可用。"))
        token = self.load_token(payload["root"])
        if not token:
            raise ExportError("needs_authorization", "请先点击连接 Zotero，并在 Zotero 中确认本项目。")
        try:
            return self.request("POST", "export", payload, token=token, timeout=60)
        except ExportError as error:
            if error.status == "needs_authorization":
                self.tokens.pop(payload["root"], None)
                self.credential_path(payload["root"]).unlink(missing_ok=True)
            raise


class NoteHTML(HTMLParser):
    """Restrict note HTML and convert images to explicit, validated placeholders."""
    allowed = set("p br div span h1 h2 h3 h4 h5 h6 strong em b i u s sub sup blockquote pre code ul ol li table thead tbody tr th td details summary a hr".split())
    def __init__(self, folder):
        super().__init__(convert_charrefs=True)
        self.folder, self.parts, self.images, self.warnings = folder, [], [], []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style", "iframe", "object"}:
            self.hidden += 1
            return
        if self.hidden:
            return
        if tag == "img":
            source = unquote(attrs.get("src", ""))
            if urlsplit(source).scheme or source.startswith(("/", "\\")):
                self.warnings.append("外部图片未导入：" + attrs.get("alt", "图片"))
                self.parts.append("<p>[外部图片未导入：" + html.escape(attrs.get("alt", "图片")) + "]</p>")
                return
            path = safe_path(self.folder, source)
            if not path.is_file() or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                raise WorkspaceError("笔记图片缺失或格式不支持：" + source)
            if path.stat().st_size > 8 * 1024 * 1024:
                raise WorkspaceError("笔记图片超过 8 MB：" + source)
            ident = "LNIMAGE" + str(len(self.images))
            self.images.append({"id": ident, "path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
            self.parts.append('<img data-literature-image="' + ident + '" alt="' + html.escape(attrs.get("alt", ""), quote=True) + '">')
            return
        if tag in self.allowed:
            extra = ""
            if tag == "a":
                href = attrs.get("href", "")
                scheme = urlsplit(href).scheme.lower()
                if scheme in {"https", "http", "zotero"} or href.startswith("#"):
                    extra = ' href="' + html.escape(href, quote=True) + '"'
                elif href and not scheme:
                    relative = unquote(href.split("#", 1)[0])
                    target = (self.folder / relative).resolve()
                    workspace = self.folder.parent.parent.resolve()
                    if target.is_relative_to(workspace) and ".tmp" not in target.relative_to(workspace).parts:
                        extra = ' href="' + html.escape(target.as_uri(), quote=True) + '"'
                    else:
                        self.warnings.append("项目外的本地链接未导入。")
            self.parts.append("<" + tag + extra + ">")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "iframe", "object"}:
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden and tag in self.allowed:
            self.parts.append("</" + tag + ">")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(html.escape(data))


def fallback_markdown(text):
    """Small dependency-free renderer; retains TeX verbatim and renders GFM tables."""
    def inline(value):
        tags = []
        def stash(match):
            tags.append(match[0])
            return "LNNATIVETAG" + str(len(tags) - 1) + "TOKEN"
        value = re.sub(r"</?[A-Za-z][^>]*>", stash, value)
        value = html.escape(value)
        value = re.sub(r'!\[([^\]]*)\]\(([^\s)]+)\)', r'<img alt="\1" src="\2">', value)
        value = re.sub(r'(?<!!)\[([^\]]+)\]\(([^\s)]+)\)', r'<a href="\2">\1</a>', value)
        value = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', value)
        value = re.sub(r'`([^`]+)`', r'<code>\1</code>', value)
        for i, tag in enumerate(tags):
            value = value.replace("LNNATIVETAG" + str(i) + "TOKEN", tag)
        return value
    parts, code, table = [], None, False
    for line in text.splitlines():
        if line.startswith("```"):
            if code is not None:
                parts.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
                code = None
            else:
                code = []
            continue
        if code is not None:
            code.append(line)
            continue
        if line.strip().startswith("|"):
            if re.fullmatch(r"[\s|:\-]+", line):
                continue
            if not table:
                parts.append("<table><tbody>")
                table = True
            parts.append("<tr>" + "".join("<td>" + inline(v.strip()) + "</td>" for v in line.strip().strip("|").split("|")) + "</tr>")
            continue
        if table:
            parts.append("</tbody></table>")
            table = False
        heading = re.match(r"^(#{1,6})\s+(.+)", line)
        if heading:
            level = str(len(heading[1]))
            parts.append("<h" + level + ">" + inline(heading[2]) + "</h" + level + ">")
        elif line.strip():
            parts.append("<p>" + inline(line) + "</p>")
    if table:
        parts.append("</tbody></table>")
    if code is not None:
        parts.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
    return "\n".join(parts)


def render_note(text, folder):
    # Protect TeX against CommonMark emphasis and escape processing. Zotero's
    # formula typesetting is left to real-machine acceptance; source stays exact.
    math = re.compile(r"\$\$[\s\S]*?\$\$|(?<!\\)\$(?!\$)[^\n]*?(?<!\\)\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)")
    formulas = []
    def preserve(match):
        formulas.append(match[0])
        return "LNMATHFORMULA" + str(len(formulas) - 1) + "TOKEN"
    protected = math.sub(preserve, text)
    try:
        from markdown_it import MarkdownIt
        renderer = MarkdownIt("commonmark", {"html": True}).enable("table")
        rendered = renderer.render(protected)
        warnings = []
    except ImportError:
        rendered = fallback_markdown(protected)
        warnings = ["使用基础 Markdown 排版；完整排版以本地 MD 为准。"]
    for index, formula in enumerate(formulas):
        rendered = rendered.replace("LNMATHFORMULA" + str(index) + "TOKEN", "<code>" + html.escape(formula) + "</code>")
    parser = NoteHTML(Path(folder))
    parser.feed(rendered)
    parser.close()
    if re.search(r"\$|\\\[|\\\(", text):
        warnings.append("公式保留原始 TeX；Zotero 原生笔记的公式显示需实机核对。")
    return {"html": "".join(parser.parts), "images": parser.images, "warnings": warnings + parser.warnings}


def export_notes(root, pid, client=None, allow_authorize=False, native=True, md=True):
    """Returns a paper.json state patch; caller persists it under its workspace lock.

    No scientific status is changed. A failed operation is safe to retry. The
    bridge scans only project-owned children and preserves edited native notes.
    """
    client = client or LocalZoteroAPI()
    state = {"status": "pending", "attempted_at": now()}
    result = {"status": "pending", "state": state, "warnings": [], "md": "pending", "native": "pending"}
    try:
        ws = Workspace(Path(root))
        meta = ws.paper(pid)
        scope = meta.get("zotero_library_type")
        parent = meta.get("zotero_item_key")
        if scope not in {"user", "group"} or not re.fullmatch(r"[A-Z0-9]{8}", parent or ""):
            raise ExportError("needs_link", "请先关联 Zotero 的论文父条目。")
        if scope == "group" and not str(meta.get("zotero_library_id", "")).isdecimal():
            raise ExportError("needs_link", "群组书库身份不完整。")
        folder = safe_path(ws.root, "20_papers/" + pid)
        note = safe_path(folder, meta.get("note_path", "close-reading.md"))
        if note.name != "close-reading.md" or note.parent != folder:
            raise WorkspaceError("只能关联当前论文的正式 close-reading.md。")
        raw = note.read_bytes()
        if len(raw) > 2 * 1024 * 1024:
            raise WorkspaceError("笔记超过 2 MB。")
        rendered = render_note(raw.decode("utf-8-sig"), folder) if native else {"html": "", "images": [], "warnings": []}
        result["warnings"] = rendered["warnings"]
        root_text = str(ws.root.resolve())
        if allow_authorize:
            client.authorize(root_text)
        previous = meta.get("zotero_note_export") or {}
        response = client.export({"root": root_text, "paper_id": pid, "parent_key": parent,
            "library_type": scope, "library_id": meta.get("zotero_library_id"),
            "note_path": str(note), "source_hash": hashlib.sha256(raw).hexdigest(),
            "render_hash": hashlib.sha256(json.dumps([rendered["html"], rendered["images"]], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
            "html": rendered["html"], "images": rendered["images"], "md": bool(md), "native": bool(native),
            "expected_native_hash": previous.get("native_hash"), "expected_server_id": previous.get("server_id")})
        for key in ("md", "native", "md_key", "native_key", "native_hash", "server_id", "status", "message"):
            if key in response:
                result[key] = response[key]
                state[key] = response[key]
        result["status"] = state["status"] = response.get("status", "synced")
        if result["status"] == "synced" and any("未导入" in warning for warning in result["warnings"]):
            result["status"] = state["status"] = "partial"
        state.update({"source_hash": hashlib.sha256(raw).hexdigest(), "parent_key": parent,
                      "library_type": scope, "library_id": meta.get("zotero_library_id"), "warnings": result["warnings"]})
        if result["status"] in {"synced", "partial"}:
            state["exported_at"] = now()
    except ExportError as error:
        result["status"] = state["status"] = error.status
        result["message"] = state["message"] = str(error)
    except (OSError, ValueError, WorkspaceError) as error:
        result["status"] = state["status"] = "failed"
        result["message"] = state["message"] = str(error)
    return result
