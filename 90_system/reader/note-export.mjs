const labels = {
  synced:'已同步', success:'已同步', complete:'已同步', unchanged:'已是最新', linked:'已关联',
  pending:'待同步', pending_link:'待关联论文', unlinked:'待关联论文', awaiting_authorization:'待 Zotero 授权',
  authorization_required:'待 Zotero 授权', unauthorized:'待 Zotero 授权', offline:'Zotero 未连接',
  unsupported:'需要安装连接插件', partial:'部分完成', conflict:'笔记有修改冲突', failed:'同步未完成',
  error:'同步未完成', disabled:'自动同步已关闭', skipped:'尚未满足导出条件', not_ready:'尚未满足导出条件',
  pending_validation:'笔记检查未通过', pending_review:'尚未精读完成', pending_authorization:'待 Zotero 授权',
  needs_authorization:'待 Zotero 授权', needs_link:'待关联论文', unavailable:'Zotero 未连接',
  bridge_required:'需要安装连接插件', denied:'Zotero 未授权', validation_failed:'笔记检查未通过',
  stale:'笔记已变化，待更新', busy:'正在同步', ready:'连接正常', authorized:'已授权', not_exported:'尚未同步',
};
export function exportStatus(value) {
  if (!value) return '尚未同步';
  const status = typeof value === 'string' ? value : value.status;
  return labels[status] || status || '尚未同步';
}

export function initNoteExport({api,state,getProject,notice,isDirty}) {
  const node=(tag,text,className)=>{const item=document.createElement(tag);if(text)item.textContent=text;if(className)item.className=className;return item;};
  const launch=node('button','同步笔记到 Zotero');launch.id='note-export-open';launch.disabled=true;
  document.querySelector('.heading-actions').append(launch);
  const menu=node('button','Zotero 笔记同步…');menu.id='note-export-menu';
  document.querySelector('.workspace-dropdown').prepend(menu);
  const dialog=node('dialog',null,'note-export-dialog');dialog.setAttribute('aria-labelledby','note-export-title');
  const title=node('h2','Zotero 笔记同步');title.id='note-export-title';
  const subtitle=node('p'),description=node('p','本地 Markdown 是正式笔记。精读完成并通过检查后，可在同一 Zotero 论文下关联 MD，并更新原生阅读副本。');
  const feedback=node('p',null,'export-feedback');feedback.setAttribute('role','status');
  const details=node('dl'),warnings=node('ul',null,'export-warnings');
  const explanation=node('p','原生笔记为自动生成的阅读副本。若在 Zotero 中改过该副本，更新会保留冲突，避免覆盖你的修改。');
  const actions=node('div',null,'dialog-actions');
  const retry=node('button','检查连接'),authorize=node('button','授权并同步本篇'),sync=node('button','同步本篇'),batch=node('button','补同步已精读论文'),bridge=node('button','定位连接插件'),close=node('button','关闭');
  actions.append(retry,authorize,sync,batch,bridge,close);dialog.append(title,subtitle,description,feedback,details,warnings,explanation,actions);document.body.append(dialog);
  let context=null,busy=false,serial=0;
  const project=()=>getProject?.();
  function buttons(){for(const b of [retry,authorize,sync,batch,bridge])b.disabled=busy||!context?.project;sync.disabled||=!context?.pid;authorize.disabled||=!context?.pid;}
  function paint(data){
    details.replaceChildren();warnings.replaceChildren();
    const record=data.export||data.note_export||data.state||data;
    for(const [label,value]of [['自动同步',typeof data.enabled==='boolean'?(data.enabled?'开启':'关闭'):'按项目设置'],['本篇状态',exportStatus(record)],['MD 文件',exportStatus(record.md)],['原生笔记',exportStatus(record.native)],['最近同步',record.exported_at||record.synced_at||'尚无记录']]){
      details.append(node('dt',label),node('dd',value));
    }
    const messages=[...(data.issues||[]),...(data.errors||[]),...(data.warnings||[]),...(record===data?[]:record.warnings||[])];
    for(const message of [...new Set(messages.map(x=>typeof x==='string'?x:JSON.stringify(x)))])warnings.append(node('li',message));
    feedback.textContent=data.message||record.message||exportStatus(record);
  }
  async function run(action){
    if(busy||!context)return;const current=context,token=++serial;busy=true;buttons();feedback.textContent='正在处理…';
    try{const data=await action(current);if(token!==serial||context!==current)return;paint(data);}
    catch(error){if(context===current)feedback.textContent=error.message||String(error);}
    finally{busy=false;buttons();}
  }
  async function open(){
    if(!project())return;
    context={project:project(),pid:state.paper?.id};
    subtitle.textContent=state.paper?[state.paper.id,state.paper.title].join(' · '):'当前项目';
    dialog.showModal();buttons();
    await run(c=>api('get_note_export_status',c.project,c.pid||null));
  }
  launch.onclick=()=>open().catch(notice);menu.onclick=()=>open().catch(notice);
  close.onclick=()=>dialog.close();
  retry.onclick=()=>run(c=>api('probe_note_export',c.project));
  async function syncOne(allowAuthorize){
    if(!context?.pid||busy)return;
    if(isDirty?.()){feedback.textContent='请先保存当前 MD，再同步笔记。';return;}
    await run(c=>api('export_zotero_notes',c.project,c.pid,allowAuthorize));
  }
  sync.onclick=()=>syncOne(false).catch(notice);authorize.onclick=()=>syncOne(true).catch(notice);
  batch.onclick=()=>{if(isDirty?.()){feedback.textContent='请先保存当前 MD，再补同步。';return;}run(async c=>{
    const data=await api('export_completed_notes',c.project);
    const rows=data.results||[];
    return {...data,message:rows.length?'已处理 '+rows.length+' 篇；各篇状态见文献总览。':'当前没有已精读论文。',
      warnings:rows.map(row=>row.paper_id+'：'+exportStatus(row.result||row)).filter(Boolean)};
  });};
  bridge.onclick=()=>run(async c=>{await api('locate_zotero_bridge',c.project);return {message:'已定位插件。请在 Zotero 的插件管理器中选择安装文件，随后检查连接。'};});
  dialog.addEventListener('close',()=>{context=null;++serial;});
  return {
    projectChanged(){if(dialog.open)dialog.close();launch.disabled=!state.paper;menu.disabled=!project();},
    paperChanged(){launch.disabled=!state.paper;if(dialog.open&&context?.pid!==state.paper?.id)dialog.close();},
    open,
  };
}
