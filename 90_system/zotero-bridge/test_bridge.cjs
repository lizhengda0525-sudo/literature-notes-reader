/* Exercises the actual bootstrap code with in-memory Zotero API doubles. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const scratch = path.resolve(__dirname, '../../.tmp');
fs.mkdirSync(scratch, {recursive:true});
const root = fs.mkdtempSync(path.join(scratch, 'zotero-bridge-tests-'));
let items = [], nextID = 1, imports = 0, prompts = 0;
const prefs = new Map();
class LocalFile {
    constructor(p) { this.path = p; }
    initWithPath(p) { this.path = p; }
    normalize() { this.path = path.resolve(this.path); }
    contains(other) { return other.path.startsWith(this.path + path.sep); }
    clone() { return new LocalFile(this.path); }
    append(p) { this.path = path.join(this.path,p); }
    equals(other) { return this.path === other.path; }
    exists() { return fs.existsSync(this.path); }
    isSymlink() { return this.exists() && fs.lstatSync(this.path).isSymbolicLink(); }
    get fileSize() { return fs.statSync(this.path).size; }
    get leafName() { return path.basename(this.path); }
    get parent() { return path.dirname(this.path) === this.path ? null : new LocalFile(path.dirname(this.path)); }
}
class Item {
    constructor(type) { this.type=type; this.id=nextID++; this.key=('ITEM'+String(this.id).padStart(4,'0')); this.tags=[]; this.note=''; this.libraryID=1; this.loaded=new Set(['tags','note','childItems','itemData']); }
    require(kind) { if (!this.loaded.has(kind)) throw new Error('UnloadedDataException: '+kind); }
    isRegularItem() { return this.type === 'article'; }
    isAttachment() { return this.type === 'attachment'; }
    isNote() { return this.type === 'note'; }
    getTags() { this.require('tags'); return this.tags; }
    setTags(tags) { this.tags=tags; }
    addTag(tag) { this.tags.push({tag}); }
    getNotes() { this.require('childItems'); return items.filter(x=>x.parentID===this.id && x.isNote()).map(x=>x.id); }
    getAttachments() { this.require('childItems'); return items.filter(x=>x.parentID===this.id && x.isAttachment()).map(x=>x.id); }
    getNote() { this.require('note'); return this.note; }
    setNote(note) { this.note=note; }
    async saveTx() { if(!items.includes(this)) items.push(this); }
    async getFilePathAsync() { return this.path; }
    async loadDataType(kind) { this.loaded.add(kind); }
}
const Zotero = {
    initializationPromise:Promise.resolve(), version:'7.0.mock', Server:{Endpoints:{}},
    Prefs:{get:k=>prefs.get(k),set:(k,v)=>prefs.set(k,v),clear:k=>prefs.delete(k)},
    Libraries:{userLibraryID:1,get:()=>({editable:true})}, Groups:{getLibraryIDFromGroupID:()=>2},
    Items:{getAsync:async ids=>ids.map(id=>{let item=items.find(x=>x.id===id);item.loaded=new Set();return item;}),getByLibraryAndKeyAsync:async (id,key)=>{let item=items.find(x=>x.libraryID===id&&x.key===key);if(item)item.loaded=new Set();return item;}},
    Item, getMainWindow:()=>null, logError:()=>{}, DB:{executeTransaction:async fn=>fn()},
    File:{getContentsAsync:async file=>fs.readFileSync(file.path,'utf8')},
    Attachments:{LINK_MODE_LINKED_FILE:2,
        async linkFromFile({file,parentItemID}) { let item=new Item('attachment'); item.parentID=parentItemID; item.path=file.path; item.attachmentLinkMode=2; await item.saveTx(); return item; },
        async importEmbeddedImage({blob,parentItemID}) { imports++; let item=new Item('attachment'); item.parentID=parentItemID; await item.saveTx(); return item; }
    }
};
const Services={uuid:{generateUUID:()=>crypto.randomUUID()},prompt:{confirm:()=>{prompts++;return true;}}};
const Cc = new Proxy({}, {get:(_,name)=>({createInstance:()=>{
    if(name.includes('local;1')) return new LocalFile();
    if(name.includes('input-stream')) return {init(f){this.file=f;},close(){}};
    return {SHA256:1,init(){this.hash=crypto.createHash('sha256');},update(bytes){this.hash.update(Buffer.from(bytes));},updateFromStream(stream){this.hash.update(fs.readFileSync(stream.file.path));},finish(){return this.hash.digest('latin1');}};
}})});
const context = vm.createContext({console,Services,Cc,Ci:{},TextEncoder,File:{createFromFileName:async p=>({path:p})},
    Components:{classes:{'@zotero.org/Zotero;1':{getService:()=>({wrappedJSObject:Zotero})}},interfaces:{nsISupports:{}}}});
const digest = value=>crypto.createHash('sha256').update(value).digest('hex');
async function request(name,data,token,headers={}) {
    return Zotero.Server.Endpoints['/literature-notes/'+name].prototype.init({data,headers:{'X-Literature-Client':'1',...(token?{'X-Literature-Token':token}:{}),...headers}});
}
(async()=>{
    try {
        fs.mkdirSync(path.join(root,'90_system'),{recursive:true});
        fs.writeFileSync(path.join(root,'90_system/workspace.json'),'{}');
        const folder=path.join(root,'20_papers/P0001'); fs.mkdirSync(folder,{recursive:true});
        const notePath=path.join(folder,'close-reading.md'); fs.writeFileSync(notePath,'# Note');
        const imagePath=path.join(folder,'figure.png'); fs.writeFileSync(imagePath,'image');
        vm.runInContext(fs.readFileSync(path.join(__dirname,'bootstrap.js'),'utf8'),context);
        await context.startup();
        assert.equal((await request('status',{}))[0],200);
        assert.equal((await request('status',{},null,{Origin:'https://evil.example'}))[0],403);
        const auth=await request('authorize',{root}); const token=JSON.parse(auth[2]).token;
        assert.equal(prompts,1); assert.ok(token);
        const parent=new Item('article'); await parent.saveTx();
        const metadataPath=path.join(folder,'paper.json');
        const metadata={paper_id:'P0001',note_path:'close-reading.md',zotero_item_key:parent.key,zotero_library_type:'user',zotero_library_id:null};
        fs.writeFileSync(metadataPath,JSON.stringify(metadata));
        const payload={root,paper_id:'P0001',parent_key:parent.key,library_type:'user',note_path:notePath,
            source_hash:digest(fs.readFileSync(notePath)),render_hash:'render1',html:'<p>note<img data-literature-image="LNIMAGE0"></p>',
            images:[{id:'LNIMAGE0',path:imagePath,sha256:digest(fs.readFileSync(imagePath))}],md:true,native:true};
        assert.equal((await request('export',payload,'wrong'))[0],401);
        const first=await request('export',payload,token); assert.equal(first[0],200);
        const exported=JSON.parse(first[2]); assert.equal(exported.status,'synced'); assert.equal(imports,1);
        const count=items.length;
        const second=await request('export',payload,token); assert.equal(second[0],200); assert.equal(items.length,count); assert.equal(imports,1);
        // Image replaced at same path, Markdown unchanged: render hash changes.
        fs.writeFileSync(imagePath,'updated image');
        payload.images[0].sha256=digest(fs.readFileSync(imagePath)); payload.render_hash='render2';
        const updated=await request('export',{...payload,expected_native_hash:exported.native_hash},token);
        assert.equal(updated[0],200); assert.equal(imports,2);
        // Lost response leaves a stale client baseline: retry must recover.
        const recovered=await request('export',{...payload,expected_native_hash:exported.native_hash},token);
        assert.equal(recovered[0],200); assert.equal(imports,2);
        const native=items.find(x=>x.key===exported.native_key);
        native.note += '<p>user edit</p>';
        assert.equal((await request('export',payload,token))[0],409);
        native.note=native.note.replace('<p>user edit</p>','');
        assert.equal((await request('export',{...payload,expected_server_id:'other-profile'},token))[0],409);
        assert.equal((await request('export',{...payload,note_path:path.join(root,'90_system/workspace.json')},token))[0],400);
        assert.equal((await request('export',{...payload,source_hash:'stale'},token))[0],409);
        fs.writeFileSync(metadataPath,JSON.stringify({...metadata,zotero_item_key:'OTHER001'}));
        assert.equal((await request('export',payload,token))[0],409);
        const group=new Item('article'); group.libraryID=2; await group.saveTx();
        fs.writeFileSync(metadataPath,JSON.stringify({...metadata,zotero_item_key:group.key,zotero_library_type:'group',zotero_library_id:42}));
        const partial=JSON.parse((await request('export',{...payload,parent_key:group.key,library_type:'group',library_id:42},token))[2]);
        assert.equal(partial.md,'unsupported_group'); assert.equal(partial.status,'partial');
        fs.writeFileSync(metadataPath,JSON.stringify(metadata));
        context.shutdown(); await context.startup();
        assert.equal((await request('export',payload,token))[0],200); // hashed grant persists across restart
        assert.equal(prompts,1);
        context.shutdown(); context.uninstall();
        assert.ok(!prefs.has('extensions.literatureNotes.workspaceGrants'));
        console.log('Bridge behavior: authorization, scope, repeat export, embedded image reuse, user conflict, profile conflict, group partial, restart and revoke passed.');
    } finally { fs.rmSync(root,{recursive:true,force:true}); }
})().catch(error=>{console.error(error);process.exitCode=1;});
