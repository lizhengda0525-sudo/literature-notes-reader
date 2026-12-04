/* Local-only bridge. Scope is granted per project; only token hashes persist. */
var Zotero;
var Cc = globalThis.Cc || Components.classes;
var Ci = globalThis.Ci || Components.interfaces;
var grants = new Map();
var grantPreference = "extensions.literatureNotes.workspaceGrants";
var queue = Promise.resolve();
var names = [];
var Services = globalThis.Services || ChromeUtils.importESModule("resource://gre/modules/Services.sys.mjs").Services;

function hash(text) {
    let bytes = new TextEncoder().encode(text);
    let digest = Cc["@mozilla.org/security/hash;1"].createInstance(Ci.nsICryptoHash);
    digest.init(digest.SHA256); digest.update(bytes, bytes.length);
    return Array.from(digest.finish(false), c => c.charCodeAt(0).toString(16).padStart(2, "0")).join("");
}

function fileHash(path) {
    let stream = Cc["@mozilla.org/network/file-input-stream;1"].createInstance(Ci.nsIFileInputStream);
    stream.init(path, 0x01, 0, 0);
    try {
        let digest = Cc["@mozilla.org/security/hash;1"].createInstance(Ci.nsICryptoHash);
        digest.init(digest.SHA256); digest.updateFromStream(stream, 0xffffffff);
        return Array.from(digest.finish(false), c => c.charCodeAt(0).toString(16).padStart(2, "0")).join("");
    } finally { stream.close(); }
}

function fail(message, code = 400) {
    let error = new Error(message);
    error.code = code;
    throw error;
}

function file(path) {
    let f = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
    f.initWithPath(path);
    f.normalize();
    return f;
}

function inside(root, path) {
    let base = file(root), target = file(path);
    if (!base.contains(target, true)) fail("Path is outside authorized workspace");
    // Refuse symlinks/junctions in every existing component, including the root.
    for (let current = target; current; current = current.parent) {
        if (current.isSymlink()) fail("Linked paths are not allowed");
        if (current.equals(base)) break;
    }
    return target;
}

async function serverID() {
    // A durable database identity, independent of a plugin session.
    let key = "extensions.literatureNotes.bridgeID";
    let value = Zotero.Prefs.get(key, true);
    if (!value) {
        value = Services.uuid.generateUUID().toString();
        Zotero.Prefs.set(key, value, true);
    }
    return value + ":" + hash(String(Zotero.DataDirectory?.dir || "default")).slice(0, 20);
}

function own(item, marker) {
    return item.getTags().some(t => t.tag === marker);
}

async function exportNote(data) {
    let root = file(data.root);
    if (!/^P\d{4,}$/.test(data.paper_id) || !/^[A-Z0-9]{8}$/.test(data.parent_key)) fail("Invalid paper identity");
    let folder = root.clone(); folder.append("20_papers"); folder.append(data.paper_id);
    let expected = folder.clone(); expected.append("close-reading.md");
    let metadataFile = folder.clone(); metadataFile.append("paper.json");
    inside(root.path, metadataFile.path);
    let meta = JSON.parse(await Zotero.File.getContentsAsync(metadataFile));
    if (meta.paper_id !== data.paper_id || meta.note_path !== "close-reading.md" ||
        meta.zotero_item_key !== data.parent_key || meta.zotero_library_type !== data.library_type ||
        (data.library_type === "group" && String(meta.zotero_library_id) !== String(data.library_id))) {
        fail("Project association changed during export", 409);
    }
    let noteFile = inside(root.path, data.note_path);
    if (!expected.equals(noteFile) || !noteFile.exists() || noteFile.fileSize > 2097152) fail("Invalid note file");
    if (fileHash(noteFile) !== data.source_hash) fail("Markdown changed during export", 409);
    let sid = await serverID();
    if (data.expected_server_id && data.expected_server_id !== sid) fail("Zotero profile changed", 409);
    let libraryID = data.library_type === "user" ? Zotero.Libraries.userLibraryID :
        data.library_type === "group" ? Zotero.Groups.getLibraryIDFromGroupID(Number(data.library_id)) : null;
    if (!libraryID) fail("Unknown library");
    let parent = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, data.parent_key);
    if (!parent || !parent.isRegularItem() || parent.deleted) fail("Link a bibliographic parent item first", 409);
    let library = Zotero.Libraries.get(libraryID);
    if (!library.editable) fail("Library is read only", 403);
    let marker = "literature-notes:" + hash(root.path).slice(0, 20) + ":" + data.paper_id;
    await parent.loadDataType("childItems");
    let children = await Zotero.Items.getAsync([...parent.getNotes(), ...parent.getAttachments()]);
    for (let child of children) {
        await child.loadDataType("tags");
        if (child.isNote()) {
            await child.loadDataType("note");
            await child.loadDataType("childItems");
        } else if (child.isAttachment()) await child.loadDataType("itemData");
    }
    let ownedNotes = children.filter(x => x.isNote() && own(x, marker));
    let ownedMD = children.filter(x => x.isAttachment() && own(x, marker + ":md"));
    // Recover a prior linkFromFile interrupted before its ownership tag saved.
    // The exact same local MD can be reused without editing the user's attachment.
    if (!ownedMD.length && data.library_type === "user") {
        for (let child of children) {
            if (child.isAttachment() && child.attachmentLinkMode === Zotero.Attachments.LINK_MODE_LINKED_FILE) {
                let existingPath = await child.getFilePathAsync();
                if (existingPath && file(existingPath).equals(noteFile)) ownedMD.push(child);
            }
        }
    }
    if (ownedNotes.length > 1 || ownedMD.length > 1) fail("Duplicate managed children require review", 409);
    let native = ownedNotes[0], md = ownedMD[0];
    // Validate conflicts before creating any new attachment.
    if (native && data.native) {
        let previous = native.getNote();
        let stored = native.getTags().find(t => t.tag.startsWith(marker + ":hash:"));
        // Server ownership baseline survives a lost response; a stale client
        // baseline must not turn a successful write into a permanent conflict.
        let expectedHash = stored ? stored.tag.slice((marker + ":hash:").length) : data.expected_native_hash;
        if (!expectedHash || hash(previous) !== expectedHash) fail("Native note was edited; preserved", 409);
    }
    if (md && (md.attachmentLinkMode !== Zotero.Attachments.LINK_MODE_LINKED_FILE ||
               !file(await md.getFilePathAsync()).equals(noteFile))) fail("Managed MD attachment was changed", 409);
    if (typeof data.html !== "string" || data.html.length > 6291456 || !Array.isArray(data.images) || data.images.length > 1000) fail("Invalid note payload");
    // Never fetch URLs: all images come from this paper's local directory.
    for (let image of data.images) {
        let imageFile = inside(folder.path, image.path);
        if (!/^LNIMAGE\d+$/.test(image.id) || !imageFile.exists() || imageFile.fileSize > 8388608 ||
            !/\.(png|jpe?g|webp)$/i.test(imageFile.leafName)) fail("Invalid image");
    }
    let out = {status: "synced", md: data.md ? "pending" : "disabled", native: data.native ? "pending" : "disabled", server_id: sid};
    if (data.md && data.library_type === "group") {
        out.md = "unsupported_group";
        out.status = "partial";
        out.message = "群组书库不支持本地链接附件；原生笔记可独立导出。";
    } else if (data.md) {
        if (!md) {
            md = await Zotero.Attachments.linkFromFile({file: noteFile, parentItemID: parent.id,
                title: data.paper_id + " · 精读 Markdown"});
            md.addTag(marker + ":md"); await md.saveTx();
        }
        out.md = "linked"; out.md_key = md.key;
    }
    if (data.native) {
        let footer = '<p>本笔记由本地 close-reading.md 单向更新；个人修改请写入本地正式笔记。</p>';
        let sourceTag = marker + ":source:" + data.render_hash;
        if (native && own(native, sourceTag)) {
            out.native = "unchanged";
        } else {
            if (!native) {
                native = new Zotero.Item("note");
                native.libraryID = libraryID; native.parentID = parent.id;
                native.addTag(marker); native.setNote(footer);
                native.addTag(marker + ":hash:" + hash(native.getNote())); await native.saveTx();
            }
            let contents = data.html;
            let images = [];
            await native.loadDataType("childItems");
            // Reuse embedded images by file digest to keep retries idempotent.
            for (let image of data.images) {
                let imageFile = inside(folder.path, image.path);
                let actualHash = fileHash(imageFile);
                if (actualHash !== image.sha256) fail("Image changed during export", 409);
                let imageMarker = marker + ":image:" + actualHash;
                let attachments = await Zotero.Items.getAsync(native.getAttachments());
                for (let attachment of attachments) await attachment.loadDataType("tags");
                let attachment = attachments.find(a => own(a, imageMarker));
                if (!attachment) {
                    if (!Zotero.Attachments.importEmbeddedImage) fail("Embedded image import unavailable", 501);
                    attachment = await Zotero.Attachments.importEmbeddedImage({
                        blob: await File.createFromFileName(imageFile.path), parentItemID: native.id});
                    attachment.addTag(imageMarker); await attachment.saveTx();
                }
                images.push(attachment.key);
                contents = contents.replace('data-literature-image="' + image.id + '"',
                    'data-attachment-key="' + attachment.key + '"');
            }
            contents = '<div data-schema-version="9">' + footer + contents + '</div>';
            native.setNote(contents);
            let tags = native.getTags().filter(t => !t.tag.startsWith(marker + ":hash:") && !t.tag.startsWith(marker + ":source:"));
            native.setTags(tags); native.addTag(sourceTag);
            native.addTag(marker + ":hash:" + hash(native.getNote()));
            await native.saveTx();
            out.native = "exported";
        }
        out.native_key = native.key;
        out.native_hash = hash(native.getNote());
    }
    return out;
}

function endpoint(name, methods, action) {
    let path = "/literature-notes/" + name;
    let Endpoint = function() {};
    Endpoint.prototype = {
        supportedMethods: methods,
        supportedDataTypes: ["application/json"],
        permitBookmarklet: false,
        async init(options) {
            let headers = options.headers || {};
            let getHeader = name => Object.entries(headers).find(([k]) => k.toLowerCase() === name)?.[1];
            // Native HTTP client only: no browser origins, no permissive CORS.
            if (getHeader("origin") || getHeader("x-literature-client") !== "1") return [403, "application/json", '{}'];
            try {
                let data = options.data || {};
                if (name === "export" && grants.get(hash(getHeader("x-literature-token") || "")) !== data.root) fail("Authorization expired", 401);
                let result;
                if (name === "export") {
                    let job = queue.then(() => action(data));
                    queue = job.catch(() => {}); result = await job;
                } else result = await action(data);
                return [200, "application/json", JSON.stringify(result), {logFilter: () => "[Literature bridge response redacted]"}];
            } catch (error) {
                Zotero.logError(error);
                return [error.code || 500, "application/json", JSON.stringify({message: "操作未完成，原笔记保留。"})];
            }
        }
    };
    Zotero.Server.Endpoints[path] = Endpoint;
    names.push(path);
}

async function startup() {
    if (typeof File === "undefined" || typeof TextEncoder === "undefined") ChromeUtils.importGlobalProperties(["File", "TextEncoder"]);
    Zotero = Components.classes["@zotero.org/Zotero;1"].getService(Components.interfaces.nsISupports).wrappedJSObject;
    await Zotero.initializationPromise;
    try { grants = new Map(JSON.parse(Zotero.Prefs.get(grantPreference, true) || "[]")); } catch (_) { grants = new Map(); }
    endpoint("status", ["GET"], async () => ({protocol: 1, version: "1.0.0", zotero_version: Zotero.version, server_id: await serverID()}));
    endpoint("authorize", ["POST"], async data => {
        let root = file(data.root);
        let config = root.clone(); config.append("90_system"); config.append("workspace.json");
        if (!config.exists() || root.path !== data.root) fail("Invalid workspace");
        let ok = Services.prompt.confirm(Zotero.getMainWindow(), "连接精读笔记库", "允许此本地项目创建 Markdown 链接附件并更新本项目生成的原生笔记？\n\n" + root.path + "\n\n不会覆盖其他笔记。授权保存在本机，可通过卸载本插件撤销。");
        if (!ok) fail("User declined", 403);
        let token = Services.uuid.generateUUID().toString() + Services.uuid.generateUUID().toString();
        for (let [old, path] of grants) if (path === root.path) grants.delete(old);
        grants.set(hash(token), root.path);
        Zotero.Prefs.set(grantPreference, JSON.stringify([...grants]), true);
        return {token};
    });
    // Attachment imports and saveTx own their transactions. Do not wrap them in
    // another transaction: nested executeTransaction waits on the outer lock.
    endpoint("export", ["POST"], exportNote);
}

function shutdown() {
    for (let name of names) delete Zotero.Server.Endpoints[name];
    grants.clear(); names = [];
}
function install() {}
function uninstall() {
    if (Zotero) Zotero.Prefs.clear(grantPreference, true);
}
