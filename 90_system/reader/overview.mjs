const labels = {
  reading: {queued: "待阅读", skimmed: "已筛读", deep_read: "已精读", skipped: "已跳过", not_registered: "未登记", candidate: "候选"},
  publication: {published: "正式发表", accepted: "已录用", accepted_pending: "已录用，待论文集", accepted_pending_proceedings: "已录用，待论文集", unverified: "待核", unknown: "待核", pending: "待核", lead: "待核线索"},
  bibliography: {registered: "已登记", source_checked: "日志记为已抽查", needs_recheck: "登记前需复核", verified: "已核对书目", spot_checked: "已抽查", checked: "已核对书目", partially_verified: "部分核对", unverified: "待核书目", pending: "待核书目", unknown: "待核书目"},
  verification: {reviewed: "用户已核对", partial: "用户部分核对", unreviewed: "用户待核对"},
  fulltext: {available: "已有全文", local: "已有全文", archived: "已有全文", pending: "待获取全文", missing: "本地全文缺失", unavailable: "未取得全文", not_obtained: "未取得全文", not_acquired: "未取得全文", unknown: "全文待查"},
  priority: {high: "优先", medium: "普通", low: "暂缓", unset: "未安排"},
  sync: {linked: "已关联", synced: "已更新", exported: "已导出", success: "已完成", pending: "待处理", pending_binding: "待关联论文", pending_authorization: "待授权", authorization_required: "待授权", offline: "Zotero 未连接", unsupported: "当前版本不支持", conflict: "有修改冲突", failed: "未完成", error: "未完成", not_linked: "尚未关联", not_exported: "尚未导出", not_configured: "尚未启用", needs_link: "待关联论文", needs_authorization: "待授权", unavailable: "Zotero 当前不可用", bridge_required: "需要本地连接组件", denied: "写入未获授权", partial: "部分完成", validation_failed: "笔记检查未通过", stale: "需要重新核对关联", busy: "正在处理", ready: "可以连接", authorized: "已获写入授权"},
  category: {A: "动态因果图", B: "Granger", C: "非平稳与理论", D: "评测与验证", E: "脑网络应用"}
};

export function overviewLabel(kind, value) {
  return labels[kind]?.[value] || (value ? String(value) : "待确认");
}

function list(value) { return Array.isArray(value) ? value : value ? [value] : []; }
function text(value) {
  if (value == null) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function supplementalLeadInfo(lead) {
  const missing = [];
  if (!lead.year) missing.push("年份");
  if (!list(lead.authors).length) missing.push("作者");
  if (!lead.venue) missing.push("会议或期刊");
  if (!lead.source_url) missing.push("官方入口");
  if (!lead.publication_status || lead.publication_status === "unverified") missing.push("正式出版信息");
  return {title: lead.title || "题名待补", missing,
    description: missing.length ? "待补查：" + missing.join("、") : "出版与书目信息仍需逐条核对。"};
}

export function filterOverview(rows, filters = {}) {
  const query = (filters.query || "").trim().toLocaleLowerCase();
  const shown = rows.filter(row => {
    if (filters.registration === "registered" && !row.paper_id) return false;
    if (filters.registration === "candidate" && row.paper_id) return false;
    for (const field of ["venue", "year", "reading_status", "publication_status", "bibliography_status", "fulltext_status", "priority"]) {
      if (filters[field] && String(row[field] ?? "") !== String(filters[field])) return false;
    }
    if (filters.category && !list(row.categories).includes(filters.category)) return false;
    if (query && ![row.id, row.title, ...list(row.authors), row.venue, row.relevance,
      ...list(row.tags), ...list(row.categories).map(value => overviewLabel("category", value))]
      .map(text).join("\n").toLocaleLowerCase().includes(query)) return false;
    return true;
  });
  const titleOrder = (a, b) => text(a.title).localeCompare(text(b.title), "zh-CN") || text(a.id).localeCompare(text(b.id));
  const priority = {high: 0, medium: 1, low: 2};
  return shown.sort((a, b) => {
    if (filters.sort === "title") return titleOrder(a, b);
    if (filters.sort === "year") return (Number(b.year) || 0) - (Number(a.year) || 0) || titleOrder(a, b);
    return (priority[a.priority] ?? 3) - (priority[b.priority] ?? 3)
      || (Number(b.year) || 0) - (Number(a.year) || 0) || titleOrder(a, b);
  });
}

function webUrl(value) {
  try { const url = new URL(value); return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password; }
  catch { return false; }
}

export function initOverview(app) {
  const element = (tag, content, className) => {
    const result = document.createElement(tag);
    if (content != null) result.textContent = content;
    if (className) result.className = className;
    return result;
  };
  const button = (content, action, className) => {
    const result = element("button", content, className);
    result.type = "button";
    result.addEventListener("click", action);
    return result;
  };
  const dialog = element("dialog", null, "overview-dialog");
  dialog.id = "overview-dialog";
  dialog.setAttribute("aria-labelledby", "overview-title");
  const heading = element("header", null, "overview-heading");
  const headingText = element("div");
  const title = element("h2", "文献总览");
  title.id = "overview-title";
  headingText.append(title, element("p", "候选论文与已登记论文，统一查看和安排阅读。"));
  heading.append(headingText, button("关闭", () => close()));
  const counts = element("div", null, "overview-counts");
  const tools = element("div", null, "overview-tools");
  const search = element("input");
  search.type = "search";
  search.placeholder = "搜索题名、作者、方法、与课题的关系…";
  search.setAttribute("aria-label", "搜索文献总览");
  search.className = "overview-search";
  const controls = {query: search};
  const selects = element("div", null, "overview-filters");
  const fields = [
    ["registration", "登记情况"], ["venue", "会议或期刊"], ["year", "年份"], ["category", "研究分类"],
    ["reading_status", "阅读进度"], ["publication_status", "出版状态"],
    ["bibliography_status", "书目核对"], ["fulltext_status", "全文情况"], ["priority", "优先级"]
  ];
  for (const [field, caption] of fields) {
    const wrapper = element("label", caption);
    const select = element("select");
    select.setAttribute("aria-label", caption);
    wrapper.append(select); selects.append(wrapper); controls[field] = select;
    select.addEventListener("change", render);
  }
  const sortLabel = element("label", "排序");
  const sort = element("select");
  sort.setAttribute("aria-label", "总览排序");
  for (const [value, caption] of [["priority", "优先级，再按年份"], ["year", "年份，从新到旧"], ["title", "论文题名"]]) {
    const option = element("option", caption); option.value = value; sort.append(option);
  }
  sort.addEventListener("change", render); controls.sort = sort; sortLabel.append(sort);
  const actions = element("div", null, "overview-actions");
  const reload = button("刷新", () => refresh());
  const reset = button("清除筛选", () => {
    for (const [key, input] of Object.entries(controls)) input.value = key === "sort" ? "priority" : "";
    render(); search.focus();
  });
  actions.append(sortLabel, reset, reload);
  tools.append(search, selects, actions);
  const feedback = element("p", "", "overview-feedback");
  feedback.setAttribute("role", "status");
  const warnings = element("div", null, "overview-warnings");
  const body = element("div", null, "overview-body");
  const tableWrap = element("div", null, "overview-table-wrap");
  tableWrap.tabIndex = 0;
  tableWrap.setAttribute("aria-label", "文献表格，可横向滚动");
  const table = element("table", null, "overview-table");
  const caption = element("caption", "文献总览");
  caption.className = "overview-sr-only";
  const thead = element("thead");
  const headRow = element("tr");
  for (const label of ["论文", "年份 / 来源", "研究分类", "出版 / 书目", "阅读 / 全文", "优先级", "入口"]) {
    const th = element("th", label); th.scope = "col"; headRow.append(th);
  }
  thead.append(headRow);
  const tbody = element("tbody");
  table.append(caption, thead, tbody); tableWrap.append(table);
  const details = element("section", null, "overview-details");
  details.hidden = true;
  details.setAttribute("aria-label", "所选论文详细信息");
  body.append(tableWrap, details);
  dialog.append(heading, counts, tools, feedback, warnings, body);
  document.body.append(dialog);
  search.addEventListener("input", render);
  let rows = [], selected = null, revision = 0, loadedProject = null, candidateHash = null, busy = false, opener = null;
  const project = () => app.getProject?.() || app.state?.project || null;
  const report = error => { feedback.textContent = error?.message || String(error); app.notice?.(error); };
  const values = field => [...new Set(rows.flatMap(row => field === "category" ? list(row.categories) : [row[field]])
    .filter(value => value != null && value !== "").map(String))];
  const optionLabel = (field, value) => {
    const kind = {reading_status: "reading", publication_status: "publication", bibliography_status: "bibliography", fulltext_status: "fulltext", priority: "priority", category: "category"}[field];
    return kind ? overviewLabel(kind, value) : value;
  };
  function populate() {
    for (const [field, caption] of fields) {
      const select = controls[field], before = select.value;
      const options = field === "registration" ? [["registered", "已登记"], ["candidate", "候选论文"]]
        : values(field).sort((a, b) => field === "year" ? Number(b) - Number(a) : a.localeCompare(b, "zh-CN"))
          .map(value => [value, optionLabel(field, value)]);
      const all = element("option", "全部" + caption); all.value = "";
      select.replaceChildren(all, ...options.map(([value, label]) => {
        const option = element("option", label); option.value = value; return option;
      }));
      if (options.some(([value]) => value === before)) select.value = before;
    }
  }
  function badge(content) { return element("span", content, "overview-badge"); }
  async function openSource(row) {
    try { await app.api("open_link", row.source_url); } catch (error) { report(error); }
  }
  async function openPaper(row) {
    if (!row.paper_id || busy || loadedProject !== project()) return;
    try {
      const result = await app.selectPaper?.(row.paper_id);
      if (result !== false) close();
    } catch (error) { report(error); }
  }
  function entryButtons(row) {
    const cell = element("div", null, "overview-entry-buttons");
    if (row.paper_id) cell.append(button("精读笔记", () => openPaper(row)));
    if (webUrl(row.source_url)) cell.append(button("官方入口 ↗", () => openSource(row)));
    if (!cell.childElementCount) cell.append(element("span", "待补入口", "overview-muted"));
    return cell;
  }
  function drawDetails(row, moveFocus = false) {
    selected = row.id;
    details.hidden = false;
    body.classList.add("has-overview-detail");
    const top = element("div", null, "overview-detail-top");
    top.append(element("strong", row.id), button("收起详情", () => {
      details.hidden = true; body.classList.remove("has-overview-detail"); selected = null; render();
    }));
    const h3 = element("h3", row.title || "未填写题名");
    h3.tabIndex = -1;
    const description = element("dl");
    const zotero = row.zotero || {};
    const zoteroText = typeof zotero === "string" ? zotero : zotero.item_key || zotero.linked || zotero.item ? "已关联论文条目" : "尚未关联";
    const content = [
      ["作者", list(row.authors).join("；") || "待补"], ["年份与来源", [row.year, row.venue].filter(Boolean).join(" · ") || "待核"],
      ["与课题的关系", row.relevance || "尚未筛读，关系待确认"],
      ["研究分类", list(row.categories).map(value => overviewLabel("category", value)).join(" · ") || "待分类"],
      ["出版状态", overviewLabel("publication", row.publication_status)],
      ["书目核对", overviewLabel("bibliography", row.bibliography_status)],
      ["阅读进度", row.paper_id ? overviewLabel("reading", row.reading_status) : "候选，尚未登记"],
      ["人工核对", overviewLabel("verification", row.verification_status || "unreviewed")],
      ["全文情况", overviewLabel("fulltext", row.fulltext_status)], ["Zotero", zoteroText],
      ["MD 附件", overviewLabel("sync", zotero.md_status)],
      ["Zotero 原生笔记", overviewLabel("sync", zotero.native_status)],
      ["检索出处", list(row.provenance).map(value => typeof value === "object" && value
        ? [value.file, value.section, value.source_row ? "原记录：" + value.source_row : ""].filter(Boolean).join(" · ")
        : text(value)).join("\n") || "待补检索出处"]
    ];
    for (const [label, value] of content) description.append(element("dt", label), element("dd", text(value)));
    details.replaceChildren(top, h3, entryButtons(row), description);
    if (!row.paper_id) details.append(element("p", "这篇仍是候选论文。取得全文并登记后，才能进入正式精读笔记。", "overview-muted"));
    if (moveFocus) h3.focus({preventScroll: true});
  }
  function render() {
    const filters = Object.fromEntries(Object.entries(controls).map(([key, input]) => [key, input.value]));
    const shown = filterOverview(rows, filters);
    tbody.replaceChildren();
    for (const row of shown) {
      const tr = element("tr");
      tr.classList.toggle("overview-selected", selected === row.id);
      const main = element("td", null, "overview-paper");
      const link = button(row.title || "未填写题名", () => { selected = row.id; render(); details.querySelector("h3")?.focus({preventScroll:true}); }, "overview-title-button");
      link.setAttribute("aria-expanded", String(selected === row.id));
      main.append(element("small", [row.id, row.paper_id ? "已登记" : "候选"].join(" · ")), link,
        element("p", list(row.authors).join(" · ") || "作者待补", "overview-author"));
      if (row.relevance) main.append(element("p", row.relevance, "overview-relevance"));
      const origin = element("td"); origin.append(element("strong", text(row.year) || "待核"), element("p", row.venue || "来源待核"));
      const categories = element("td");
      categories.append(...(list(row.categories).length ? list(row.categories).map(value => badge(overviewLabel("category", value))) : [badge("待分类")]));
      const publication = element("td");
      publication.append(element("p", overviewLabel("publication", row.publication_status)), element("small", overviewLabel("bibliography", row.bibliography_status)));
      const reading = element("td");
      reading.append(element("p", row.paper_id ? overviewLabel("reading", row.reading_status) : "未登记"), element("small", overviewLabel("fulltext", row.fulltext_status)));
      const priority = element("td");
      if (row.candidate_id && !row.paper_id) {
        const select = element("select");
        select.setAttribute("aria-label", "安排优先级：" + row.title);
        for (const value of ["high", "medium", "low"]) {
          const option = element("option", overviewLabel("priority", value)); option.value = value; select.append(option);
        }
        if (!["high", "medium", "low"].includes(row.priority)) {
          const unknown = element("option", "未安排"); unknown.value = ""; unknown.disabled = true; select.prepend(unknown);
        }
        select.value = row.priority || ""; select.disabled = busy;
        select.addEventListener("change", async () => {
          if (loadedProject !== project() || busy) { select.value = row.priority || ""; return; }
          const nextPriority = select.value;
          busy = true; select.disabled = true;
          const savedProject = loadedProject;
          render();
          let failure = null;
          try {
            const result = await app.api("update_candidate", savedProject, row.candidate_id, {priority: nextPriority}, candidateHash);
            if (result?.ok === false) throw new Error(result.error || "优先级未能保存。");
            if (savedProject === project()) await refresh();
          } catch (error) { failure = error; }
          finally { busy = false; render(); if (failure) report(failure); }
        });
        priority.append(select);
      } else priority.append(badge(overviewLabel("priority", row.priority)));
      const entries = element("td"); entries.append(entryButtons(row));
      tr.append(main, origin, categories, publication, reading, priority, entries); tbody.append(tr);
    }
    if (!shown.length) {
      const tr = element("tr"), cell = element("td", rows.length ? "没有符合筛选条件的论文。可以清除筛选后重试。" : "当前项目还没有可显示的论文记录。");
      cell.colSpan = 7; cell.className = "overview-empty"; tr.append(cell); tbody.append(tr);
    }
    if (!busy) feedback.textContent = rows.length
      ? "显示 " + shown.length + " / " + rows.length + " 篇。点击题名查看核对情况与来源。"
      : "当前项目还没有候选或已登记论文。";
    if (selected) {
      const row = rows.find(value => value.id === selected);
      if (row) drawDetails(row); else { selected = null; details.hidden = true; body.classList.remove("has-overview-detail"); }
    }
  }
  async function refresh() {
    const current = project(), ticket = ++revision;
    if (!current) { report("请先打开一个文献项目。"); return false; }
    reload.disabled = true; feedback.textContent = "正在读取文献记录…";
    try {
      const result = await app.api("get_overview", current);
      if (ticket !== revision || current !== project() || !dialog.open) return false;
      if (result?.ok === false) throw new Error(result.error || "文献记录暂时无法读取。");
      loadedProject = current;
      candidateHash = result.candidate_hash || null;
      rows = Array.isArray(result.rows) ? result.rows : [];
      counts.replaceChildren();
      const registered = rows.filter(row => row.paper_id).length;
      const entries = [[rows.length, "全部论文"], [registered, "已登记"], [rows.length - registered, "候选"],
        [rows.filter(row => row.reading_status === "deep_read" && row.paper_id).length, "已精读"]];
      for (const [number, caption] of entries) {
        const item = element("div"); item.append(element("strong", String(number)), element("span", caption)); counts.append(item);
      }
      warnings.replaceChildren();
      const issues = [...list(result.warnings), ...list(result.errors)];
      if (issues.length) {
        const summary = element("details"), listNode = element("ul");
        summary.append(element("summary", "有 " + issues.length + " 项记录需要补查"));
        listNode.append(...issues.map(issue => element("li", text(issue)))); summary.append(listNode); warnings.append(summary);
      }
      const leads = Array.isArray(result.supplemental_leads) ? result.supplemental_leads : [];
      if (leads.length) {
        const section = element("details", null, "overview-supplemental");
        section.append(element("summary", "补查线索（" + leads.length + "）"));
        const leadList = element("ul");
        for (const lead of leads) {
          const info = supplementalLeadInfo(lead), item = element("li");
          item.append(element("strong", info.title), element("p", info.description));
          if (lead.venue) item.append(element("small", "检索记录标注来源：" + lead.venue));
          if (webUrl(lead.source_url)) item.append(button("查看入口 ↗", () => openSource(lead)));
          leadList.append(item);
        }
        section.append(leadList); warnings.append(section);
      }
      populate(); render();
      return true;
    } catch (error) { if (ticket === revision) report(error); return false; }
    finally { if (ticket === revision) reload.disabled = false; }
  }
  async function open() {
    if (!project()) { app.notice?.("请先打开一个文献项目。"); return false; }
    if (!dialog.open) { opener = document.activeElement; dialog.showModal(); }
    const success = await refresh();
    if (dialog.open) search.focus({preventScroll: true});
    return success;
  }
  function close() { if (dialog.open) dialog.close(); }
  dialog.addEventListener("close", () => { ++revision; reload.disabled = false; opener?.focus?.({preventScroll: true}); });
  return {open, close, refresh, projectChanged() {
    ++revision; loadedProject = null; candidateHash = null; rows = []; selected = null; busy = false;
    details.hidden = true; body.classList.remove("has-overview-detail"); close();
    for (const [key, input] of Object.entries(controls)) input.value = key === "sort" ? "priority" : "";
  }};
}
