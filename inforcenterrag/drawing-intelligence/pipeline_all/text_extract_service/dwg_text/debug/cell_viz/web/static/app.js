/* DWG cell viz front-end — panzoom aligned with 8090 */

const state = {
  files: [],
  currentJobId: null,
  result: null,
  currentView: "overlay_cells",
  pageIndex: 0,
  pollTimer: null,
  batchId: null,
  batchJobs: [],
  batchIndex: 0,
  overlayItems: [],
  selectedId: null,
  focusFill: 0.55,
  gatewayJobs: [],
  selectedGatewayId: null,
  preferLayoutView: false,
};

const panzoom = {
  scale: 1,
  tx: 0,
  ty: 0,
  naturalW: 0,
  naturalH: 0,
  dragging: false,
  startX: 0,
  startY: 0,
  origTx: 0,
  origTy: 0,
};

const $ = (id) => document.getElementById(id);

async function api(path, opts = {}) {
  const resp = await fetch(path, opts);
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    const detail = data?.detail || data?.error || text || resp.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

function fileUrl(absPath) {
  if (!absPath) return "";
  return `/api/files?path=${encodeURIComponent(absPath)}`;
}

function setStatus(text, kind = "info") {
  const el = $("job-status");
  el.textContent = text;
  el.className = "job-status";
  if (kind === "done") el.style.background = "#d1fae5";
  else if (kind === "failed") el.style.background = "#fee2e2";
  else el.style.background = "";
}

function showWorkspace(show) {
  $("workspace").classList.toggle("hidden", !show);
  $("upload-section").classList.toggle("hidden", show);
}

function stopPoll() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function stemOf(name) {
  return name.replace(/\.[^.]+$/, "");
}

function pairFiles(fileList) {
  const pdfs = new Map();
  const jsons = new Map();
  for (const f of fileList) {
    const lower = f.name.toLowerCase();
    const key = stemOf(f.name);
    if (lower.endsWith(".pdf")) pdfs.set(key, f);
    else if (lower.endsWith(".json")) jsons.set(key, f);
  }
  const pairs = [];
  for (const key of [...pdfs.keys()].sort()) {
    if (jsons.has(key)) pairs.push({ stem: key, pdf: pdfs.get(key), json: jsons.get(key) });
  }
  return {
    pairs,
    unmatchedPdf: [...pdfs.keys()].filter((k) => !jsons.has(k)),
    unmatchedJson: [...jsons.keys()].filter((k) => !pdfs.has(k)),
  };
}

function renderPicked() {
  const box = $("picked-files");
  box.innerHTML = "";
  for (const f of state.files) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    chip.textContent = f.name;
    box.appendChild(chip);
  }
  $("upload-btn").disabled = state.files.length < 2;
}

function syncBatchBar() {
  const bar = $("batch-bar");
  const jobs = state.batchJobs || [];
  if (jobs.length <= 1) {
    bar?.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  const i = state.batchIndex;
  const sel = $("batch-select");
  if (sel) {
    sel.innerHTML = "";
    jobs.forEach((j, idx) => {
      const opt = document.createElement("option");
      opt.value = String(idx);
      opt.textContent = `${j.stem || j.job_id} (${j.status})`;
      sel.appendChild(opt);
    });
    sel.value = String(i);
  }
  $("batch-counter").textContent = `当前 ${i + 1} / 共 ${jobs.length}`;
  const doneN = jobs.filter((j) => j.status === "done").length;
  $("batch-progress").textContent = `已完成 ${doneN}/${jobs.length}`;
  $("batch-prev").disabled = i <= 0;
  $("batch-next").disabled = i >= jobs.length - 1;
}

async function openBatchJobAt(index) {
  const jobs = state.batchJobs || [];
  if (index < 0 || index >= jobs.length) return;
  state.batchIndex = index;
  syncBatchBar();
  await openJob(jobs[index].job_id, { keepBatch: true });
}

async function uploadFiles() {
  const { pairs, unmatchedPdf, unmatchedJson } = pairFiles(state.files);
  if (!pairs.length) {
    setStatus("未能按文件名配对 PDF+JSON", "failed");
    return;
  }
  setStatus(`排队 ${pairs.length} 对…`);
  if (pairs.length === 1) {
    const fd = new FormData();
    fd.append("pdf", pairs[0].pdf, pairs[0].pdf.name);
    fd.append("table_json", pairs[0].json, pairs[0].json.name);
    const job = await api("/api/jobs/upload", { method: "POST", body: fd });
    state.batchId = null;
    state.batchJobs = [{ job_id: job.job_id, stem: job.stem || pairs[0].stem, status: job.status }];
    state.batchIndex = 0;
    showWorkspace(true);
    syncBatchBar();
    await openJob(job.job_id);
    refreshJobList();
    return;
  }
  const fd = new FormData();
  for (const p of pairs) {
    fd.append("files", p.pdf, p.pdf.name);
    fd.append("files", p.json, p.json.name);
  }
  const resp = await api("/api/jobs/upload-batch", { method: "POST", body: fd });
  state.batchId = resp.batch_id;
  state.batchJobs = (resp.jobs || []).map((j) => ({
    job_id: j.job_id,
    stem: j.stem,
    status: j.status,
  }));
  state.batchIndex = 0;
  const warn = [];
  if ((resp.unmatched_pdf || []).length) warn.push(`未配对PDF: ${resp.unmatched_pdf.join(", ")}`);
  if ((resp.unmatched_json || []).length) warn.push(`未配对JSON: ${resp.unmatched_json.join(", ")}`);
  if (unmatchedPdf.length) warn.push(`本地未配对PDF: ${unmatchedPdf.join(", ")}`);
  if (unmatchedJson.length) warn.push(`本地未配对JSON: ${unmatchedJson.join(", ")}`);
  showWorkspace(true);
  syncBatchBar();
  setStatus(`批量 ${resp.paired} 对已排队${warn.length ? "；" + warn.join("；") : ""}`);
  if (state.batchJobs[0]) {
    await openBatchJobAt(0);
    pollBatchProgress();
  }
  refreshJobList();
}

function pollBatchProgress() {
  stopPoll();
  state.pollTimer = setInterval(async () => {
    try {
      const data = await api("/api/jobs");
      const byId = new Map((data.jobs || []).map((j) => [j.job_id, j]));
      let allDone = true;
      state.batchJobs = state.batchJobs.map((j) => {
        const live = byId.get(j.job_id);
        if (!live) return j;
        if (live.status !== "done" && live.status !== "failed") allDone = false;
        return { ...j, status: live.status, stem: live.stem || j.stem };
      });
      syncBatchBar();
      const cur = state.batchJobs[state.batchIndex];
      if (cur && cur.status === "done" && (!state.result || state.currentJobId !== cur.job_id)) {
        await openJob(cur.job_id, { keepBatch: true, skipPoll: true });
      } else if (cur && (cur.status === "running" || cur.status === "pending")) {
        setStatus(`处理中：${cur.stem || cur.job_id}…`);
      }
      if (allDone) {
        stopPoll();
        refreshJobList();
        const fail = state.batchJobs.filter((j) => j.status === "failed").length;
        setStatus(`本批完成：成功 ${state.batchJobs.length - fail}，失败 ${fail}`, fail ? "failed" : "done");
      }
    } catch (e) {
      console.warn(e);
    }
  }, 1500);
}

function pollJob(jobId) {
  stopPoll();
  state.pollTimer = setInterval(async () => {
    try {
      const job = await api(`/api/jobs/${jobId}`);
      if (job.status === "done") {
        stopPoll();
        state.result = job.result;
        state.currentJobId = jobId;
        state.pageIndex = 0;
        if (state.preferLayoutView) {
          const page = (job.result?.pages || [])[0];
          if (pageHasLayout(page)) {
            state.currentView = "overlay_cells_layout";
            document.querySelectorAll("#tabs .tab").forEach((t) => {
              t.classList.toggle("active", t.dataset.view === "overlay_cells_layout");
            });
          }
          state.preferLayoutView = false;
        }
        renderAll();
        setStatus(`完成：${job.stem || jobId}`, "done");
        refreshJobList();
      } else if (job.status === "failed") {
        stopPoll();
        setStatus(`失败：${job.error || jobId}`, "failed");
        refreshJobList();
      } else {
        setStatus(`处理中：${job.stage || job.status}…`);
      }
    } catch (e) {
      console.warn(e);
    }
  }, 1200);
}

async function openJob(jobId, opts = {}) {
  const job = await api(`/api/jobs/${jobId}`);
  state.currentJobId = jobId;
  state.selectedId = null;
  if (!opts.keepBatch) {
    state.batchId = job.batch_id || null;
    state.batchJobs = [{ job_id: jobId, stem: job.stem, status: job.status }];
    state.batchIndex = 0;
  } else {
    // 同步当前条目状态，避免下拉仍显示 pending
    const cur = state.batchJobs[state.batchIndex];
    if (cur && cur.job_id === jobId) {
      cur.status = job.status;
      cur.stem = job.stem || cur.stem;
    }
  }
  syncBatchBar();
  showWorkspace(true);
  if (job.status === "done") {
    state.result = job.result;
    state.pageIndex = 0;
    if (state.preferLayoutView) {
      const page = (job.result?.pages || [])[0];
      if (pageHasLayout(page)) {
        state.currentView = "overlay_cells_layout";
        document.querySelectorAll("#tabs .tab").forEach((t) => {
          t.classList.toggle("active", t.dataset.view === "overlay_cells_layout");
        });
      }
      state.preferLayoutView = false;
    }
    renderAll();
    setStatus(`完成：${job.stem || jobId}`, "done");
  } else if (job.status === "failed") {
    state.result = null;
    clearViewer();
    setStatus(`失败：${job.error || jobId}`, "failed");
  } else {
    state.result = null;
    clearViewer();
    setStatus(`处理中：${job.stage || job.status}…`);
    if (!opts.skipPoll) pollJob(jobId);
  }
}

function groupJobsForHistory(jobs) {
  const batches = new Map();
  const singles = [];
  const order = [];
  for (const j of jobs) {
    if (j.batch_id) {
      if (!batches.has(j.batch_id)) {
        batches.set(j.batch_id, []);
        order.push({ type: "batch", id: j.batch_id });
      }
      batches.get(j.batch_id).push(j);
    } else {
      order.push({ type: "single", id: j.job_id });
      singles.push(j);
    }
  }
  const singleById = new Map(singles.map((j) => [j.job_id, j]));
  return { batches, singleById, order };
}

async function refreshGatewayList() {
  const list = $("gateway-list");
  const hint = $("gateway-hint");
  list.innerHTML = "";
  try {
    const cfg = await api("/api/gateway/config");
    hint.textContent = `数据目录：${cfg.jobs_dir || "—"}`;
    const data = await api("/api/gateway/jobs");
    state.gatewayJobs = data.jobs || [];
    if (!state.gatewayJobs.length) {
      const li = document.createElement("li");
      li.className = "gateway-empty";
      li.textContent = "暂无 DWG 任务（请先在 8080 上传并解析）";
      list.appendChild(li);
      return;
    }
    for (const g of state.gatewayJobs) {
      const li = document.createElement("li");
      li.className = "job-item gateway-item" + (g.gateway_job_id === state.selectedGatewayId ? " active" : "");
      if (!g.cad_ready) li.classList.add("disabled");
      const ready = g.cad_ready ? "cad 就绪" : "缺 cad_source";
      const cells = g.cell_count_upstream != null ? `${g.cell_count_upstream} cells` : "";
      const assign = g.layout_assignment?.assigned_count != null
        ? `归属 ${g.layout_assignment.assigned_count}/${g.layout_assignment.cell_total || "?"}`
        : "";
      const meta = [g.status, ready, cells, assign].filter(Boolean).join(" · ");
      li.innerHTML = `
        <div class="job-item-main">
          <strong>${g.display_name || g.source_filename || g.gateway_job_id}</strong>
          <span class="muted">${meta}</span>
          <span class="muted gateway-id">${g.gateway_job_id}</span>
        </div>`;
      li.title = g.cad_ready ? "点击查看 Cell + Layout 叠加" : "缺少 cad_source，无法可视化";
      li.addEventListener("click", () => {
        if (!g.cad_ready) {
          setStatus(`任务 ${g.gateway_job_id} 缺 cad_source`, "failed");
          return;
        }
        visualizeGatewayJob(g.gateway_job_id);
      });
      list.appendChild(li);
    }
  } catch (e) {
    hint.textContent = `读取失败：${e.message || e}`;
  }
}

async function visualizeGatewayJob(gatewayJobId) {
  setStatus(`从 8080 导入 ${gatewayJobId}…`);
  try {
    const job = await api(`/api/gateway/jobs/${gatewayJobId}/visualize`, { method: "POST" });
    state.batchId = null;
    state.batchJobs = [{ job_id: job.job_id, stem: job.stem, status: job.status }];
    state.batchIndex = 0;
    state.selectedGatewayId = gatewayJobId;
    state.preferLayoutView = true;
    showWorkspace(true);
    syncBatchBar();
    await openJob(job.job_id);
    refreshJobList();
    refreshGatewayList().catch(console.warn);
  } catch (e) {
    setStatus(String(e.message || e), "failed");
  }
}

async function deleteLocalJob(jobId, { refresh = true } = {}) {
  await api(`/api/jobs/${jobId}`, { method: "DELETE" });
  if (state.currentJobId === jobId) {
    stopPoll();
    state.currentJobId = null;
    state.result = null;
    showWorkspace(false);
    setStatus("已删除当前任务");
  }
  if (refresh) await refreshJobList();
}

async function deleteLocalBatch(batchId, jobs) {
  for (const j of jobs) {
    try {
      await deleteLocalJob(j.job_id, { refresh: false });
    } catch (e) {
      console.warn(e);
    }
  }
  await refreshJobList();
  setStatus(`已删除批次 ${batchId}`);
}

async function refreshJobList() {
  const data = await api("/api/jobs");
  const list = $("job-list");
  list.innerHTML = "";
  const { batches, singleById, order } = groupJobsForHistory(data.jobs || []);
  if (!order.length) {
    const empty = document.createElement("li");
    empty.className = "gateway-empty";
    empty.textContent = "暂无本地任务，可上传 PDF+JSON 开始可视化";
    list.appendChild(empty);
    return;
  }
  for (const entry of order) {
    if (entry.type === "batch") {
      const jobs = batches.get(entry.id) || [];
      const li = document.createElement("li");
      li.className = "job-item batch";
      const doneN = jobs.filter((j) => j.status === "done").length;
      li.innerHTML = `
        <div class="job-item-main">
          <strong>批次 ${entry.id}</strong>
          <span class="muted">${doneN}/${jobs.length} 完成 · ${jobs[0]?.created_at || ""}</span>
        </div>
        <button type="button" class="btn ghost sm job-del-btn" title="删除批次">删除</button>`;
      li.querySelector(".job-item-main").onclick = async () => {
        state.batchId = entry.id;
        state.batchJobs = jobs.map((j) => ({
          job_id: j.job_id,
          stem: j.stem,
          status: j.status,
        }));
        state.batchIndex = 0;
        await openBatchJobAt(0);
        if (jobs.some((j) => j.status !== "done" && j.status !== "failed")) {
          pollBatchProgress();
        }
      };
      li.querySelector(".job-del-btn").onclick = async (e) => {
        e.stopPropagation();
        if (!confirm(`删除批次 ${entry.id}（${jobs.length} 个任务）？`)) return;
        await deleteLocalBatch(entry.id, jobs);
      };
      list.appendChild(li);
    } else {
      const j = singleById.get(entry.id);
      if (!j) continue;
      const li = document.createElement("li");
      li.className = "job-item";
      const extra = j.cell_count != null ? ` · ${j.cell_count} cells` : "";
      const gwTag = j.gateway_job_id ? `<span class="job-kind dwg">8080</span>` : "";
      li.innerHTML = `
        <div class="job-item-main">
          <strong>${j.stem || j.job_id}${gwTag}</strong>
          <span class="muted">${j.status}${extra}</span>
        </div>
        <button type="button" class="btn ghost sm job-del-btn" title="删除任务">删除</button>`;
      li.querySelector(".job-item-main").onclick = () => openJob(j.job_id);
      li.querySelector(".job-del-btn").onclick = async (e) => {
        e.stopPropagation();
        if (!confirm(`删除任务 ${j.stem || j.job_id}？`)) return;
        try {
          await deleteLocalJob(j.job_id);
          setStatus(`已删除 ${j.stem || j.job_id}`);
        } catch (err) {
          setStatus(String(err.message || err), "failed");
        }
      };
      list.appendChild(li);
    }
  }
}

function currentPage() {
  const pages = state.result?.pages || [];
  return pages[state.pageIndex] || pages[0] || null;
}

function pageHasLayout(page) {
  return Boolean(page?.has_layout && page?.overlay_cells_layout);
}

function syncLayoutTabs() {
  const page = currentPage();
  const hasLayout = pageHasLayout(page);
  document.querySelectorAll("#tabs .tab[data-needs-layout]").forEach((btn) => {
    btn.classList.toggle("hidden", !hasLayout);
  });
  $("layout-legend")?.classList.toggle("hidden", !hasLayout || !["overlay_cells_layout", "overlay_layout"].includes(state.currentView));
  if (!hasLayout && ["overlay_cells_layout", "overlay_layout"].includes(state.currentView)) {
    state.currentView = "overlay_cells";
    document.querySelectorAll("#tabs .tab").forEach((t) => {
      t.classList.toggle("active", t.dataset.view === "overlay_cells");
    });
  }
}

function currentVizMeta() {
  const page = currentPage();
  if (!page?.viz_meta) return null;
  const map = {
    overlay_cells: page.viz_meta.cells,
    overlay_tables: page.viz_meta.tables,
    overlay_layout: page.viz_meta.layout,
    overlay_cells_layout: page.viz_meta.cells_layout,
  };
  return map[state.currentView] || page.viz_meta.cells || null;
}

function overlayImagePath(page) {
  if (!page) return "";
  switch (state.currentView) {
    case "overlay_cells_layout":
      return page.overlay_cells_layout || page.overlay_cells || "";
    case "overlay_layout":
      return page.overlay_layout || "";
    case "overlay_tables":
      return page.overlay_tables || "";
    default:
      return page.overlay_cells || "";
  }
}

function getPageScale(meta) {
  if (!meta?.page_w || !meta?.output_px?.[0]) return 1;
  return meta.output_px[0] / meta.page_w;
}

/** PDF pt 框 → 叠加图像素框（Y 轴翻转） */
function pdfRectToBox(pdfRect, pageH, scale) {
  if (!pdfRect || pdfRect.length < 4) return null;
  const [xmin, ymin, xmax, ymax] = pdfRect.map(Number);
  return [xmin * scale, (pageH - ymax) * scale, xmax * scale, (pageH - ymin) * scale];
}

function buildOverlayItems() {
  const meta = currentVizMeta();
  if (!meta) return [];
  const scale = getPageScale(meta);
  const pageH = meta.page_h;
  const items = [];

  if (state.currentView === "overlay_cells" || state.currentView === "overlay_cells_layout") {
    for (const c of meta.cell_bounds || []) {
      const id = `t${c.table_index}_${c.cell_index ?? items.length}`;
      const text = (c.text || c.text_preview || "").replace(/\n/g, " ").trim();
      items.push({
        id,
        kind: "cell",
        box: pdfRectToBox(c.pdf_rect, pageH, scale),
        label: `[${id}] ${text.slice(0, 40) || "(空)"}`,
        text,
        table_index: c.table_index,
      });
    }
  } else if (state.currentView === "overlay_tables") {
    for (const t of meta.table_bounds || []) {
      const id = `table_${t.table_index}`;
      items.push({
        id,
        kind: "table",
        box: pdfRectToBox(t.pdf_rect, pageH, scale),
        label: `表格 ${t.table_index}`,
        table_index: t.table_index,
      });
    }
  }

  if (state.currentView === "overlay_layout" || state.currentView === "overlay_cells_layout") {
    for (const r of meta.layout_bounds || []) {
      const ri = r.region_index ?? items.length;
      const rtype = String(r.region_type || "table").toLowerCase();
      const id = `layout_${rtype}_${ri}`;
      const conf = r.confidence != null ? ` ${(r.confidence * 100).toFixed(0)}%` : "";
      const cells = r.cell_count != null ? ` · ${r.cell_count} cells` : "";
      const tags = (r.tag_labels && r.tag_labels.length)
        ? r.tag_labels
        : (r.tags || []);
      const tagText = tags.length ? ` · ${tags.join("+")}` : "";
      items.push({
        id,
        kind: rtype === "note" ? "layout_note" : "layout_table",
        box: pdfRectToBox(r.pdf_rect, pageH, scale),
        label: `[${rtype}] 区域 ${ri}${conf}${cells}${tagText}`,
        region_type: rtype,
        region_index: ri,
        tags,
        tag_labels: r.tag_labels || [],
      });
    }
  }
  return items.filter((x) => x.box);
}

function renderPagePicker() {
  const pages = state.result?.pages || [];
  const el = $("page-picker");
  if (pages.length <= 1) {
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = "";
  pages.forEach((p, idx) => {
    const btn = document.createElement("button");
    btn.className = "btn ghost sm" + (idx === state.pageIndex ? " active" : "");
    btn.textContent = `第 ${p.page_index + 1} 页`;
    btn.onclick = () => {
      state.pageIndex = idx;
      state.selectedId = null;
      renderAll();
    };
    el.appendChild(btn);
  });
}

function renderSideList() {
  const list = $("overlay-list");
  list.innerHTML = "";
  const items = state.overlayItems;
  const layoutItems = items.filter((x) => x.kind === "layout_table" || x.kind === "layout_note");
  const cellItems = items.filter((x) => x.kind === "cell" || x.kind === "table");

  if (state.currentView === "overlay_cells_layout") {
    $("side-title").textContent = `Cell ${cellItems.length} + Layout ${layoutItems.length}`;
  } else if (state.currentView === "overlay_layout") {
    $("side-title").textContent = `Layout 区域 (${layoutItems.length})`;
  } else {
    $("side-title").textContent =
      state.currentView === "overlay_cells" ? `单元格列表 (${items.length})` : `表格列表 (${items.length})`;
  }

  const page = currentPage();
  const cellsMeta = page?.viz_meta?.cells || {};
  const layoutMeta = page?.viz_meta?.layout || page?.viz_meta?.cells_layout || {};
  const parts = [`页 ${page?.page_index ?? 0}`];
  if (cellsMeta.cells_drawn != null) parts.push(`CAD 格 ${cellsMeta.cells_drawn}`);
  if (layoutMeta.layout_regions_drawn != null) parts.push(`Layout 区 ${layoutMeta.layout_regions_drawn}`);
  $("meta-line").textContent = parts.join(" · ");

  const appendGroup = (title, groupItems) => {
    if (!groupItems.length) return;
    if (title) {
      const head = document.createElement("li");
      head.className = "overlay-group-title";
      head.textContent = title;
      list.appendChild(head);
    }
    for (const it of groupItems) {
      const li = document.createElement("li");
      li.className = "overlay-item" + (it.id === state.selectedId ? " active" : "");
      li.dataset.itemId = it.id;
      li.textContent = it.label;
      li.title = it.text || it.label;
      li.onclick = () => selectItem(it.id, { zoom: true });
      list.appendChild(li);
    }
  };

  if (state.currentView === "overlay_cells_layout") {
    appendGroup("Layout table / note", layoutItems);
    appendGroup("CAD cells", cellItems);
  } else {
    appendGroup("", items);
  }
}

function buildHighlightOverlaySvg(items, imgW, imgH) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "cell-overlay");
  svg.setAttribute("viewBox", `0 0 ${imgW} ${imgH}`);
  svg.setAttribute("width", imgW);
  svg.setAttribute("height", imgH);
  for (const item of items) {
    const box = item.box;
    if (!box || box.length < 4) continue;
    const [x0, y0, x1, y1] = box;
    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    const cls = item.kind === "table" ? "table-rect"
      : item.kind === "layout_table" ? "layout-table-rect"
      : item.kind === "layout_note" ? "layout-note-rect"
      : "cell-rect";
    const active = item.id === state.selectedId;
    rect.setAttribute("class", `${cls}${active ? " active" : ""}`);
    rect.setAttribute("x", x0);
    rect.setAttribute("y", y0);
    rect.setAttribute("width", Math.max(1, x1 - x0));
    rect.setAttribute("height", Math.max(1, y1 - y0));
    rect.dataset.itemId = item.id;
    rect.style.cursor = "pointer";
    svg.appendChild(rect);
  }
  return svg;
}

function refreshOverlayHighlights() {
  document.querySelectorAll(".cell-rect, .table-rect, .layout-table-rect, .layout-note-rect").forEach((el) => {
    el.classList.toggle("active", el.dataset.itemId === state.selectedId);
  });
  document.querySelectorAll(".overlay-item").forEach((el) => {
    el.classList.toggle("active", el.dataset.itemId === state.selectedId);
  });
}

function focusBox(box, { zoom = false } = {}) {
  if (!box) return;
  const cx = (box[0] + box[2]) / 2;
  const cy = (box[1] + box[3]) / 2;
  const vp = $("panzoom-viewport");
  if (!vp) return;
  const paneW = vp.clientWidth;
  const paneH = vp.clientHeight;
  if (zoom) {
    const bw = Math.max(1, box[2] - box[0]);
    const bh = Math.max(1, box[3] - box[1]);
    const fill = Math.min(0.95, Math.max(0.15, Number(state.focusFill) || 0.55));
    const padFill = bw * bh < 400 ? Math.min(fill, 0.35) : fill;
    const scaleX = (paneW * padFill) / bw;
    const scaleY = (paneH * padFill) / bh;
    panzoom.scale = Math.min(8, Math.max(0.05, Math.min(scaleX, scaleY)));
  }
  panzoom.tx = paneW / 2 - cx * panzoom.scale;
  panzoom.ty = paneH / 2 - cy * panzoom.scale;
  applyTransform();
}

function selectItem(id, { zoom = true } = {}) {
  state.selectedId = id || null;
  refreshOverlayHighlights();
  const item = state.overlayItems.find((x) => x.id === id);
  if (item?.box) focusBox(item.box, { zoom });
  const li = document.querySelector(`.overlay-item[data-item-id="${CSS.escape(id || "")}"]`);
  if (li) {
    const list = $("overlay-list");
    const listRect = list.getBoundingClientRect();
    const liRect = li.getBoundingClientRect();
    if (liRect.top < listRect.top || liRect.bottom > listRect.bottom) {
      li.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }
}

function applyTransform() {
  const content = $("panzoom-content");
  if (!content) return;
  content.style.transform = `translate(${panzoom.tx}px, ${panzoom.ty}px) scale(${panzoom.scale})`;
  $("zoom-level").textContent = `${Math.round(panzoom.scale * 100)}%`;
}

function fitToView() {
  const vp = $("panzoom-viewport");
  if (!vp || !panzoom.naturalW || !panzoom.naturalH) return;
  const pad = 16;
  const sw = Math.max(1, vp.clientWidth - pad);
  const sh = Math.max(1, vp.clientHeight - pad);
  const z = Math.min(sw / panzoom.naturalW, sh / panzoom.naturalH, 1);
  panzoom.scale = Math.max(0.02, z);
  panzoom.tx = (vp.clientWidth - panzoom.naturalW * panzoom.scale) / 2;
  panzoom.ty = (vp.clientHeight - panzoom.naturalH * panzoom.scale) / 2;
  applyTransform();
}

function clearViewer() {
  $("panzoom-content").innerHTML = "";
  $("viewer-placeholder").classList.remove("hidden");
  $("panzoom-viewport").classList.add("hidden");
  panzoom.naturalW = 0;
  panzoom.naturalH = 0;
  state.selectedId = null;
}

async function showImage(path) {
  const content = $("panzoom-content");
  content.innerHTML = "";
  if (!path) {
    clearViewer();
    return;
  }
  const stack = document.createElement("div");
  stack.className = "image-stack";
  const img = document.createElement("img");
  img.alt = "overlay";
  img.draggable = false;
  stack.appendChild(img);
  content.appendChild(stack);

  const loaded = new Promise((resolve) => {
    img.onload = () => resolve(true);
    img.onerror = () => resolve(false);
  });
  img.src = fileUrl(path);
  const ok = await loaded;
  if (!ok || !img.naturalWidth) {
    clearViewer();
    $("viewer-placeholder").textContent = "叠加图加载失败";
    $("viewer-placeholder").classList.remove("hidden");
    return;
  }
  panzoom.naturalW = img.naturalWidth;
  panzoom.naturalH = img.naturalHeight;
  if (state.overlayItems.length) {
    stack.appendChild(
      buildHighlightOverlaySvg(state.overlayItems, img.naturalWidth, img.naturalHeight),
    );
  }
  $("viewer-placeholder").classList.add("hidden");
  $("panzoom-viewport").classList.remove("hidden");
  requestAnimationFrame(() => {
    if (state.selectedId) {
      const item = state.overlayItems.find((x) => x.id === state.selectedId);
      if (item?.box) focusBox(item.box, { zoom: true });
      else fitToView();
    } else {
      fitToView();
    }
  });
}

async function renderAll() {
  syncLayoutTabs();
  state.overlayItems = buildOverlayItems();
  renderPagePicker();
  renderSideList();
  const page = currentPage();
  const path = overlayImagePath(page);
  const titles = {
    overlay_cells: "单元格框叠加",
    overlay_tables: "表格外框叠加",
    overlay_layout: "Layout table/note 区域",
    overlay_cells_layout: "Cell + Layout 对照",
  };
  $("viewer-title").textContent = titles[state.currentView] || "预览";
  await showImage(path);
}

function bindViewerPan() {
  const vp = $("panzoom-viewport");
  const canvas = $("viewer-canvas");
  vp.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    // 点在格子上：交给 click 选中，不开始拖拽
    if (e.target.closest?.(".cell-rect, .table-rect, .layout-table-rect, .layout-note-rect")) return;
    panzoom.dragging = true;
    panzoom.startX = e.clientX;
    panzoom.startY = e.clientY;
    panzoom.origTx = panzoom.tx;
    panzoom.origTy = panzoom.ty;
    vp.setPointerCapture(e.pointerId);
    vp.classList.add("is-panning");
    canvas.classList.add("dragging");
  });
  vp.addEventListener("pointermove", (e) => {
    if (!panzoom.dragging) return;
    panzoom.tx = panzoom.origTx + (e.clientX - panzoom.startX);
    panzoom.ty = panzoom.origTy + (e.clientY - panzoom.startY);
    applyTransform();
  });
  const end = (e) => {
    panzoom.dragging = false;
    vp.classList.remove("is-panning");
    canvas.classList.remove("dragging");
    try {
      vp.releasePointerCapture(e.pointerId);
    } catch (_) {}
  };
  vp.addEventListener("pointerup", end);
  vp.addEventListener("pointercancel", end);
  vp.addEventListener("click", (e) => {
    const rect = e.target.closest?.(".cell-rect, .table-rect, .layout-table-rect, .layout-note-rect");
    if (!rect) return;
    const id = rect.dataset.itemId;
    if (id) selectItem(id, { zoom: true });
  });
  vp.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const factor = e.deltaY > 0 ? 0.9 : 1.1;
      const rect = vp.getBoundingClientRect();
      const cx = e.clientX - rect.left;
      const cy = e.clientY - rect.top;
      const prev = panzoom.scale;
      const next = Math.min(8, Math.max(0.02, prev * factor));
      panzoom.tx = cx - ((cx - panzoom.tx) * next) / prev;
      panzoom.ty = cy - ((cy - panzoom.ty) * next) / prev;
      panzoom.scale = next;
      applyTransform();
    },
    { passive: false },
  );
}

function bindUi() {
  const zone = $("upload-zone");
  const input = $("file-input");
  zone.addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    input.click();
  });
  zone.addEventListener("dragover", (e) => {
    e.preventDefault();
    zone.classList.add("dragover");
  });
  zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("dragover");
    state.files = [...(e.dataTransfer?.files || [])];
    renderPicked();
  });
  input.addEventListener("change", () => {
    state.files = [...(input.files || [])];
    renderPicked();
  });
  $("upload-btn").onclick = () => uploadFiles().catch((e) => setStatus(String(e.message || e), "failed"));
  $("refresh-jobs").onclick = () => refreshJobList().catch(console.warn);
  $("refresh-gateway").onclick = () => refreshGatewayList().catch(console.warn);
  $("back-upload").onclick = () => {
    stopPoll();
    showWorkspace(false);
    setStatus("等待上传");
  };
  $("tabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".tab");
    if (!btn) return;
    $("tabs").querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    btn.classList.add("active");
    state.currentView = btn.dataset.view;
    state.selectedId = null;
    syncLayoutTabs();
    renderAll();
  });
  $("batch-prev").onclick = () => openBatchJobAt(state.batchIndex - 1);
  $("batch-next").onclick = () => openBatchJobAt(state.batchIndex + 1);
  $("batch-select").onchange = (e) => openBatchJobAt(Number(e.target.value));
  $("rerun-current-btn").onclick = async () => {
    if (!state.currentJobId) return;
    await api(`/api/jobs/${state.currentJobId}/run`, { method: "POST" });
    setStatus("已重排队…");
    pollJob(state.currentJobId);
  };
  $("zoom-in").onclick = () => {
    panzoom.scale = Math.min(8, panzoom.scale * 1.2);
    applyTransform();
  };
  $("zoom-out").onclick = () => {
    panzoom.scale = Math.max(0.02, panzoom.scale / 1.2);
    applyTransform();
  };
  $("fit-btn").onclick = fitToView;
  $("reset-btn").onclick = () => {
    panzoom.scale = 1;
    panzoom.tx = 0;
    panzoom.ty = 0;
    applyTransform();
  };
  const focusFill = $("focus-fill");
  const focusFillVal = $("focus-fill-val");
  if (focusFill && focusFillVal) {
    const sync = () => {
      state.focusFill = Number(focusFill.value);
      focusFillVal.textContent = `${Math.round(state.focusFill * 100)}%`;
    };
    sync();
    focusFill.addEventListener("input", sync);
  }
  bindViewerPan();
}

bindUi();
refreshJobList().catch(console.warn);
refreshGatewayList().catch(console.warn);
