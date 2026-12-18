/* 量化实验控制台 v0.3 */
const state = {
  datasets: [],
  runs: [],
  packages: [],
  rules: [],
  gtSlots: [],
  auditReasonMaxChars: 150,
  selectedDataset: null,
  selectedRun: null,
  parseCache: null,
  /** 创建 Run 时钉死的解析源 run_id；换数据集时清空 */
  parseSourceRunId: "",
  gtCoverage: null,
  trace: null,
  traceStageId: "layout",
  traceDataTab: "pred",
  traceRegionKey: "",
  /** 溯源筛选：审核结果 PASS|FAIL|"" ；对错 ok|fail|"" ；真值 yes|no|"" */
  traceFilterResult: "",
  traceFilterVerdict: "",
  traceFilterGt: "",
  /** run_id → gtc-board 缓存（图纸下拉筛选） */
  traceBoardByRun: {},
  /** run_id → gtc-accuracy 缓存（换图勿重算全量） */
  traceAccByRun: {},
  /** 当前 run 下图纸列表（未筛选） */
  traceDrawingsAll: [],
  /** run_id → metrics/summary 缓存 */
  metricsByRun: {},
  metricsLoading: false,
  /** 量化镜像列表 */
  metricsSnapshots: [],
  /** 单节点校验 */
  nodeChecks: [],
  selectedNodeCheck: null,
  nodeCheckPollTimer: null,
  ncSelectedDrawing: null,
  ncDetail: null,
  /** 单节点校验图纸筛选：""=全部；打标 exact|partial|none_correct；结构化 f100|f90|f60|flt60（F1） */
  ncDrawingFilter: "",
  /** 结构化：按业务区域筛选图纸 ""=全部 / title_block|bom|revisions|additional_block|technical_requirements */
  ncAreaFilter: "",
  /** 结构化详情当前区块 tab（翻页保持） */
  ncFieldsArea: "",
  /** 结构化详情：pred | gt（翻页保持） */
  ncFieldsSide: "pred",
  /** 最近一次结构化单图详情（切推理/真值页签复用） */
  ncFieldsDoc: null,
  /** 单节点校验镜像 */
  ncSnapshots: [],
};

const UI_STATE_KEY = "eval_console_ui_v1";

function readUiState() {
  try {
    return JSON.parse(sessionStorage.getItem(UI_STATE_KEY) || "null");
  } catch (_) {
    return null;
  }
}

function saveUiState() {
  try {
    const tab = document.querySelector(".tab.active")?.dataset?.tab || "datasets";
    const metricsRun = ($("metrics-run") && $("metrics-run").value) || "";
    const traceRun = ($("trace-run") && $("trace-run").value) || "";
    sessionStorage.setItem(UI_STATE_KEY, JSON.stringify({
      tab,
      runId: (tab === "metrics" ? metricsRun : traceRun) || metricsRun || traceRun,
      drawingId: ($("trace-drawing") && $("trace-drawing").value) || "",
      stageId: state.traceStageId || "",
      dataTab: state.traceDataTab || "pred",
      filterResult: ($("trace-filter-result") && $("trace-filter-result").value) || "",
      filterVerdict: ($("trace-filter-verdict") && $("trace-filter-verdict").value) || "",
      filterGt: ($("trace-filter-gt") && $("trace-filter-gt").value) || "",
      selectedDataset: state.selectedDataset || "",
      selectedRun: state.selectedRun || "",
    }));
  } catch (_) { /* ignore */ }
}

function scheduleSaveUiState() {
  clearTimeout(scheduleSaveUiState._t);
  scheduleSaveUiState._t = setTimeout(saveUiState, 80);
}

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const detail = (data && data.detail) || text || res.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

function $(id) { return document.getElementById(id); }
function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** HTML 属性转义（保留换行语义，写成 &#10;，便于多行表头） */
function escAttr(s) {
  return esc(s).replace(/\r\n/g, "&#10;").replace(/\n/g, "&#10;").replace(/\r/g, "&#10;");
}

const BOOT_TABS = ["datasets", "runs", "trace", "node_check", "metrics", "reports"];

/** 同步套用页卡（首屏 / switchTab）；与 head 内联 data-boot-tab 一致 */
function applyTabClasses(name) {
  const tab = BOOT_TABS.includes(name) ? name : "datasets";
  document.documentElement.setAttribute("data-boot-tab", tab);
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${tab}`));
  return tab;
}

// DOM 已就绪（脚本在 body 末尾）：立刻对齐 class，不依赖异步 init
(function bootTabFromStorage() {
  const saved = readUiState();
  const fromHtml = document.documentElement.getAttribute("data-boot-tab");
  const tab = (saved && BOOT_TABS.includes(saved.tab) && saved.tab)
    || (BOOT_TABS.includes(fromHtml) && fromHtml)
    || "datasets";
  applyTabClasses(tab);
  document.documentElement.classList.add("ui-ready");
})();

function switchTab(name) {
  applyTabClasses(name);
  scheduleSaveUiState();
  if (name === "runs") {
    refreshModelConfig().catch(() => {});
  }
  if (name === "trace") {
    // 切到溯源后必须拉图纸并渲染；canvas 在 display:none 时尺寸为 0，下一帧再 fit
    return ensureTraceRunDrawings()
      .then(() => {
        requestAnimationFrame(() => {
          try { if (state.trace) TraceViz.fit(); } catch (_) { /* ignore */ }
        });
      })
      .catch((e) => console.warn(e));
  }
  if (name === "metrics") {
    const sel = $("metrics-run");
    if (sel && !sel.value && state.selectedRun) sel.value = state.selectedRun;
    else if (sel && !sel.value && state.runs && state.runs.length) sel.value = state.runs[0].run_id;
    if (sel && sel.value) {
      loadMetricsSummary().catch((e) => console.warn(e));
    }
    refreshMetricsSnapshots().catch(() => {});
  }
  if (name === "node_check") {
    refreshNodeCheckPanel().catch((e) => console.warn(e));
    refreshNodeChecks().catch((e) => console.warn(e));
  }
  return Promise.resolve();
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

/* 数据集子页卡 */
document.querySelectorAll(".subtab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".subtab").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".subpanel").forEach((p) => {
      p.classList.toggle("active", p.id === `ds-sub-${btn.dataset.sub}`);
    });
  });
});

async function refreshHealth() {
  const pill = $("health-pill");
  try {
    const h = await api("/health");
    const ok = h.gateway && h.gateway.ok;
    pill.textContent = ok ? "gateway 可达 · v" + (h.version || "") : `gateway 不可达`;
    pill.className = "pill " + (ok ? "ok" : "bad");
  } catch (e) {
    pill.textContent = "本服务异常";
    pill.className = "pill bad";
  }
}

async function loadMeta() {
  const meta = await api("/api/meta");
  state.gtSlots = meta.gt_slots || [];
  const maxChars = Number(meta.audit_reason_max_chars);
  state.auditReasonMaxChars = Number.isFinite(maxChars) ? Math.max(0, Math.floor(maxChars)) : 150;
  renderGtLegend();
  renderGtSlotInputs();
}

function renderGtLegend() {
  const el = $("ds-gt-legend");
  if (!el) return;
  if (!state.gtSlots.length) {
    el.innerHTML = "";
    return;
  }
  el.innerHTML = `<strong>GT 真值含义</strong>` + state.gtSlots.map((s) =>
    `<div class="leg-row"><span class="leg-key">${esc(s.label)}</span>
      <span class="leg-mean">${esc(s.meaning || "")} · 后缀 <code>${esc(s.suffix)}</code></span></div>`
  ).join("");
}

function renderGtSlotInputs() {
  const make = (prefix) => state.gtSlots.map((s) => {
    const id = `${prefix}-gt-${s.key.toLowerCase()}`;
    return `<label class="gt-slot-label">
      <span class="slot-title">${esc(s.label)}</span>
      <span class="slot-mean">${esc(s.meaning || "")} · <code>${esc(s.suffix)}</code></span>
      <input id="${id}" type="file" multiple accept="${esc(s.accept || ".json")}" />
    </label>`;
  }).join("");
  const create = $("ds-gt-slots");
  const add = $("add-gt-slots");
  const replace = $("replace-gt-slots");
  if (create) create.innerHTML = make("ds");
  if (add) add.innerHTML = make("add");
  if (replace) replace.innerHTML = make("replace");
}

function fillDatasetSelects() {
  const prevRunDs = $("run-dataset") ? $("run-dataset").value : "";
  const opts = ['<option value="">选择…</option>'].concat(
    state.datasets.map((d) => `<option value="${d.dataset_id}">${esc(d.name || d.dataset_id)} (${d.drawing_count})</option>`)
  ).join("");
  ["ds-upload-target", "ds-replace-target", "run-dataset", "gq-dataset"].forEach((id) => {
    const el = $(id);
    if (el) el.innerHTML = opts;
  });
  if ($("run-dataset") && prevRunDs) {
    $("run-dataset").value = prevRunDs;
  }
}

function runLabel(r) {
  // 任务名称优先；避免 name 已含 dataset__pkg 时再拼一遍造成重复
  const name = String(r.name || "").trim();
  if (name) return name;
  const pkgs = (r.package_names && r.package_names.length)
    ? r.package_names.join("+")
    : (r.package_ids || []).join("+") || "—";
  return `${r.dataset_id || "?"} / ${pkgs}`;
}

function fillRunSelects() {
  const prev = {};
  ["trace-run", "rpt-run", "cmp-base", "cmp-cand", "metrics-run"].forEach((id) => {
    const el = $(id);
    if (el) prev[id] = el.value;
  });
  const opts = state.runs.map((r) => {
    const mode = r.audit_source === "gt_e"
      ? " · 文本真值送审"
      : (r.audit_source === "gt_ann" ? " · 标注真值送审" : "");
    return `<option value="${esc(r.run_id)}">${esc(runLabel(r))} [${esc(r.status)}]${mode}</option>`;
  }).join("") || '<option value="">无 run</option>';
  ["trace-run", "rpt-run", "cmp-base", "cmp-cand", "metrics-run"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.innerHTML = opts;
    if (prev[id] && [...el.options].some((o) => o.value === prev[id])) {
      el.value = prev[id];
    } else if (id === "metrics-run" && state.selectedRun
      && [...el.options].some((o) => o.value === state.selectedRun)) {
      el.value = state.selectedRun;
    } else if ((id === "trace-run" || id === "metrics-run") && state.runs.length && !el.value) {
      el.value = state.runs[0].run_id;
    }
  });
}

async function ensureTraceRunDrawings(opts) {
  const runSel = $("trace-run");
  const drawSel = $("trace-drawing");
  if (!runSel || !drawSel) return;
  if (!runSel.value && state.runs && state.runs.length) {
    runSel.value = state.runs[0].run_id;
  }
  const id = runSel.value;
  if (!id) {
    drawSel.innerHTML = '<option value="">—</option>';
    state.traceDrawingsAll = [];
    return;
  }
  const preferDrawing = opts && opts.drawingId ? String(opts.drawingId) : "";
  const seq = (state._traceEnsureSeq = (state._traceEnsureSeq || 0) + 1);

  const r = await api(`/api/runs/${encodeURIComponent(id)}`);
  if (seq !== state._traceEnsureSeq) return;
  let drawings = r.drawings || [];
  // 合并数据集 GT 覆盖标志，供各子环节「本环节真值」筛选
  const dsId = r.dataset_id || "";
  state.traceDatasetId = dsId;
  if (dsId) {
    try {
      const ds = await api(`/api/datasets/${encodeURIComponent(dsId)}`);
      if (seq !== state._traceEnsureSeq) return;
      const gtById = {};
      (ds.drawings || []).forEach((d) => {
        if (d && d.drawing_id) gtById[d.drawing_id] = d.gt || {};
      });
      drawings = drawings.map((d) => ({
        ...d,
        gt: gtById[d.drawing_id] || d.gt || {},
      }));
    } catch (e) {
      console.warn("dataset gt flags", e);
    }
  }
  state.traceDrawingsAll = drawings;

  // 先填图纸并立刻 loadTrace，不阻塞在 gtc-board（大 Run 会很慢）
  fillTraceDrawingSelect();
  if (preferDrawing && [...drawSel.options].some((o) => o.value === preferDrawing)) {
    drawSel.value = preferDrawing;
  }
  if (drawSel.value) {
    await loadTrace();
    if (seq !== state._traceEnsureSeq) return;
  }

  // 后台刷新筛选板；完成后按筛选重填列表与顶栏统计
  refreshTraceBoard(id)
    .then(() => {
      if (seq !== state._traceEnsureSeq) return;
      const prev = drawSel.value;
      fillTraceDrawingSelect();
      // 勿再打全量 gtc-accuracy：换 Run 后立刻全量计算会拖死随后换图
      refreshRunAccuracy({ soft: true }).catch(() => {});
      if (!drawSel.value) {
        state.trace = null;
        TraceViz.clear();
        $("trace-data-pred").innerHTML = `<p class="muted">无匹配图纸</p>`;
        if ($("trace-data-skip")) $("trace-data-skip").innerHTML = "";
        $("trace-data-gt").innerHTML = "";
        return;
      }
      if (drawSel.value !== prev) {
        loadTrace().catch((e) => console.warn(e));
      } else {
        const filt = traceFilterValues();
        // 仅在有筛选时需要按 board 重绘；无筛选则避免整页重渲染造成卡顿
        if ((filt.result || filt.verdict || filt.gt) && state.trace) {
          renderTraceWorkspace(state.trace, { preserveCamera: true });
        }
      }
      // 空闲后再补全量正确率（不挡换图）
      setTimeout(() => {
        if (seq !== state._traceEnsureSeq) return;
        if ($("trace-run")?.value !== id) return;
        refreshRunAccuracy({ soft: false }).catch(() => {});
      }, 800);
    })
    .catch((e) => console.warn("gtc-board", e));
}

async function refreshTraceBoard(runId) {
  if (!runId) return null;
  try {
    const board = await api(`/api/runs/${encodeURIComponent(runId)}/gtc-board`);
    state.traceBoardByRun[runId] = board;
    return board;
  } catch (e) {
    console.warn("gtc-board", e);
    state.traceBoardByRun[runId] = { rows: [], summary: {} };
    return state.traceBoardByRun[runId];
  }
}

function traceFilterValues() {
  // 注意：option value=""（全部）是合法值，不能用 || 回退到旧 state，否则切回「全部」会失效
  const resultEl = $("trace-filter-result");
  const verdictEl = $("trace-filter-verdict");
  const gtEl = $("trace-filter-gt");
  return {
    result: resultEl ? String(resultEl.value || "") : (state.traceFilterResult || ""),
    verdict: verdictEl ? String(verdictEl.value || "") : (state.traceFilterVerdict || ""),
    gt: gtEl ? String(gtEl.value || "") : (state.traceFilterGt || ""),
  };
}

/** 当前溯源子页签对应的 GT 键（A/T/E/…/C）；无则按审核 C */
function currentStageGtKey() {
  const views = (state.trace && state.trace.stage_views) || [];
  const view = views.find((v) => v.id === state.traceStageId);
  const gk = view && (view.gt || (view.gt_key));
  return gk ? String(gk).toUpperCase() : "C";
}

function drawingHasStageGt(drawing, gtKey) {
  if (!drawing || !gtKey) return false;
  const f = (drawing.gt || {})[gtKey];
  return !!(f && f.present);
}

/** 非审核页：禁用「审核结果/对错」，真值标签改为「本环节真值(GT-x)」 */
function syncTraceFilterMode() {
  const gtKey = currentStageGtKey();
  const auditMode = gtKey === "C";
  const resultEl = $("trace-filter-result");
  const verdictEl = $("trace-filter-verdict");
  const resultWrap = $("trace-filter-result-wrap");
  const verdictWrap = $("trace-filter-verdict-wrap");
  const gtLabel = $("trace-filter-gt-label");
  const gtSel = $("trace-filter-gt");
  if (resultEl) resultEl.disabled = !auditMode;
  if (verdictEl) verdictEl.disabled = !auditMode;
  if (resultWrap) resultWrap.classList.toggle("is-disabled", !auditMode);
  if (verdictWrap) verdictWrap.classList.toggle("is-disabled", !auditMode);
  if (gtLabel) {
    gtLabel.textContent = auditMode ? "真值" : `本环节真值(GT-${gtKey})`;
  }
  if (gtSel) {
    gtSel.title = auditMode
      ? "业务期望真值（GT-C）：存在=已确认；待定=歧义待专家核验；不存在=尚未写入"
      : `当前子环节 GT-${gtKey} 是否已落盘（存在/不存在）`;
    // 非审核页隐藏「待定」选项（仅 GT-C 有待定语义）
    [...gtSel.options].forEach((opt) => {
      if (opt.value === "pending") opt.hidden = !auditMode;
    });
    if (!auditMode && gtSel.value === "pending") gtSel.value = "";
  }
}

function hasActiveTraceFilters(filt) {
  const gtKey = currentStageGtKey();
  if (gtKey !== "C") {
    return !!(filt && filt.gt);
  }
  return !!(filt && (filt.result || filt.verdict || filt.gt));
}

/** 单条 board 行是否命中筛选（仅审核页 GT-C） */
function boardRowMatchesFilter(r, filt) {
  if (!r || r.error) return false;
  const pending = r.pending_review === true || String(r.state || "") === "pending_review";
  const hasGt = r.has_gt === true; // 已确认（不含待定）
  const hasFile = r.has_gt_file === true || hasGt || pending;
  const st = String(r.state || "");
  const pred = String(r.pred || "").toUpperCase();
  const verdictOk = st === "match";
  const verdictFail = st === "mismatch";
  if (filt.gt === "yes" && (!hasGt || pending)) return false;
  if (filt.gt === "no" && hasFile) return false;
  if (filt.gt === "pending" && !pending) return false;
  // 导航栏「审核结果」仅 PASS/FAIL；SKIP 走「未送审核」页卡
  if (filt.result === "PASS" || filt.result === "FAIL") {
    if (pred !== filt.result) return false;
  }
  if (filt.verdict === "ok") {
    if (!hasGt || pending || !verdictOk) return false;
  }
  if (filt.verdict === "fail") {
    if (!hasGt || pending || !verdictFail) return false;
  }
  return true;
}

/** 图纸是否满足筛选：非审核页按本环节 GT 文件；审核页按 board 行 */
function drawingMatchesTraceFilters(drawingId, board, filt) {
  if (!hasActiveTraceFilters(filt)) return true;
  const gtKey = currentStageGtKey();
  if (gtKey !== "C") {
    const drawing = (state.traceDrawingsAll || []).find(
      (d) => String(d.drawing_id) === String(drawingId)
    );
    const has = drawingHasStageGt(drawing, gtKey);
    if (filt.gt === "yes") return has;
    if (filt.gt === "no") return !has;
    return true;
  }
  const rows = (board && board.rows) || [];
  const mine = rows.filter((r) => String(r.drawing_id) === String(drawingId) && !r.error);
  if (!mine.length) {
    // 无审核行：仅「无真值」能命中；board 尚未返回时先保留图纸以免空白
    if (board && board._pending) return true;
    return !filt.result && !filt.verdict && filt.gt === "no";
  }
  return mine.some((r) => boardRowMatchesFilter(r, filt));
}

/** 翻页旁显示 (当前序号/筛选后总数)，与上一张/下一张联动 */
function updateTraceDrawingPos() {
  const el = $("trace-drawing-pos");
  const drawSel = $("trace-drawing");
  if (!el || !drawSel) return;
  const opts = [...(drawSel.options || [])].filter((o) => o.value);
  const id = drawSel.value || "";
  if (!opts.length || !id) {
    el.textContent = "—";
    syncTraceDrawingNavButtons();
    return;
  }
  const idx = Math.max(0, opts.findIndex((o) => o.value === id)) + 1;
  el.textContent = `${idx}/${opts.length}`;
  syncTraceDrawingNavButtons();
}

function syncTraceDrawingNavButtons() {
  const drawSel = $("trace-drawing");
  const prevBtn = $("btn-trace-drawing-prev");
  const nextBtn = $("btn-trace-drawing-next");
  if (!drawSel || !prevBtn || !nextBtn) return;
  const opts = [...(drawSel.options || [])].filter((o) => o.value);
  const idx = opts.findIndex((o) => o.value === drawSel.value);
  prevBtn.disabled = !opts.length || idx <= 0;
  nextBtn.disabled = !opts.length || idx < 0 || idx >= opts.length - 1;
}

/** 按当前筛选后的图纸列表顺序切换；delta=-1 上一张，+1 下一张。到边界不再循环。 */
function navigateTraceDrawing(delta) {
  const drawSel = $("trace-drawing");
  if (!drawSel) return;
  const opts = [...(drawSel.options || [])].filter((o) => o.value);
  if (!opts.length) return;
  let idx = opts.findIndex((o) => o.value === drawSel.value);
  if (idx < 0) idx = 0;
  const nextIdx = Math.max(0, Math.min(opts.length - 1, idx + delta));
  if (opts[nextIdx].value === drawSel.value) return;
  drawSel.value = opts[nextIdx].value;
  syncTraceDrawingMarks();
  scheduleSaveUiState();
  if ($("trace-run")?.value && drawSel.value) {
    loadTrace().catch((e) => alert(e.message));
  }
}

function setupTraceDrawingNavOnce() {
  if (setupTraceDrawingNavOnce._done) return;
  setupTraceDrawingNavOnce._done = true;
  $("btn-trace-drawing-prev")?.addEventListener("click", () => navigateTraceDrawing(-1));
  $("btn-trace-drawing-next")?.addEventListener("click", () => navigateTraceDrawing(1));
  document.addEventListener("keydown", (e) => {
    if (!e.altKey) return;
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) return;
    const panel = $("panel-trace");
    if (!panel || !panel.classList.contains("active")) return;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      navigateTraceDrawing(-1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      navigateTraceDrawing(1);
    }
  });
}

function closeTraceDrawingMenu() {
  $("trace-drawing-menu")?.classList.add("hidden");
  $("trace-drawing-btn")?.setAttribute("aria-expanded", "false");
}

function setupTraceDrawingPickerOnce() {
  if (setupTraceDrawingPickerOnce._done) return;
  const wrap = $("trace-drawing-wrap");
  const btn = $("trace-drawing-btn");
  const menu = $("trace-drawing-menu");
  if (!wrap || !btn || !menu) return;
  setupTraceDrawingPickerOnce._done = true;
  setupTraceDrawingNavOnce();
  btn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    const willOpen = menu.classList.contains("hidden");
    closeTraceDrawingMenu();
    if (!willOpen) return;
    renderTraceDrawingPicker();
    menu.classList.remove("hidden");
    btn.setAttribute("aria-expanded", "true");
    const cur = menu.querySelector(".is-selected");
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: "nearest" });
  });
  document.addEventListener("click", (e) => {
    if (!wrap.contains(e.target)) closeTraceDrawingMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeTraceDrawingMenu();
  });
}

/** 自定义下拉：闭合态与展开列表中选中项均显示同一绿色光点 */
function renderTraceDrawingPicker() {
  setupTraceDrawingPickerOnce();
  const drawSel = $("trace-drawing");
  const wrap = $("trace-drawing-wrap");
  const btn = $("trace-drawing-btn");
  const menu = $("trace-drawing-menu");
  if (!drawSel || !btn || !menu) return;
  const cur = drawSel.value || "";
  const opts = [...drawSel.options];
  const curOpt = opts.find((o) => o.value === cur);
  const label = curOpt
    ? (curOpt.dataset.label || curOpt.textContent.replace(/^[●🟢]\s*/, ""))
    : "";
  btn.classList.toggle("has-cur", !!cur);
  wrap?.classList.toggle("has-cur", !!cur);
  btn.innerHTML = cur
    ? `<span class="trace-dot" aria-hidden="true"></span><span class="trace-drawing-btn-text" title="${esc(label)}">${esc(label)}</span>`
    : `<span class="trace-drawing-btn-text muted">选择图纸</span>`;

  const items = opts.filter((o) => o.value);
  menu.innerHTML = items.map((o) => {
    const lab = o.dataset.label || o.textContent.replace(/^[●🟢]\s*/, "");
    const on = o.value === cur;
    return `<button type="button" class="trace-drawing-item${on ? " is-selected" : ""}" role="option" data-value="${esc(o.value)}" aria-selected="${on ? "true" : "false"}">
      <span class="trace-dot" aria-hidden="true"></span>
      <span class="trace-drawing-item-text">${esc(lab)}</span>
    </button>`;
  }).join("") || `<div class="trace-drawing-empty muted">（无匹配图纸）</div>`;

  menu.querySelectorAll("[data-value]").forEach((item) => {
    item.onclick = (e) => {
      e.preventDefault();
      e.stopPropagation();
      const v = item.getAttribute("data-value") || "";
      const prev = drawSel.value;
      drawSel.value = v;
      closeTraceDrawingMenu();
      syncTraceDrawingMarks();
      if (v && v !== prev) {
        drawSel.dispatchEvent(new Event("change", { bubbles: true }));
      }
    };
  });
}

function syncTraceDrawingMarks() {
  const drawSel = $("trace-drawing");
  if (!drawSel) return;
  [...drawSel.options].forEach((o) => {
    if (!o.value) return;
    const label = o.dataset.label
      || o.textContent.replace(/^[●🟢]\s*/, "");
    o.dataset.label = label;
    o.textContent = label;
  });
  renderTraceDrawingPicker();
  updateTraceDrawingPos();
}

function fillTraceDrawingSelect() {
  const drawSel = $("trace-drawing");
  if (!drawSel) return;
  const prev = drawSel.value;
  const filt = traceFilterValues();
  state.traceFilterResult = filt.result;
  state.traceFilterVerdict = filt.verdict;
  state.traceFilterGt = filt.gt;
  const runId = $("trace-run") && $("trace-run").value;
  const board = (runId && state.traceBoardByRun[runId]) || { rows: [], _pending: true };
  const all = state.traceDrawingsAll || [];
  const filtered = all.filter((d) => drawingMatchesTraceFilters(d.drawing_id, board, filt));
  let cur = prev;
  if (!(cur && filtered.some((d) => d.drawing_id === cur)) && filtered.length) {
    cur = filtered[0].drawing_id;
  }
  drawSel.innerHTML = filtered.map((d) => {
    const label = `${esc(d.drawing_id)} [${esc(d.status)}]`;
    return `<option value="${esc(d.drawing_id)}" data-label="${label}">${label}</option>`;
  }).join("") || '<option value="">（无匹配图纸）</option>';
  if (cur && [...drawSel.options].some((o) => o.value === cur)) {
    drawSel.value = cur;
  }
  syncTraceDrawingMarks();
}

function applyOverlayForDataTab(view, opts) {
  if (!view) return;
  const useGt = state.traceDataTab === "gt";
  const ov = useGt && view.gt_overlay ? view.gt_overlay : view.overlay;
  let items = (ov && ov.items) || [];
  const filt = traceFilterValues();
  // 审核页：按页卡(送审/未送审)与筛选收窄叠加框
  if (view.panel === "audit" && state.traceDataTab !== "gt") {
    let rows = filterAuditRowsForTrace(view.pred_rows || (view.pred && view.pred.rows) || []);
    const split = splitAuditRowsBySkip(rows);
    rows = state.traceDataTab === "skip" ? split.skipped : split.audited;
    if (hasActiveTraceFilters(filt) || state.traceDataTab === "skip" || state.traceDataTab === "pred") {
      const ids = new Set();
      rows.forEach((r) => {
        (r.details || []).forEach((d) => { if (d.id) ids.add(d.id); });
        if (r.id) ids.add(r.id);
      });
      items = ids.size ? items.filter((it) => ids.has(it.id) || ids.has(it.parent_id)) : [];
    }
  } else if (view.panel === "audit" && hasActiveTraceFilters(filt)) {
    const rows = filterAuditRowsForTrace(view.pred_rows || (view.pred && view.pred.rows) || []);
    const ids = new Set();
    rows.forEach((r) => {
      (r.details || []).forEach((d) => { if (d.id) ids.add(d.id); });
      if (r.id) ids.add(r.id);
    });
    items = ids.size ? items.filter((it) => ids.has(it.id) || ids.has(it.parent_id)) : [];
  }
  TraceViz.setItems(items, { keepSelection: !!(opts && opts.keepSelection) });
  $("trace-overlay-count").textContent = `${items.length} 个叠加框 · 滚轮缩放 · 拖拽 · 点击互相对应`;
}

async function loadTrace(opts) {
  const runId = $("trace-run").value;
  const drawingId = $("trace-drawing").value;
  if (!runId || !drawingId) return;
  // 同图更新真值可保留视图；图纸栏换图必须重置为正常适应窗口
  const sameDrawing = !!(state.trace && String(state.trace.drawing_id) === String(drawingId));
  const preserveView = !!(opts && opts.preserveView) && sameDrawing;
  syncTraceDrawingMarks();
  scheduleSaveUiState();

  // 取消上一张图未完成的 trace，避免换 Run 后再换图时请求堆积卡顿
  if (state._loadTraceAbort) {
    try { state._loadTraceAbort.abort(); } catch (_) { /* ignore */ }
  }
  const ac = new AbortController();
  state._loadTraceAbort = ac;
  const seq = (state._loadTraceSeq = (state._loadTraceSeq || 0) + 1);

  let payload;
  try {
    payload = await api(
      `/api/runs/${runId}/drawings/${encodeURIComponent(drawingId)}/trace`,
      { signal: ac.signal },
    );
  } catch (e) {
    if (e && (e.name === "AbortError" || /abort/i.test(String(e.message || "")))) return;
    throw e;
  }
  if (seq !== state._loadTraceSeq) return;

  state.trace = payload;
  if (!state.traceStageId || !(state.trace.stage_views || []).some((v) => v.id === state.traceStageId)) {
    state.traceStageId = (state.trace.stage_views && state.trace.stage_views[0] && state.trace.stage_views[0].id) || "layout";
  }
  renderTraceWorkspace(state.trace, { preserveCamera: preserveView });
  if (!preserveView) {
    requestAnimationFrame(() => {
      try { TraceViz.fit(); } catch (_) { /* ignore */ }
    });
  }
  // 换图只展示正确率缓存，避免每次打全量 gtc-accuracy
  refreshRunAccuracy({ soft: true }).catch(() => {});
}

function renderCoverage(cov) {
  if (!cov || !cov.rows) {
    $("ds-coverage").innerHTML = '<span class="muted">无数据</span>';
    return;
  }
  const keys = cov.keys || ["A", "B", "C", "D", "E", "F", "G"];
  let html = `<table class="matrix"><thead><tr><th>drawing</th>${keys.map((k) => `<th>GT-${k}</th>`).join("")}</tr></thead><tbody>`;
  cov.rows.forEach((row) => {
    html += `<tr><td><code>${esc(row.drawing_id)}</code></td>`;
    keys.forEach((k) => {
      const f = (row.gt || {})[k] || {};
      const ok = f.present;
      html += `<td class="${ok ? "cell-ok" : "cell-miss"}">${ok ? (k === "C" ? f.count : "✓") : "—"}</td>`;
    });
    html += "</tr>";
  });
  html += "</tbody></table>";
  const s = cov.summary || {};
  html += `<p class="hint">覆盖：${keys.map((k) => `GT-${k} ${(s[k] && s[k].drawings_with_gt) || 0}/${cov.rows.length}`).join(" · ")}</p>`;
  $("ds-coverage").innerHTML = html;
}

async function refreshDatasets() {
  state.datasets = await api("/api/datasets");
  const list = $("ds-list");
  list.innerHTML = "";
  state.datasets.forEach((d) => {
    const el = document.createElement("div");
    el.className = "item" + (state.selectedDataset === d.dataset_id ? " active" : "");
    el.innerHTML = `<div class="t">${esc(d.name || d.dataset_id)}</div>
      <div class="m"><code>${esc(d.dataset_id)}</code> · ${esc(d.description || "—")} · 图纸 ${d.drawing_count}</div>`;
    el.onclick = () => showDataset(d.dataset_id);
    list.appendChild(el);
  });
  fillDatasetSelects();
  const rid = $("run-dataset") && $("run-dataset").value;
  if (rid) {
    refreshParseCache(rid).catch(() => {});
    refreshGtCoverage(rid).catch(() => {});
  }
}

async function showDataset(id) {
  state.selectedDataset = id;
  const detail = await api(`/api/datasets/${id}`);
  const cov = detail.coverage || await api(`/api/datasets/${id}/coverage`);
  renderCoverage(cov);
  const rows = (detail.drawings || []).map((d) => {
    const gt = d.gt || {};
    const gtBadges = ["A", "B", "C", "D", "E", "F", "G"].map((k) => {
      const ok = gt[k] && gt[k].present;
      return `<button class="gt-chip ${ok ? "on" : "off"}" data-del-gt="${esc(d.drawing_id)}" data-gk="${k}" title="${ok ? "点击删除 GT-" + k : "无 GT-" + k}">${k}</button>`;
    }).join("");
    return `<div class="drawing-row">
      <div><code>${esc(d.drawing_id)}</code> · ${esc(d.original_filename || d.source_file)}
        · ${d.source_exists ? "源OK" : "缺源"}</div>
      <div class="gt-chips">${gtBadges}</div>
      <button class="ghost danger" data-del-dwg="${esc(d.drawing_id)}">删除图纸</button>
    </div>`;
  }).join("");
  $("ds-detail").innerHTML = `<div class="ds-edit-box">
      <div class="row" style="justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap">
        <div>
          <strong id="ds-view-name">${esc(detail.name || detail.dataset_id)}</strong>
          <span class="muted"> · id <code>${esc(detail.dataset_id)}</code> · v${esc(detail.version)}</span>
        </div>
        <div class="row" style="gap:0.35rem">
          <button class="ghost" type="button" id="btn-edit-ds">编辑名称/描述</button>
          <button class="ghost danger" id="btn-del-ds">删除整个数据集</button>
        </div>
      </div>
      <p class="muted" id="ds-view-desc">${esc(detail.description || "（无描述）")}</p>
      <div id="ds-edit-form" class="ds-edit-form" hidden>
        <label>展示名称 <input id="ds-edit-name" type="text" value="${esc(detail.name || detail.dataset_id)}" /></label>
        <label>描述 <input id="ds-edit-desc" type="text" value="${esc(detail.description || "")}" /></label>
        <div class="row" style="gap:0.35rem;margin-top:0.35rem">
          <button type="button" id="btn-save-ds">保存</button>
          <button class="ghost" type="button" id="btn-cancel-ds">取消</button>
        </div>
        <p class="hint">目录 ID（<code>${esc(detail.dataset_id)}</code>）不变；仅改列表展示名与描述。</p>
      </div>
    </div>
    ${rows || "<p class='muted'>（无图纸）</p>"}`;
  const editBtn = $("btn-edit-ds");
  const editForm = $("ds-edit-form");
  const cancelBtn = $("btn-cancel-ds");
  const saveBtn = $("btn-save-ds");
  if (editBtn && editForm) {
    editBtn.onclick = () => { editForm.hidden = false; };
  }
  if (cancelBtn && editForm) {
    cancelBtn.onclick = () => { editForm.hidden = true; };
  }
  if (saveBtn) {
    saveBtn.onclick = async () => {
      const name = ($("ds-edit-name") && $("ds-edit-name").value || "").trim();
      const description = ($("ds-edit-desc") && $("ds-edit-desc").value) || "";
      if (!name) return alert("名称不能为空");
      try {
        await api(`/api/datasets/${encodeURIComponent(id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, description }),
        });
        await refreshDatasets();
        await showDataset(id);
      } catch (e) { alert(e.message); }
    };
  }
  const delDs = $("btn-del-ds");
  if (delDs) {
    delDs.onclick = async () => {
      if (!confirm(`确认删除数据集 ${id}？不可恢复`)) return;
      try {
        await api(`/api/datasets/${id}`, { method: "DELETE" });
        state.selectedDataset = null;
        $("ds-detail").innerHTML = "";
        $("ds-coverage").innerHTML = "";
        await refreshDatasets();
      } catch (e) { alert(e.message); }
    };
  }
  $("ds-detail").querySelectorAll("[data-del-dwg]").forEach((btn) => {
    btn.onclick = async () => {
      const did = btn.getAttribute("data-del-dwg");
      if (!confirm(
        `删除图纸 ${did}？\n\n将同时从本数据集、相关实验 Run、链路溯源与单节点校验中抹除该图（不可恢复）。`
      )) return;
      try {
        const r = await api(
          `/api/datasets/${id}/drawings/${encodeURIComponent(did)}?cascade=true`,
          { method: "DELETE" }
        );
        const pr = (r && r.purged) || {};
        const nRun = (pr.runs || []).length;
        const nNc = (pr.node_checks || []).length;
        if (nRun || nNc) {
          alert(`已删除 ${did}\n同步抹除：Run ${nRun} 处 · 单节点校验 ${nNc} 处`);
        }
        await showDataset(id);
      } catch (e) { alert(e.message); }
    };
  });
  $("ds-detail").querySelectorAll("[data-del-gt].on").forEach((btn) => {
    btn.onclick = async () => {
      const did = btn.getAttribute("data-del-gt");
      const gk = btn.getAttribute("data-gk");
      if (!confirm(`删除 ${did} 的 GT-${gk}？`)) return;
      try {
        await api(`/api/datasets/${id}/drawings/${encodeURIComponent(did)}/gt/${gk}`, { method: "DELETE" });
        await showDataset(id);
      } catch (e) { alert(e.message); }
    };
  });
  await refreshDatasets();
}

function appendFiles(fd, field, inputId) {
  const el = $(inputId);
  if (!el) return;
  Array.from(el.files || []).forEach((f) => fd.append(field, f, f.name));
}

function collectFolderAsFiles(inputId) {
  return Array.from(($(inputId) && $(inputId).files) || []);
}

function appendGtSlots(fd, prefix) {
  (state.gtSlots || []).forEach((s) => {
    appendFiles(fd, `gt_${s.key.toLowerCase()}`, `${prefix}-gt-${s.key.toLowerCase()}`);
  });
}

function setUploadProgress(ids, { pct = null, text = "", indeterminate = false, show = true } = {}) {
  const wrap = $(ids.wrap);
  const fill = $(ids.fill);
  const label = $(ids.text);
  if (!wrap || !fill || !label) return;
  wrap.classList.toggle("hidden", !show);
  fill.classList.toggle("indeterminate", !!indeterminate);
  if (indeterminate) {
    fill.style.width = "35%";
  } else if (pct != null) {
    fill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
  }
  label.textContent = text || "";
}

function uploadFormData(url, fd, progressIds) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.responseType = "json";
    setUploadProgress(progressIds, { pct: 0, text: "开始上传…", show: true });
    xhr.upload.onprogress = (ev) => {
      if (!ev.lengthComputable) {
        setUploadProgress(progressIds, { indeterminate: true, text: "上传中…", show: true });
        return;
      }
      const pct = Math.round((ev.loaded / ev.total) * 100);
      const mb = (n) => (n / (1024 * 1024)).toFixed(1);
      setUploadProgress(progressIds, {
        pct,
        text: `上传 ${pct}%（${mb(ev.loaded)} / ${mb(ev.total)} MB）`,
        show: true,
      });
    };
    xhr.upload.onload = () => {
      setUploadProgress(progressIds, {
        pct: 100,
        indeterminate: true,
        text: "上传完成，服务端处理中…",
        show: true,
      });
    };
    xhr.onload = () => {
      let data = xhr.response;
      if (data == null || typeof data === "string") {
        try {
          data = JSON.parse(xhr.responseText || "{}");
        } catch {
          data = { detail: xhr.responseText || xhr.statusText };
        }
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        setUploadProgress(progressIds, { pct: 100, text: "完成", show: true });
        resolve(data);
        return;
      }
      const detail = (data && data.detail) || xhr.statusText || `HTTP ${xhr.status}`;
      reject(new Error(typeof detail === "string" ? detail : JSON.stringify(detail)));
    };
    xhr.onerror = () => reject(new Error("网络错误，上传失败"));
    xhr.send(fd);
  });
}

$("btn-ds-bundle-create").onclick = async () => {
  const id = $("ds-id").value.trim();
  if (!id) return alert("请填写数据集 ID");
  const fd = new FormData();
  fd.append("dataset_id", id);
  fd.append("description", $("ds-desc").value.trim());
  appendFiles(fd, "drawings", "ds-drawings");
  collectFolderAsFiles("ds-folder").forEach((f) => fd.append("files", f, f.name));
  appendGtSlots(fd, "ds");
  const prog = { wrap: "ds-upload-progress", fill: "ds-upload-fill", text: "ds-upload-text" };
  const btn = $("btn-ds-bundle-create");
  if (btn) btn.disabled = true;
  try {
    const data = await uploadFormData("/api/datasets/bundle", fd, prog);
    const msg = `创建成功：图纸 +${(data.added_drawings || []).length}，真值关联 ${(data.attached_gt || []).length}`
      + (data.unmatched_gt && data.unmatched_gt.length ? `\n未关联: ${data.unmatched_gt.join(", ")}` : "");
    alert(msg);
    await showDataset(data.dataset_id);
  } catch (e) {
    setUploadProgress(prog, { pct: 0, text: `失败：${e.message}`, show: true });
    alert(e.message);
  } finally {
    if (btn) btn.disabled = false;
    setTimeout(() => setUploadProgress(prog, { show: false }), 2500);
  }
};

$("btn-ds-bundle-add").onclick = async () => {
  const id = $("ds-upload-target").value;
  if (!id) return alert("请选择目标数据集");
  const fd = new FormData();
  appendFiles(fd, "drawings", "ds-add-drawings");
  collectFolderAsFiles("ds-add-folder").forEach((f) => fd.append("files", f, f.name));
  appendGtSlots(fd, "add");
  const prog = { wrap: "ds-add-upload-progress", fill: "ds-add-upload-fill", text: "ds-add-upload-text" };
  const btn = $("btn-ds-bundle-add");
  if (btn) btn.disabled = true;
  try {
    const data = await uploadFormData(`/api/datasets/${encodeURIComponent(id)}/bundle`, fd, prog);
    alert(`追加完成：图纸 +${(data.added_drawings || []).length}，真值 ${(data.attached_gt || []).length}`
      + (data.unmatched_gt && data.unmatched_gt.length ? `\n未关联: ${data.unmatched_gt.join(", ")}` : ""));
    await showDataset(id);
  } catch (e) {
    setUploadProgress(prog, { pct: 0, text: `失败：${e.message}`, show: true });
    alert(e.message);
  } finally {
    if (btn) btn.disabled = false;
    setTimeout(() => setUploadProgress(prog, { show: false }), 2500);
  }
};

function summarizeGtReplace(data) {
  const attached = data.attached_gt || [];
  const replaced = data.replaced_gt || attached.filter((x) => x && x.replaced);
  const remaps = attached.map((x) => x && x.table_tags_remap).filter(Boolean);
  const dropped = remaps.reduce((n, s) => n + (s.dropped_n || 0), 0);
  const unmatchedNew = remaps.reduce((n, s) => n + (s.unmatched_new_n || 0), 0);
  let msg = `替换完成：覆盖 ${replaced.length}，写入 ${attached.length}`;
  if (data.unmatched_gt && data.unmatched_gt.length) {
    msg += `\n未关联: ${data.unmatched_gt.join(", ")}`;
  }
  if (dropped || unmatchedNew) {
    msg += `\nGT-A 打标迁移：丢弃 ${dropped} 个旧框，新增未打标 ${unmatchedNew} 个（请到溯源核对 table 打标）`;
  }
  msg += "\n请到「B 实验 Run」用同一数据集重跑；旧 Run 不会自动更新。";
  return msg;
}

const btnReplace = $("btn-ds-gt-replace");
if (btnReplace) {
  btnReplace.onclick = async () => {
    const id = $("ds-replace-target").value;
    if (!id) return alert("请选择目标数据集");
    const fd = new FormData();
    collectFolderAsFiles("ds-replace-folder").forEach((f) => fd.append("files", f, f.name));
    appendGtSlots(fd, "replace");
    const prog = { wrap: "ds-replace-upload-progress", fill: "ds-replace-upload-fill", text: "ds-replace-upload-text" };
    btnReplace.disabled = true;
    try {
      const data = await uploadFormData(`/api/datasets/${encodeURIComponent(id)}/replace-gt`, fd, prog);
      alert(summarizeGtReplace(data));
      await showDataset(id);
    } catch (e) {
      setUploadProgress(prog, { pct: 0, text: `失败：${e.message}`, show: true });
      alert(e.message);
    } finally {
      btnReplace.disabled = false;
      setTimeout(() => setUploadProgress(prog, { show: false }), 2500);
    }
  };
}

$("btn-ds-refresh").onclick = () => refreshDatasets().catch((e) => alert(e.message));

/* Runs */
async function refreshPackages() {
  try {
    state.packages = await api("/api/rule-packages");
    state.rules = await api("/api/rules");
  } catch (e) {
    $("run-packages").innerHTML = `<p class="hint">无法拉取规则包: ${esc(e.message)}</p>`;
    return;
  }
  $("run-packages").innerHTML = state.packages.map((p) =>
    `<label><input type="checkbox" value="${esc(p.package_id)}" data-name="${esc(p.name || p.package_id)}" /> ${esc(p.name || p.package_id)}</label>`
  ).join("") || "<p class='hint'>无规则包</p>";
  $("run-packages").querySelectorAll("input[type=checkbox]").forEach((el) => {
    el.onchange = () => updateParseTrackOptions();
  });
  updateParseTrackOptions();
}

function selectedPackagePayload() {
  const checked = Array.from($("run-packages").querySelectorAll("input:checked"));
  return {
    package_ids: checked.map((x) => x.value),
    package_names: checked.map((x) => x.getAttribute("data-name") || x.value),
  };
}

function detectPackageTrackNeeds(packageIds) {
  const rules = state.rules || [];
  let needText = false;
  let needAnn = false;
  const pkgSet = new Set(packageIds || []);
  const all = pkgSet.has("all_rules");
  rules.forEach((r) => {
    if (!r || r.enabled === false) return;
    const pids = Array.isArray(r.package_ids) && r.package_ids.length
      ? r.package_ids
      : [r.package_id || "all_rules"];
    if (!all && !pids.some((pid) => pkgSet.has(pid))) return;
    const rt = String(r.rule_type || "").toUpperCase();
    if (rt.includes("TEXT")) needText = true;
    if (rt.includes("ANNOTATION")) needAnn = true;
  });
  return { needText, needAnn };
}

function updateParseTrackOptions() {
  const box = $("run-parse-tracks");
  if (!box) return;
  const { package_ids } = selectedPackagePayload();
  if (!package_ids.length) {
    box.className = "parse-tracks muted";
    box.innerHTML = "选择规则包后显示解析范围";
    updateReuseParseUi();
    return;
  }
  const { needText, needAnn } = detectPackageTrackNeeds(package_ids);
  const bits = [];
  if (needText) bits.push("文本类规则");
  if (needAnn) bits.push("标注类规则");
  let html = `<div class="parse-tracks-head"><strong>解析范围</strong>`
    + `<span class="muted"> · 已检测：${bits.join(" + ") || "无启用规则"}</span></div>`;
  if (needText && !needAnn) {
    html += `<label class="parse-opt"><input type="radio" name="parse-tracks" value="text" checked /> 仅解析文本区域 <span class="muted">（推荐，跳过标注预跑）</span></label>`;
    html += `<label class="parse-opt"><input type="radio" name="parse-tracks" value="text,annotation" /> 文本 + 标注预跑 <span class="muted">（费 VLM，便于换规则复审）</span></label>`;
  } else if (needAnn && !needText) {
    html += `<label class="parse-opt"><input type="radio" name="parse-tracks" value="annotation" checked /> 仅解析标注信息 <span class="muted">（推荐，跳过文本预跑）</span></label>`;
    html += `<label class="parse-opt"><input type="radio" name="parse-tracks" value="text,annotation" /> 标注 + 文本预跑 <span class="muted">（费 VLM）</span></label>`;
  } else if (needText && needAnn) {
    html += `<label class="parse-opt"><input type="radio" name="parse-tracks" value="text,annotation" checked /> 解析文本 + 标注 <span class="muted">（规则同时需要两轨）</span></label>`;
  } else {
    html += `<p class="hint">所选规则包未识别到文本/标注类型</p>`;
  }
  box.className = "parse-tracks";
  box.innerHTML = html;
  updateReuseParseUi();
  updateAuditSourceUi();
}

function selectedParseTracks() {
  const el = document.querySelector('input[name="parse-tracks"]:checked');
  if (!el) return null;
  return String(el.value || "").split(",").map((x) => x.trim()).filter(Boolean);
}

async function refreshParseCache(datasetId, sourceRunId) {
  const box = $("run-parse-cache");
  if (!box) return;
  if (!datasetId) {
    state.parseCache = null;
    state.parseSourceRunId = "";
    box.className = "parse-cache muted";
    box.innerHTML = "选择数据集后检测解析缓存";
    return;
  }
  box.className = "parse-cache muted";
  box.innerHTML = "正在检测解析缓存…";
  try {
    let url = `/api/datasets/${encodeURIComponent(datasetId)}/parse-cache`;
    const pin = String(sourceRunId || state.parseSourceRunId || "").trim();
    if (pin) url += `?source_run_id=${encodeURIComponent(pin)}`;
    state.parseCache = await api(url);
    if (!pin && state.parseCache && state.parseCache.selected_source_run_id) {
      state.parseSourceRunId = String(state.parseCache.selected_source_run_id);
    }
  } catch (e) {
    state.parseCache = null;
    box.className = "parse-cache muted";
    box.innerHTML = `解析缓存检测失败：${esc(e.message)}`;
    return;
  }
  updateReuseParseUi();
}

function updateReuseParseUi() {
  const box = $("run-parse-cache");
  if (!box) return;
  const cache = state.parseCache;
  const datasetId = $("run-dataset") && $("run-dataset").value;
  if (!datasetId) {
    box.className = "parse-cache muted";
    box.innerHTML = "选择数据集后检测解析缓存";
    return;
  }
  if (!cache) {
    box.className = "parse-cache muted";
    box.innerHTML = "正在检测解析缓存…";
    return;
  }
  const total = cache.total_drawings || 0;
  const textN = cache.text_cached || 0;
  const annN = cache.annotation_cached || 0;
  const sources = Array.isArray(cache.parse_sources) ? cache.parse_sources : [];
  const selectedId = String(
    state.parseSourceRunId
    || cache.selected_source_run_id
    || (sources[0] && sources[0].run_id)
    || ""
  ).trim();
  const { package_ids } = selectedPackagePayload();
  const { needText, needAnn } = detectPackageTrackNeeds(package_ids);
  const drawings = Object.values(cache.drawings || {});
  const reusableN = drawings.filter((d) =>
    (!needText || d.text_ok) && (!needAnn || d.ann_ok) && (needText || needAnn)
  ).length;
  const canReuse = package_ids.length > 0 && reusableN > 0;
  let tip = "";
  if (!package_ids.length) {
    tip = "选择规则包后可判断能否复用";
  } else if (!(needText || needAnn)) {
    tip = "所选规则包未识别到文本/标注类型";
  } else if (reusableN === 0) {
    tip = needText && needAnn
      ? "无同时具备文本+标注缓存的图纸，将全量跑解析"
      : (needText ? "无可用文本缓存，将全量跑解析" : "无可用标注缓存，将全量跑解析");
  } else if (reusableN < total) {
    tip = `约 ${reusableN}/${total} 张可跳过解析仅审核；其余自动回退全量`;
  } else {
    tip = "可跳过解析，仅重新审核（同数据集换标题栏/明细栏等细规则包）";
  }
  const checked = canReuse && selectedAuditSource() === "pred" ? " checked" : "";
  const disabled = canReuse && selectedAuditSource() === "pred" ? "" : " disabled";
  const selectDisabled = sources.length && selectedAuditSource() === "pred" ? "" : " disabled";
  const opts = sources.length
    ? sources.map((s) => {
      const rid = String((s && s.run_id) || "");
      const name = String((s && s.name) || rid);
      const kind = s && s.is_full_parse ? "全量解析" : "复用派生";
      const m = (s && s.model && typeof s.model === "object") ? s.model : {};
      const modelLabel = String(m.vlm_model || m.llm_model || "").trim();
      const n = Number((s && s.usable_drawings) || 0);
      const label = `${name} · ${kind}${modelLabel ? ` · ${modelLabel}` : ""} · ${n}张`;
      const sel = rid === selectedId ? " selected" : "";
      return `<option value="${esc(rid)}"${sel}>${esc(label)}</option>`;
    }).join("")
    : `<option value="">暂无可用解析源</option>`;
  box.className = "parse-cache";
  box.innerHTML = `<div class="parse-cache-head"><strong>解析缓存</strong>`
    + `<span class="muted"> · 文本 ${textN}/${total} · 标注 ${annN}/${total}`
    + ` · 可复用 ${reusableN}/${total}</span></div>`
    + `<label class="parse-opt parse-source-row">解析来源 `
    + `<select id="run-parse-source"${selectDisabled}>${opts}</select></label>`
    + `<label class="parse-opt"><input type="checkbox" id="run-reuse-parse"${checked}${disabled} /> `
    + `复用解析缓存（仅重新审核）</label>`
    + `<p class="hint">${esc(tip)}</p>`;
  const sel = $("run-parse-source");
  if (sel && !sel.disabled) {
    sel.onchange = () => {
      const next = String(sel.value || "").trim();
      state.parseSourceRunId = next;
      refreshParseCache(datasetId, next).catch(() => {});
    };
  }
}

function selectedReuseParse() {
  const src = selectedAuditSource();
  if (src === "gt_e" || src === "gt_ann") return false;
  const el = $("run-reuse-parse");
  return Boolean(el && el.checked && !el.disabled);
}

function selectedParseSourceRunId() {
  if (!selectedReuseParse()) return "";
  const el = $("run-parse-source");
  if (el && el.value) return String(el.value).trim();
  return String(state.parseSourceRunId || "").trim();
}

function selectedAuditSource() {
  const checked = document.querySelector('input[name="run-audit-source"]:checked');
  if (checked && checked.value) return String(checked.value);
  // 兼容旧 checkbox
  const el = $("run-audit-gt-e");
  return (el && el.checked) ? "gt_e" : "pred";
}

async function refreshGtCoverage(datasetId) {
  const box = $("run-audit-source");
  if (!box) return;
  if (!datasetId) {
    state.gtCoverage = null;
    box.className = "audit-source muted";
    box.innerHTML = "选择数据集后可开真值送审";
    return;
  }
  box.className = "audit-source muted";
  box.innerHTML = "正在读取真值覆盖…";
  try {
    state.gtCoverage = await api(`/api/datasets/${encodeURIComponent(datasetId)}/coverage`);
  } catch (e) {
    state.gtCoverage = null;
    box.className = "audit-source muted";
    box.innerHTML = `真值覆盖读取失败：${esc(e.message)}`;
    return;
  }
  updateAuditSourceUi();
}

function updateAuditSourceUi() {
  const box = $("run-audit-source");
  if (!box) return;
  const cov = state.gtCoverage;
  const datasetId = $("run-dataset") && $("run-dataset").value;
  if (!datasetId) {
    box.className = "audit-source muted";
    box.innerHTML = "选择数据集后可开真值送审";
    return;
  }
  if (!cov) {
    box.className = "audit-source muted";
    box.innerHTML = "正在读取真值覆盖…";
    return;
  }
  const summary = cov.summary || {};
  const n = Number((summary.E && summary.E.drawing_count) || (summary.A && summary.A.drawing_count) || 0);
  const aN = Number((summary.A && summary.A.drawings_with_gt) || 0);
  const tN = Number((summary.T && summary.T.drawings_with_gt) || 0);
  const eN = Number((summary.E && summary.E.drawings_with_gt) || 0);
  const cN = Number((summary.C && summary.C.drawings_with_gt) || 0);
  const annPackN = Number((summary.ANN_PARSE && summary.ANN_PARSE.drawings_with_gt) || 0);
  const bN = Number((summary.B && summary.B.drawings_with_gt) || 0);
  const { package_ids } = selectedPackagePayload();
  const { needText, needAnn } = detectPackageTrackNeeds(package_ids);
  const canText = eN > 0 && package_ids.length > 0 && needText;
  const canAnn = annPackN > 0 && package_ids.length > 0 && needAnn;
  const prev = selectedAuditSource();
  let tip = "推理跑全链路；真值送审只评审核模块，不会覆盖已有 GT-C。";
  if (!package_ids.length) tip = "选择规则包后可判断能否真值送审";
  else if (!needText && !needAnn) tip = "当前规则包没有文本/标注类规则";
  else {
    const bits = [];
    if (needText) bits.push(canText ? `文本送审约 ${eN}/${n} 张` : "文本送审需 GT-E");
    if (needAnn) bits.push(canAnn ? `标注送审约 ${annPackN}/${n} 张` : "标注送审需全量包 _annotation_parse");
    tip = bits.join("；") + "。未标 GT-C 请到链路溯源补标。";
  }
  const selPred = prev === "pred" || (!canText && !canAnn) || (prev === "gt_e" && !canText) || (prev === "gt_ann" && !canAnn);
  const selText = prev === "gt_e" && canText;
  const selAnn = prev === "gt_ann" && canAnn;
  box.className = "audit-source";
  box.innerHTML = `<div class="parse-cache-head"><strong>送审模式</strong>`
    + `<span class="muted"> · 版面 ${aN}/${n} · 打标 ${tN}/${n} · 字段 ${eN}/${n}`
    + ` · 标注包 ${annPackN}/${n}（B ${bN}） · 审核 ${cN}/${n}</span></div>`
    + `<label class="parse-opt"><input type="radio" name="run-audit-source" value="pred"${selPred ? " checked" : ""} /> 全链路推理</label>`
    + `<label class="parse-opt"><input type="radio" name="run-audit-source" value="gt_e"${canText ? "" : " disabled"}${selText ? " checked" : ""} /> `
    + `文本真值送审（吃 GT-E）</label>`
    + `<label class="parse-opt"><input type="radio" name="run-audit-source" value="gt_ann"${canAnn ? "" : " disabled"}${selAnn ? " checked" : ""} /> `
    + `标注真值送审（吃标注全量包）</label>`
    + `<p class="hint">${esc(tip)}</p>`;
  box.querySelectorAll('input[name="run-audit-source"]').forEach((el) => {
    el.onchange = () => {
      const reuse = $("run-reuse-parse");
      const src = selectedAuditSource();
      if ((src === "gt_e" || src === "gt_ann") && reuse) {
        reuse.checked = false;
        reuse.disabled = true;
      } else {
        updateReuseParseUi();
      }
    };
  });
}

async function refreshRuns() {
  state.runs = await api("/api/runs");
  const list = $("run-list");
  list.innerHTML = "";
  state.runs.forEach((r) => {
    const el = document.createElement("div");
    el.className = "item" + (state.selectedRun === r.run_id ? " active" : "");
    const prog = r.progress || {};
    const lat = r.latency || {};
    const pkgs = (r.package_names && r.package_names.length)
      ? r.package_names.join("+")
      : (r.package_ids || []).join("+");
    const m = r.model || {};
    const modelBits = [
      m.provider_id || "",
      m.vlm_model || m.llm_model || "",
    ].filter(Boolean).join(" / ");
    const modeBadge = r.audit_source === "gt_e"
      ? ' <span class="badge gt-e-audit">文本真值送审</span>'
      : (r.audit_source === "gt_ann"
        ? ' <span class="badge gt-e-audit">标注真值送审</span>'
        : "");
    const stUp = String(r.status || "").toUpperCase();
    const canNcTag = stUp === "DONE" || stUp === "PARTIAL";
    const created = String(r.created_at || "").replace("T", " ").replace("Z", "");
    el.innerHTML = `<div class="t">${esc(r.name || r.run_id)}${modeBadge}</div>
      <div class="m">${esc(r.status)} · 数据集 ${esc(r.dataset_id)} · 规则包 ${esc(pkgs || "—")}
      ${modelBits ? ` · ${esc(modelBits)}` : ""}
      · ${prog.done || 0}/${prog.total || 0}
      ${lat.p50 != null ? ` · P50=${lat.p50}s` : ""}
      · 创建 ${esc(created || "—")}</div>
      <div class="item-actions">
        <button class="ghost" data-nc-tag="${esc(r.run_id)}" ${canNcTag ? "" : "disabled "}title="旁路仅重跑打标并对比 GT-T">打标校验</button>
        <button class="ghost" data-rerun="${esc(r.run_id)}">重跑</button>
        <button class="ghost" data-ren-run="${esc(r.run_id)}" title="重命名此 Run">重命名</button>
        <button class="ghost danger" data-del-run="${esc(r.run_id)}">删除</button>
      </div>`;
    el.onclick = (ev) => {
      if (ev.target.closest("[data-del-run], [data-rerun], [data-nc-tag], [data-ren-run]")) return;
      selectRun(r.run_id);
    };
    const delBtn = el.querySelector("[data-del-run]");
    if (delBtn) {
      delBtn.onclick = async (ev) => {
        ev.stopPropagation();
        await deleteRun(r.run_id);
      };
    }
    const rerunBtn = el.querySelector("[data-rerun]");
    if (rerunBtn) {
      rerunBtn.onclick = async (ev) => {
        ev.stopPropagation();
        await rerunRun(r.run_id);
      };
    }
    const renBtn = el.querySelector("[data-ren-run]");
    if (renBtn) {
      renBtn.onclick = async (ev) => {
        ev.stopPropagation();
        await renameRun(r.run_id);
      };
    }
    const ncBtn = el.querySelector("[data-nc-tag]");
    if (ncBtn) {
      ncBtn.onclick = async (ev) => {
        ev.stopPropagation();
        await startNodeCheckFromRun(r.run_id);
      };
    }
    list.appendChild(el);
  });
  fillRunSelects();
}

async function renameRun(runId) {
  const run = (state.runs || []).find((r) => r.run_id === runId);
  const cur = (run && (run.name || run.run_id)) || runId;
  const next = prompt("重命名 Run（仅改展示名，不改 run_id）", cur);
  if (next == null) return;
  if (!String(next).trim()) {
    alert("名称不能为空");
    return;
  }
  try {
    await api(`/api/runs/${encodeURIComponent(runId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: String(next).trim() }),
    });
    await refreshRuns();
    if (state.selectedRun === runId) {
      await selectRun(runId);
    }
  } catch (e) {
    alert(e.message || String(e));
  }
}

async function deleteRun(runId) {
  const run = (state.runs || []).find((r) => r.run_id === runId);
  const label = (run && (run.name || run.run_id)) || runId;
  if (!confirm(`确认删除 Run「${label}」？不可恢复`)) return;
  try {
    await api(`/api/runs/${encodeURIComponent(runId)}`, { method: "DELETE" });
    if (state.selectedRun === runId) {
      state.selectedRun = null;
      $("run-log").textContent = "";
      $("run-latency").textContent = "";
      const board = $("run-pipeline-board");
      if (board) board.innerHTML = '<span class="muted">选择 Run 查看流程进度</span>';
    }
    await refreshRuns();
  } catch (e) { alert(e.message); }
}

function ncStatusClass(status) {
  const s = String(status || "").toUpperCase();
  if (s === "DONE") return "nc-status-done";
  if (s === "RUNNING") return "nc-status-running";
  if (s === "PENDING") return "nc-status-pending";
  if (s === "PARTIAL") return "nc-status-partial";
  if (s === "FAILED") return "nc-status-failed";
  if (s === "SKIPPED_NO_GT" || s.startsWith("SKIP")) return "nc-status-skip";
  return "nc-status-skip";
}

function ncRunLabel(c) {
  return String((c && (c.source_run_name || c.source_run_id)) || "—");
}

function ncCheckTitle(c) {
  const custom = String((c && c.display_name) || "").trim();
  if (custom) return custom;
  const kind = String((c && c.kind) || "").trim();
  const prefix = kind === "text_fields" ? "结构化校验" : "打标校验";
  return `${prefix} · ${ncRunLabel(c)}`;
}

function ncPct(n, d) {
  const a = Number(n) || 0;
  const b = Number(d) || 0;
  if (!b) return 0;
  return Math.max(0, Math.min(100, Math.round((a / b) * 1000) / 10));
}

function ncFmtRate(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `${Math.round(Number(v) * 1000) / 10}%`;
}

function ncFmtDuration(sec) {
  if (sec == null || Number.isNaN(Number(sec))) return "—";
  const n = Math.max(0, Number(sec));
  if (n < 60) return `${Math.round(n * 10) / 10}s`;
  const m = Math.floor(n / 60);
  const s = Math.round(n % 60);
  if (m < 60) return `${m}m ${s}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

function ncHistoryItemHtml(c) {
  const prog = c.progress || {};
  const done = Number(prog.done) || 0;
  const total = Number(prog.total) || 0;
  const pct = total ? ncPct(done, total) : (String(c.status).toUpperCase() === "DONE" ? 100 : 0);
  const running = ["RUNNING", "PENDING"].includes(String(c.status || "").toUpperCase());
  const barCls = running && !total ? "nc-mini-bar indeterminate" : "nc-mini-bar";
  const title = ncCheckTitle(c);
  const when = String(c.created_at || "").replace("T", " ").replace("Z", "");
  const dur = c.duration_sec != null
    ? ` · 耗时 ${ncFmtDuration(c.duration_sec)}${c.duration_live ? "…" : ""}`
    : "";
  const rerunDisabled = running ? " disabled" : "";
  const rerunTitle = String(c.kind || "") === "text_fields"
    ? "按整图 F1 分档选择性重跑结构化抽取"
    : "按判定类型选择性重跑打标";
  return `<span class="nc-item-actions">
      <button type="button" class="ghost xs" data-nc-rerun="${esc(c.check_id)}" title="${esc(rerunTitle)}"${rerunDisabled}>重跑</button>
      <button type="button" class="ghost xs" data-nc-ren="${esc(c.check_id)}" title="重命名此校验记录">重命名</button>
      <button type="button" class="ghost danger xs nc-del" data-nc-del="${esc(c.check_id)}" title="删除此校验记录">删除</button>
    </span>
    <div class="t" title="${esc(title)}">${esc(title)}</div>
    <div class="m">
      <span class="nc-status ${ncStatusClass(c.status)}">${esc(c.status || "—")}</span>
      · ${esc(c.kind_zh || c.kind || "打标")}
      · 创建 ${esc(when || "—")}
      · ${done}/${total || "—"}${dur}${c.fewshot_enabled ? " · few-shot" : ""}
    </div>
    <div class="${barCls}" aria-hidden="true"><i class="fill-run" style="width:${pct}%"></i></div>
    <div class="nc-id">${esc(c.check_id || "")}</div>`;
}

function ncRenderHistoryList() {
  const list = $("nc-list");
  if (!list) return;
  list.innerHTML = "";
  (state.nodeChecks || []).forEach((c) => {
    const el = document.createElement("div");
    el.className = "item" + (state.selectedNodeCheck === c.check_id ? " active" : "");
    el.dataset.checkId = c.check_id;
    el.innerHTML = ncHistoryItemHtml(c);
    el.onclick = (ev) => {
      if (ev.target.closest("[data-nc-del], [data-nc-ren], [data-nc-rerun]")) return;
      selectNodeCheck(c.check_id);
    };
    const del = el.querySelector("[data-nc-del]");
    if (del) {
      del.onclick = async (ev) => {
        ev.stopPropagation();
        await deleteNodeCheck(c.check_id);
      };
    }
    const ren = el.querySelector("[data-nc-ren]");
    if (ren) {
      ren.onclick = async (ev) => {
        ev.stopPropagation();
        await renameNodeCheck(c.check_id);
      };
    }
    const rerun = el.querySelector("[data-nc-rerun]");
    if (rerun) {
      rerun.onclick = async (ev) => {
        ev.stopPropagation();
        await openNcSelectiveRerunModal(c.check_id);
      };
    }
    list.appendChild(el);
  });
}

async function deleteNodeCheck(checkId) {
  const c = (state.nodeChecks || []).find((x) => x.check_id === checkId);
  const label = c ? ncCheckTitle(c) : checkId;
  if (!confirm(`确认删除「${label}」？不可恢复`)) return;
  try {
    await api(`/api/node-checks/${encodeURIComponent(checkId)}`, { method: "DELETE" });
    if (state.selectedNodeCheck === checkId) {
      state.selectedNodeCheck = null;
      state.ncSelectedDrawing = null;
      state.ncDetail = null;
    }
    await refreshNodeChecks();
  } catch (e) {
    alert(e.message || String(e));
  }
}

async function renameNodeCheck(checkId) {
  const c = (state.nodeChecks || []).find((x) => x.check_id === checkId);
  const cur = c ? ncCheckTitle(c) : "";
  const next = prompt("校验任务显示名称", cur);
  if (next == null) return;
  if (!String(next).trim()) {
    alert("名称不能为空");
    return;
  }
  try {
    await api(`/api/node-checks/${encodeURIComponent(checkId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: String(next).trim() }),
    });
    await refreshNodeChecks();
    if (state.selectedNodeCheck === checkId) {
      await selectNodeCheck(checkId);
    }
  } catch (e) {
    alert(e.message || String(e));
  }
}

/** 选择性重跑：勾选判定类型，并选择合并回本条或另开历史。 */
async function openNcSelectiveRerunModal(checkId) {
  const listMeta = (state.nodeChecks || []).find((x) => x.check_id === checkId);
  const st0 = String((listMeta && listMeta.status) || "").toUpperCase();
  if (st0 === "RUNNING" || st0 === "PENDING") {
    alert("原校验仍在进行中，请完成后再重跑");
    return;
  }
  let detail = null;
  try {
    if (state.selectedNodeCheck === checkId && state.ncDetail) {
      detail = state.ncDetail;
    } else {
      detail = await api(`/api/node-checks/${encodeURIComponent(checkId)}`);
    }
  } catch (e) {
    alert(e.message || String(e));
    return;
  }
  const kind = String((detail && detail.kind) || (listMeta && listMeta.kind) || "table_tags");
  const isFields = kind === "text_fields";
  const counts = ncFilterCounts(detail);
  const title = ncCheckTitle(detail || listMeta || { check_id: checkId });
  let overlay = $("nc-rerun-modal");
  if (overlay) overlay.remove();
  overlay = document.createElement("div");
  overlay.id = "nc-rerun-modal";
  overlay.className = "modal-overlay";
  overlay.setAttribute("role", "dialog");
  const optsHtml = isFields
    ? NC_FIELDS_TIER_KEYS.map((k) => {
      const checked = (k === "f60" || k === "flt60") ? " checked" : "";
      return `<label class="parse-opt"><input type="checkbox" value="${esc(k)}"${checked} /> ${esc(NC_FIELDS_TIER_TITLE[k] || k)}（${counts[k] || 0}）</label>`;
    }).join("")
    : `<label class="parse-opt"><input type="checkbox" value="exact" /> 完全正确（${counts.exact}）</label>
        <label class="parse-opt"><input type="checkbox" value="partial" checked /> 少选或多选（${counts.partial}）</label>
        <label class="parse-opt"><input type="checkbox" value="none_correct" checked /> 完全没选对（${counts.none_correct}）</label>`;
  const defaultN = isFields
    ? (counts.f60 || 0) + (counts.flt60 || 0)
    : (counts.partial || 0) + (counts.none_correct || 0);
  overlay.innerHTML = `
    <div class="modal-panel rerun-modal-panel nc-rerun-modal-panel">
      <h3>${isFields ? "选择性重跑结构化" : "选择性重跑打标"}</h3>
      <p class="hint">${isFields
        ? "仅对勾选 F1 分档的图纸重跑抽取（GT-A+GT-T→OCR/VLM）；不改写源 Run。"
        : "仅对勾选判定类型的图纸重跑 VLM；不改写源 Run，只更新校验结果。"}</p>
      <p class="muted sm">来源：${esc(title)} · <code>${esc(checkId)}</code></p>
      <div class="nc-rerun-opts">
        ${optsHtml}
      </div>
      <div class="nc-rerun-dest" role="radiogroup" aria-label="结果去向">
        <div class="nc-rerun-dest-title">结果去向</div>
        <label class="parse-opt"><input type="radio" name="nc-rerun-dest" value="merge" checked /> 合并回本条校验（覆盖所选图纸，其余保留）</label>
        <label class="parse-opt"><input type="radio" name="nc-rerun-dest" value="new" /> 另开新校验历史（便于对照改 prompt 前后）</label>
      </div>
      <p class="hint" id="nc-rerun-estimate">将重跑约 ${defaultN} 张（按勾选类型并集）</p>
      <div class="actions compact">
        <button type="button" class="primary sm" id="nc-rerun-ok">确认重跑</button>
        <button type="button" class="ghost sm" id="nc-rerun-cancel">取消</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
  const close = () => { overlay.remove(); };
  const updateEstimate = () => {
    const keys = [...overlay.querySelectorAll(".nc-rerun-opts input:checked")].map((el) => el.value);
    let n = 0;
    if (isFields) {
      n = ncDrawingList(detail).filter((d) => keys.includes(ncFieldsF1TierKey(d))).length;
    } else {
      n = ncDrawingList(detail).filter((d) => {
        const b = ncDrawingTagBuckets(d);
        return keys.some((k) => b[k]);
      }).length;
    }
    const el = $("nc-rerun-estimate");
    if (el) el.textContent = keys.length
      ? `将重跑约 ${n} 张（按勾选类型并集）`
      : "请至少勾选一种判定类型";
  };
  overlay.querySelectorAll(".nc-rerun-opts input").forEach((el) => {
    el.addEventListener("change", updateEstimate);
  });
  updateEstimate();
  $("nc-rerun-cancel").onclick = close;
  overlay.onclick = (e) => { if (e.target === overlay) close(); };
  $("nc-rerun-ok").onclick = async () => {
    const filters = [...overlay.querySelectorAll(".nc-rerun-opts input:checked")].map((el) => el.value);
    if (!filters.length) {
      alert("请至少勾选一种判定类型");
      return;
    }
    const destEl = overlay.querySelector('input[name="nc-rerun-dest"]:checked');
    const destination = (destEl && destEl.value) || "new";
    const okBtn = $("nc-rerun-ok");
    if (okBtn) {
      okBtn.disabled = true;
      okBtn.textContent = "创建中…";
    }
    try {
      const res = await api(`/api/node-checks/${encodeURIComponent(checkId)}/rerun`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filters, destination }),
      });
      const man = (res && res.check) || res || {};
      close();
      state.selectedNodeCheck = man.check_id || checkId;
      await refreshNodeChecks();
      if (state.selectedNodeCheck) await selectNodeCheck(state.selectedNodeCheck);
    } catch (e) {
      if (okBtn) {
        okBtn.disabled = false;
        okBtn.textContent = "确认重跑";
      }
      alert(e.message || String(e));
    }
  };
}

const NcViz = (typeof createTraceViz === "function") ? createTraceViz() : TraceViz;
let _ncVizInited = false;

function ensureNcViz() {
  const canvas = $("nc-canvas");
  if (!canvas || _ncVizInited) return;
  NcViz.init(canvas, (hit) => {
    const id = hit && (hit.id || hit.parent_id);
    document.querySelectorAll("#nc-viz-data tr[data-oid]").forEach((tr) => {
      tr.classList.toggle("active-row", id && tr.dataset.oid === id);
    });
  });
  _ncVizInited = true;
}

function ncTagsZh(tags, opts) {
  const list = Array.isArray(tags) ? tags : [];
  if (!list.length) return "—";
  return list.map((t) => tagOptionLabelZh(t, opts || [])).join(" + ");
}

function ncVerdictLabel(v) {
  const s = String(v || "").toLowerCase();
  if (s === "exact") return "exact";
  if (s === "miss") return "miss";
  if (s === "wrong") return "wrong";
  return s || "—";
}

function sizeNcVizWrapToPage(pageSize) {
  /** 按图纸宽高比收缩左侧画布高度，减少上下大块留白。 */
  const wrap = document.querySelector("#nc-viz-workspace .nc-viz-canvas-wrap");
  const dataPane = $("nc-viz-data");
  if (!wrap) return;
  const pw = Number(pageSize && pageSize.width) || 0;
  const ph = Number(pageSize && pageSize.height) || 0;
  const availW = Math.max(160, wrap.clientWidth || wrap.parentElement?.clientWidth || 480);
  let h;
  if (pw > 0 && ph > 0) {
    h = Math.round(availW * (ph / pw));
  } else {
    h = Math.round(Math.min(window.innerHeight * 0.72, 720));
  }
  const maxH = Math.min(Math.round(window.innerHeight * 0.9), 920);
  const minH = 420;
  h = Math.max(minH, Math.min(maxH, h));
  wrap.style.height = `${h}px`;
  if (dataPane) dataPane.style.maxHeight = `${h}px`;
}

async function loadNcDrawingViz(checkId, drawingId) {
  ensureNcViz();
  const ws = $("nc-viz-workspace");
  if (ws) ws.classList.remove("hidden");
  state.ncSelectedDrawing = drawingId;
  const sel = $("nc-viz-drawing");
  if (sel && drawingId) sel.value = drawingId;
  updateNcDrawingPos();
  updateNcDrawingStats(drawingId);
  // 翻页保持区块子页签 / 推理·真值；仅清空本图缓存
  state.ncFieldsDoc = null;
  const dataPane = $("nc-viz-data");
  if (dataPane) dataPane.innerHTML = `<p class="hint muted">加载中…</p>`;
  const modeHint = $("nc-viz-mode-hint");
  try {
    const doc = await api(
      `/api/node-checks/${encodeURIComponent(checkId)}/drawings/${encodeURIComponent(drawingId)}`
    );
    const isFields = String(doc.kind || (state.ncDetail && state.ncDetail.kind) || "") === "text_fields";
    if (isFields) state.ncFieldsDoc = doc;

    const viz = doc.viz || {};
    const runId = doc.source_run_id || (state.ncDetail && state.ncDetail.source_run_id) || "";
    const asset = viz.image_asset || "";
    const url = viz._image_url
      || (asset && runId && asset !== "viz_page"
        ? assetUrl(runId, drawingId, asset.startsWith("stages/") ? asset.slice(7) : asset)
        : (asset === "viz_page" && viz._image_url ? viz._image_url : ""));
    const pageSize = (isFields && doc.page_size) || viz.page_size || {};
    const overlay = (isFields && doc.fields_overlay) || viz.overlay || { items: [] };
    const view = {
      image_asset: asset || (url || viz._image_url ? "1" : ""),
      _image_url: url || viz._image_url || "",
      page_size: pageSize,
      overlay,
      gt_overlay: (isFields && doc.gt_fields_overlay) || null,
    };
    sizeNcVizWrapToPage(view.page_size);
    NcViz.setStage(view, { preserveCamera: false });
    requestAnimationFrame(() => { try { NcViz.fit(); } catch (_) { /* ignore */ } });

    if (modeHint) {
      const mode = doc.retag_mode || doc.extract_mode || "";
      if (mode === "coord_meta_fallback") {
        modeHint.textContent = "本图 gateway job / text_coord 已清理，使用 Run 内 coord_meta 原打标结果评分（非本次实时 VLM）。";
      } else if (mode === "vlm_text_coord_dir") {
        modeHint.textContent = "job 元数据已丢，已按残留 text_coord 目录实时重打标。";
      } else if (mode === "vlm_gt_a") {
        modeHint.textContent = "切片来源：GT-A 真值框（隔离打标节点）。";
      } else if (mode === "gt_a_gt_t") {
        modeHint.textContent = "输入：GT-A 真值框 + GT-T 真值标签 → OCR/字段抽取，对照 GT-E。点击右侧行可定位坐标框。";
      } else {
        modeHint.textContent = "";
      }
    }

    const opts = viz.tag_options || TABLE_TAG_OPTIONS_FALLBACK || [];
    const rows = viz.rows || [];
    if (dataPane) {
      if (isFields) {
        renderNcFieldsDataPane(dataPane, doc);
      } else if (!rows.length) {
        const err = String(doc.error || "").trim();
        const st = String(doc.status || "").toUpperCase();
        if (st === "FAILED" || err) {
          dataPane.innerHTML = `<p class="bad">本图失败：${esc(err || st)}</p>`;
        } else {
          dataPane.innerHTML = `<p class="hint muted">本图无对齐实例（可能无 GT-T）。</p>`;
        }
      } else {
        dataPane.innerHTML = `<table class="trace-table"><thead><tr>
          <th>#</th><th>推理</th><th>真值</th><th>判定</th>
        </tr></thead><tbody>`
          + rows.map((r, i) => {
            const gid = r.gt_crop_id || r.id || "";
            const v = String(r.verdict || "skip");
            const cls = v === "exact" ? " eval-row-ok"
              : v === "miss" ? " eval-row-under"
                : v === "wrong" ? " eval-row-wrong" : "";
            return `<tr class="clickable${cls}" data-oid="${esc(gid)}">
              <td>${i + 1}</td>
              <td>${esc(ncTagsZh(r.pred_tags, opts))}</td>
              <td>${esc(ncTagsZh(r.gt_tags, opts))}</td>
              <td><span class="nc-status ${ncStatusClass(v === "exact" ? "DONE" : (v === "miss" ? "PARTIAL" : (v === "wrong" ? "FAILED" : "SKIP")))}">${esc(ncVerdictLabel(v))}</span></td>
            </tr>`;
          }).join("")
          + `</tbody></table>`;
        dataPane.querySelectorAll("tr[data-oid]").forEach((tr) => {
          tr.onclick = () => {
            const oid = tr.dataset.oid;
            NcViz.focusItem(oid, { notify: false });
            dataPane.querySelectorAll("tr[data-oid]").forEach((x) => {
              x.classList.toggle("active-row", x === tr);
            });
          };
        });
      }
    }
  } catch (e) {
    if (dataPane) dataPane.innerHTML = `<p class="hint" style="color:var(--bad)">${esc(e.message || e)}</p>`;
    try { NcViz.clear(); } catch (_) { /* ignore */ }
  }
}

function renderNcFieldsDataPane(dataPane, doc) {
  const st = String(doc.status || "").toUpperCase();
  const score = doc.score || {};
  const err = String(doc.error || "").trim();
  if (st === "FAILED" || (err && st !== "DONE")) {
    dataPane.innerHTML = `<p class="bad">本图失败：${esc(err || st)}</p>
      <p class="hint muted">常见原因：text-extract(:8070) 未启动 / Worker 队列失败。可看日志后重跑。</p>`;
    return;
  }
  if (st === "SKIPPED_NO_GT") {
    dataPane.innerHTML = `<p class="hint muted">本图跳过：${esc(err || "缺少真值")}</p>
      <p class="hint muted">结构化校验需要 <b>GT-A</b>（版面框）+ <b>GT-T</b>（裁片打标 table_tags）+ <b>GT-E</b>（结构化字段）。
      常见是缺 GT-T：有标题栏等真值字段，但没有打标，无法对裁片做抽取，推理会为空。</p>`;
    return;
  }
  const side = (state.ncFieldsSide === "gt") ? "gt" : "pred";
  state.ncFieldsSide = side;
  const areaOrder = ["title_block", "bom", "revisions", "technical_requirements", "additional_block"];
  const areaLabels = {
    title_block: "标题栏",
    bom: "明细栏",
    revisions: "变更栏",
    technical_requirements: "技术要求",
    additional_block: "附加栏",
  };
  const fieldRows = Array.isArray(side === "gt" ? doc.gt_field_rows : doc.field_rows)
    ? (side === "gt" ? doc.gt_field_rows : doc.field_rows)
    : [];
  const groups = groupRowsBy(fieldRows, (r) => r.area || "其它");
  areaOrder.forEach((k) => {
    const b = (score.by_area || {})[k] || {};
    if (!groups[k] && (b.gt_n || b.pred_n || b.tp || b.fn || b.fp)) groups[k] = [];
  });
  // 翻页保持：上一图选中的区块即使本图无行，也保留空 tab，避免跳回标题栏
  if (state.ncFieldsArea && !Object.prototype.hasOwnProperty.call(groups, state.ncFieldsArea)) {
    groups[state.ncFieldsArea] = [];
  }
  const { tabsHtml, active, keys } = renderRegionSubtabs(
    groups,
    areaOrder,
    (k) => `${areaLabels[k] || k}`,
    state.ncFieldsArea || ""
  );
  state.ncFieldsArea = active;
  const activeRows = groups[active] || [];
  const sideTabs = `<div class="region-subtabs nc-fields-side-tabs">
      <button type="button" class="region-subtab ${side === "pred" ? "active" : ""}" data-side="pred">推理</button>
      <button type="button" class="region-subtab ${side === "gt" ? "active" : ""}" data-side="gt">真值</button>
    </div>`;
  const cell = score.cell || {};
  const hasCell = (Number(cell.tp) || 0) + (Number(cell.fp) || 0) + (Number(cell.fn) || 0) > 0
    || cell.precision != null;
  const cellHint = hasCell
    ? ` · 格 F1 ${esc(ncFmtRate(cell.f1))}（P ${esc(ncFmtRate(cell.precision))} / R ${esc(ncFmtRate(cell.recall))}）`
    : "";
  const hdrTop = score.header || ((score.by_area || {}).revisions || {}).header || {};
  const hasHdr = (Number(hdrTop.tp) || 0) + (Number(hdrTop.fp) || 0) + (Number(hdrTop.fn) || 0) > 0
    || hdrTop.precision != null;
  const hdrHint = hasHdr
    ? ` · 表头 F1 ${esc(ncFmtRate(hdrTop.f1))}（P ${esc(ncFmtRate(hdrTop.precision))} / R ${esc(ncFmtRate(hdrTop.recall))}）`
    : "";
  const rowEmpty = (Number(score.tp) || 0) + (Number(score.fp) || 0) + (Number(score.fn) || 0) === 0
    && score.precision == null;
  const headerOnlyNote = (rowEmpty && hasHdr)
    ? ` <span class="muted">· 本图参与表头指标（仅表头、无内容行；正文 F1 不含表头）</span>`
    : "";
  const head = `<div class="nc-fields-head">
      ${sideTabs}
      <p class="hint">整图 行 P ${esc(ncFmtRate(score.precision))} · R ${esc(ncFmtRate(score.recall))} · F1 ${esc(ncFmtRate(score.f1))}
        （TP ${esc(String(score.tp ?? 0))} / FP ${esc(String(score.fp ?? 0))} / FN ${esc(String(score.fn ?? 0))}；正文不含表头）${cellHint}${hdrHint}${headerOnlyNote}
        · 对照 GT-E · 点击右侧行可定位坐标${side === "pred" ? " · 行色=相对真值" : " · 真值原样展示"}</p>
      ${tabsHtml || `<p class="muted">本${side === "gt" ? "真值" : "推理"}无结构化字段行</p>`}
    </div>`;

  const ncGtEditableAreas = new Set([
    "title_block",
    "additional_block",
    "bom",
    "technical_requirements",
  ]);
  const ncGtEditable = side === "gt" && ncGtEditableAreas.has(active);
  let tableHtml = "";
  if (ncGtEditable) {
    const gtAreas = doc.gt_text_areas || {};
    const predAreas = doc.text_areas || {};
    const editorView = {
      gt_present: true,
      gt_data: gtAreas,
      pred_areas: predAreas,
      pred_data: predAreas,
    };
    const blockRows = Array.isArray(gtAreas[active]) ? gtAreas[active] : [];
    const areaLabel = {
      title_block: "标题栏",
      additional_block: "附加栏",
      bom: "明细栏",
      technical_requirements: "技术要求",
    }[active] || active;
    let blockHtml = "";
    if (active === "title_block" || active === "additional_block") {
      blockHtml = renderGtETitleBlock(blockRows, areaLabel, active);
    } else if (active === "bom") {
      blockHtml = renderGtETableBlock("bom", blockRows, areaLabel);
    } else {
      blockHtml = renderGtETechBlock(blockRows, areaLabel);
    }
    tableHtml = `<div class="nc-gte-editor" data-nc-gte-area="${esc(active)}">
      <div class="gt-e-toolbar nc-gte-toolbar">
        <button type="button" class="primary sm" id="btn-nc-save-gt-e">保存本区真值</button>
        <span class="muted" id="nc-gte-save-status">修改后点保存，写回数据集 GT-E 并重打本图分</span>
      </div>
      ${blockHtml}
      <p class="hint muted">已开放标题栏 / 附加栏 / 明细栏 / 技术要求在线改正；变更栏仍请走溯源页全量 GT-E 编辑。</p>
    </div>`;
    dataPane.innerHTML = head + `<div class="nc-fields-body">${tableHtml}</div>`;
  } else {
    tableHtml = keys.length
      ? renderFieldsTable(activeRows, side === "gt" ? "该区块真值无字段" : "该区块无字段", {
          area: active,
          side,
          score: side === "pred" ? score : null,
          showLegend: side === "pred",
          showVerdict: side === "pred",
        })
      : "";
    dataPane.innerHTML = head + `<div class="nc-fields-body">${tableHtml}</div>`;
  }

  // 切换推理/真值时只换叠加框，勿重载底图（getStage 不存在时曾把 _image_url 清空 → 黑屏）
  // 仅画当前区块行框，避免标题+明细+变更半透明框叠成整表蒙版
  const applyOverlay = () => {
    const ov = side === "gt" ? (doc.gt_fields_overlay || { items: [] }) : (doc.fields_overlay || { items: [] });
    const allItems = (ov && ov.items) || [];
    const activeIds = new Set((activeRows || []).map((r) => String(r.id || "")).filter(Boolean));
    const items = activeIds.size
      ? allItems.filter((it) => activeIds.has(String(it.id || "")))
      : allItems.filter((it) => !active || String(it.area || "") === String(active));
    try {
      if (typeof NcViz.setItems === "function") {
        NcViz.setItems(items, { keepSelection: true });
        return;
      }
    } catch (_) { /* fall through */ }
    try {
      const imgUrl = (doc.viz && doc.viz._image_url)
        || (doc.fields_overlay && doc.fields_overlay._image_url)
        || "";
      const pageSize = doc.page_size
        || (doc.viz && doc.viz.page_size)
        || (ov && ov.page_size)
        || {};
      NcViz.setStage({
        image_asset: imgUrl ? "viz_page" : "",
        _image_url: imgUrl,
        page_size: pageSize,
        overlay: { items },
      }, { preserveCamera: true });
    } catch (_) { /* ignore */ }
  };
  applyOverlay();

  dataPane.querySelectorAll(".nc-fields-side-tabs .region-subtab").forEach((btn) => {
    btn.onclick = () => {
      state.ncFieldsSide = btn.dataset.side === "gt" ? "gt" : "pred";
      renderNcFieldsDataPane(dataPane, doc);
    };
  });
  dataPane.querySelectorAll(".region-subtabs:not(.nc-fields-side-tabs) .region-subtab").forEach((btn) => {
    btn.onclick = () => {
      state.ncFieldsArea = btn.dataset.region || "";
      renderNcFieldsDataPane(dataPane, doc);
    };
  });
  dataPane.querySelectorAll("[data-oid]").forEach((el) => {
    el.onclick = () => {
      const oid = el.getAttribute("data-oid");
      if (oid) {
        try { NcViz.focusItem(oid, { notify: false }); } catch (_) { /* ignore */ }
      }
      dataPane.querySelectorAll("[data-oid]").forEach((x) => x.classList.toggle("active-row", x === el));
    };
  });

  if (ncGtEditable) {
    const editorRoot = dataPane.querySelector(".nc-gte-editor");
    if (editorRoot) {
      const editorView = {
        gt_present: true,
        gt_data: doc.gt_text_areas || {},
        pred_areas: doc.text_areas || {},
        pred_data: doc.text_areas || {},
      };
      wireGtEEditor(editorRoot, editorView);
      wireNcGtESave(editorRoot, doc, active);
    }
  }
}

/** 单节点校验：真值页签保存标题栏/附加栏/明细栏/技术要求到数据集 GT-E */
function wireNcGtESave(editorRoot, doc, areaKey) {
  const btn = editorRoot.querySelector("#btn-nc-save-gt-e");
  const statusEl = editorRoot.querySelector("#nc-gte-save-status");
  if (!btn || btn._ncGteBound) return;
  btn._ncGteBound = true;
  btn.onclick = async () => {
    const checkId = state.selectedNodeCheck;
    const drawingId = state.ncSelectedDrawing || (doc && doc.drawing_id);
    if (!checkId || !drawingId) {
      alert("缺少校验任务或图纸 ID");
      return;
    }
    const allowed = new Set([
      "title_block",
      "additional_block",
      "bom",
      "technical_requirements",
    ]);
    if (!allowed.has(areaKey)) {
      alert("当前区块暂不支持在此保存");
      return;
    }
    // 明细表头 textarea 失焦前先提交列名，避免收集到旧列名
    if (areaKey === "bom") {
      editorRoot.querySelectorAll("thead textarea.gt-e-col-name-input").forEach((ta) => {
        try { _gteCommitColRename(ta); } catch (_) { /* ignore */ }
      });
    }
    const collected = collectGtEPayload(editorRoot);
    const areas = {};
    areas[areaKey] = Array.isArray(collected[areaKey]) ? collected[areaKey] : [];
    btn.disabled = true;
    if (statusEl) statusEl.textContent = "保存中…";
    try {
      const res = await api(
        `/api/node-checks/${encodeURIComponent(checkId)}/drawings/${encodeURIComponent(drawingId)}/gt-e`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ areas, notes: `node-check edit ${areaKey}` }),
        }
      );
      const drawing = (res && res.drawing) || null;
      if (drawing) {
        state.ncFieldsDoc = drawing;
        // 同步 summary 行与顶部 micro
        if (state.ncDetail && state.ncDetail.summary) {
          const rows = state.ncDetail.summary.drawings || [];
          const idx = rows.findIndex((d) => d && d.drawing_id === drawingId);
          if (idx >= 0 && res.summary_row) {
            rows[idx] = { ...rows[idx], ...res.summary_row };
          }
          if (res.micro) state.ncDetail.summary.micro = res.micro;
        }
        if (statusEl) statusEl.textContent = "已保存并重打分";
        updateNcDrawingStats(drawingId);
        // 刷新判定筛选计数；本图可能已升档掉出当前筛选，仍留在本图，不跳回第 1 张
        try { refreshNcDrawingChromeAfterScoreChange(drawingId); } catch (_) { /* ignore */ }
        // 刷新右侧表与分数提示（保持当前真值页签 / 区块）
        state.ncFieldsSide = "gt";
        if (areaKey) state.ncFieldsArea = areaKey;
        renderNcFieldsDataPane($("nc-viz-data"), drawing);
        // 轻量刷新顶部 micro / 区域 F1 文案
        try { refreshNcFieldsMicroBanner(state.ncDetail); } catch (_) { /* ignore */ }
      } else if (statusEl) {
        statusEl.textContent = "已保存";
      }
    } catch (e) {
      if (statusEl) statusEl.textContent = "保存失败";
      alert(e.message || String(e));
    } finally {
      btn.disabled = false;
    }
  };
}

/** 保存 GT-E 后刷新顶部结构化指标卡（不重载左侧图纸）。 */
function refreshNcFieldsMicroBanner(detail) {
  const box = $("nc-detail-summary");
  if (!box || !detail || !ncIsFieldsCheck(detail)) return;
  const sum = detail.summary || {};
  const micro = sum.micro || {};
  const gtDrawings = Number(micro.drawings_with_gt_n)
    || (Array.isArray(sum.drawings) ? sum.drawings.filter((d) => d && d.has_gt).length : 0);
  const areaLabels = {
    title_block: "标题栏",
    bom: "明细栏",
    revisions: "变更栏",
    additional_block: "附加栏",
    technical_requirements: "技术要求",
  };
  const byArea = micro.by_area || {};
  const areaKpis = ["title_block", "bom", "revisions", "additional_block", "technical_requirements"].map((k) => {
    const b = byArea[k] || {};
    const tp = Number(b.tp) || 0;
    const has = tp + (Number(b.fp) || 0) + (Number(b.fn) || 0) > 0 || b.f1 != null;
    return `<div class="metrics-kpi fields-kpi nc-area-kpi">
      <div class="k">${esc(areaLabels[k])}</div>
      <div class="v">${has ? `F1 ${esc(ncFmtRate(b.f1))}` : "—"}</div>
      <div class="s">${has ? `行 P ${esc(ncFmtRate(b.precision))} · R ${esc(ncFmtRate(b.recall))} · TP ${tp}` : "本批无该区域"}</div>
    </div>`;
  }).join("");
  const meta = box.querySelector(".nc-meta-row");
  const metaHtml = meta
    ? meta.outerHTML
    : `<div class="nc-meta-row"><span class="nc-status ${ncStatusClass(detail.status)}">${esc(detail.status)}</span></div>`;
  box.innerHTML = `${metaHtml}
    <div class="metrics-kpis">
      <div class="metrics-kpi"><div class="k">结构化 · Precision</div><div class="v">${esc(ncFmtRate(micro.precision))}</div>
        <div class="s">行 TP ${esc(String(micro.tp ?? 0))}</div></div>
      <div class="metrics-kpi"><div class="k">结构化 · Recall</div><div class="v">${esc(ncFmtRate(micro.recall))}</div>
        <div class="s">行 TP ${esc(String(micro.tp ?? 0))}</div></div>
      <div class="metrics-kpi"><div class="k">结构化 · F1</div><div class="v">${esc(ncFmtRate(micro.f1))}</div>
        <div class="s">有真值 ${esc(String(gtDrawings))} 张</div></div>
    </div>
    <div class="metrics-kpis nc-area-kpis">${areaKpis}</div>`;
}

function ncDrawingList(detail) {
  const rows = ((detail && detail.summary) || {}).drawings || [];
  return rows.filter((d) => {
    const s = String(d.status || "").toUpperCase();
    return s === "DONE" || s === "SKIPPED_NO_GT" || s === "FAILED" || s === "PARTIAL";
  });
}

/** 图纸语义标签判定分类（图级）。
 * 完全正确 = 该图全部实例都 exact（不是「至少有一处 exact」）。
 * 少选或多选 / 完全没选对 = 该图至少有一处对应实例。
 */
function ncDrawingTagBuckets(d) {
  const scored = Number(d.scored_n) || 0;
  const exact = Number(d.exact_n) || 0;
  let noneN = d.none_correct_n;
  let partialN = d.partial_n;
  if (noneN == null && partialN == null) {
    // 旧数据无三分字段：无法可靠区分，用 miss/wrong 近似；完全正确仍要求 exact===scored
    noneN = Number(d.wrong_n) || 0;
    partialN = Number(d.miss_n) || 0;
  } else {
    noneN = Number(noneN) || 0;
    partialN = Number(partialN) || 0;
  }
  const fullyExact = scored > 0 && exact === scored && noneN === 0 && partialN === 0;
  const partial = partialN > 0;
  const noneCorrect = noneN > 0;
  return {
    exact: fullyExact,
    partial,
    none_correct: noneCorrect,
    // 未评/无实例：进「全部」但不落入三类判定
    unscored: !fullyExact && !partial && !noneCorrect,
  };
}

/** 结构化判定分档：按 F1（选了区域则用该区域 F1，否则整图 F1） */
const NC_FIELDS_TIER_KEYS = ["f100", "f90", "f60", "flt60"];
const NC_FIELDS_TIER_LABEL = {
  f100: "100",
  f90: "90~100",
  f60: "60~90",
  flt60: "60以下",
};
const NC_FIELDS_TIER_TITLE = {
  f100: "F1 = 100%",
  f90: "90% ≤ F1 < 100%",
  f60: "60% ≤ F1 < 90%",
  flt60: "F1 < 60%",
};
const NC_AREA_FILTER_KEYS = [
  "title_block",
  "bom",
  "revisions",
  "additional_block",
  "technical_requirements",
];
const NC_AREA_FILTER_LABEL = {
  title_block: "标题栏",
  bom: "明细栏",
  revisions: "变更栏",
  additional_block: "附加栏",
  technical_requirements: "技术要求",
};

function ncFieldsScore100(d) {
  /** 工具栏旁展示用：仍给整图 (P+R)×100 参考分 */
  if (!d) return null;
  const p = Number(d.precision);
  const r = Number(d.recall);
  if (!Number.isFinite(p) || !Number.isFinite(r)) return null;
  return (p + r) * 100;
}

function ncFieldsF1ForFilter(d, areaKey) {
  if (!d || !d.has_gt) return null;
  const key = String(areaKey || "");
  if (key) {
    const ba = (d.by_area && d.by_area[key]) || null;
    if (!ba) return null;
    const f = Number(ba.f1);
    if (Number.isFinite(f)) return f;
    const p = Number(ba.precision);
    const r = Number(ba.recall);
    if (Number.isFinite(p) && Number.isFinite(r) && (p + r) > 0) return (2 * p * r) / (p + r);
    return null;
  }
  const f = Number(d.f1);
  if (Number.isFinite(f)) return f;
  const p = Number(d.precision);
  const r = Number(d.recall);
  if (Number.isFinite(p) && Number.isFinite(r) && (p + r) > 0) return (2 * p * r) / (p + r);
  return null;
}

function ncDrawingFieldsTier(d, areaKey) {
  const st = String((d && d.status) || "").toUpperCase();
  if (st !== "DONE" || !d || !d.has_gt) return null;
  const f = ncFieldsF1ForFilter(d, areaKey != null ? areaKey : state.ncAreaFilter);
  if (f == null) return null;
  if (f >= 0.999999) return "f100";
  if (f >= 0.9) return "f90";
  if (f >= 0.6) return "f60";
  return "flt60";
}

/** 重跑弹窗用：整图 F1 分档；无 F1（空抽/全漏）归入 flt60 */
function ncFieldsF1TierKey(d) {
  if (!d) return "flt60";
  const f = ncFieldsF1ForFilter(d, "");
  if (f == null) return "flt60";
  if (f >= 0.999999) return "f100";
  if (f >= 0.9) return "f90";
  if (f >= 0.6) return "f60";
  return "flt60";
}

function ncDrawingHasBusinessArea(d, areaKey) {
  if (!areaKey) return true;
  const ba = (d && d.by_area && d.by_area[areaKey]) || null;
  if (!ba || typeof ba !== "object") return false;
  const n = (Number(ba.tp) || 0) + (Number(ba.fp) || 0) + (Number(ba.fn) || 0);
  if (n > 0) return true;
  return ba.precision != null || ba.recall != null || ba.f1 != null;
}

function ncIsFieldsCheck(detail) {
  return String((detail && (detail.kind || (detail.summary && detail.summary.kind))) || "") === "text_fields";
}

/** 区域筛选后的图纸序（不含判定分档）；用于「改真值后掉出分档」时按原顺序找相邻页。 */
function ncAreaScopedDrawingList(detail) {
  let list = ncDrawingList(detail);
  if (ncIsFieldsCheck(detail)) {
    const areaKey = String(state.ncAreaFilter || "");
    if (areaKey) list = list.filter((d) => ncDrawingHasBusinessArea(d, areaKey));
  }
  return list;
}

function ncFilteredDrawingList(detail) {
  let list = ncAreaScopedDrawingList(detail);
  if (ncIsFieldsCheck(detail)) {
    const areaKey = String(state.ncAreaFilter || "");
    const tierKey = String(state.ncDrawingFilter || "");
    if (tierKey && NC_FIELDS_TIER_KEYS.includes(tierKey)) {
      list = list.filter((d) => ncDrawingFieldsTier(d, areaKey) === tierKey);
    }
    return list;
  }
  const key = String(state.ncDrawingFilter || "");
  if (!key) return list;
  return list.filter((d) => ncDrawingTagBuckets(d)[key]);
}

function ncFilterCounts(detail) {
  const all = ncDrawingList(detail);
  if (ncIsFieldsCheck(detail)) {
    const areaKey = String(state.ncAreaFilter || "");
    const base = areaKey ? all.filter((d) => ncDrawingHasBusinessArea(d, areaKey)) : all;
    const counts = { all: base.length, f100: 0, f90: 0, f60: 0, flt60: 0 };
    base.forEach((d) => {
      const t = areaKey ? ncDrawingFieldsTier(d, areaKey) : ncFieldsF1TierKey(d);
      if (t && counts[t] != null) counts[t] += 1;
    });
    const areaCounts = { all: all.length };
    NC_AREA_FILTER_KEYS.forEach((k) => {
      areaCounts[k] = all.filter((d) => ncDrawingHasBusinessArea(d, k)).length;
    });
    counts.area = areaCounts;
    return counts;
  }
  const counts = { all: all.length, exact: 0, partial: 0, none_correct: 0, unscored: 0 };
  all.forEach((d) => {
    const b = ncDrawingTagBuckets(d);
    if (b.exact) counts.exact += 1;
    if (b.partial) counts.partial += 1;
    if (b.none_correct) counts.none_correct += 1;
    if (b.unscored) counts.unscored += 1;
  });
  return counts;
}

function syncNcFilterSelect() {
  const sel = $("nc-viz-filter");
  const areaSel = $("nc-viz-area-filter");
  const detail = state.ncDetail;
  const counts = ncFilterCounts(detail);
  const isFields = ncIsFieldsCheck(detail);
  const cur = String(state.ncDrawingFilter || "");
  if (sel) {
    if (isFields) {
      const allowed = [""].concat(NC_FIELDS_TIER_KEYS);
      if (!allowed.includes(cur)) state.ncDrawingFilter = "";
      const areaKey = String(state.ncAreaFilter || "");
      const scope = areaKey
        ? `${NC_AREA_FILTER_LABEL[areaKey] || areaKey} F1`
        : "整图 F1";
      sel.innerHTML = [
        `<option value="">全部（${counts.all}）</option>`,
        ...NC_FIELDS_TIER_KEYS.map(
          (k) => `<option value="${k}" title="${esc(scope + " · " + (NC_FIELDS_TIER_TITLE[k] || ""))}">${NC_FIELDS_TIER_LABEL[k]}（${counts[k] || 0}）</option>`
        ),
      ].join("");
    } else {
      const allowed = ["", "exact", "partial", "none_correct", "unscored"];
      if (!allowed.includes(cur)) state.ncDrawingFilter = "";
      sel.innerHTML = [
        `<option value="">全部（${counts.all}）</option>`,
        `<option value="exact">完全正确（${counts.exact}）</option>`,
        `<option value="partial">少选或多选（${counts.partial}）</option>`,
        `<option value="none_correct">完全没选对（${counts.none_correct}）</option>`,
        `<option value="unscored" title="通常无 GT-T 可评实例 / 无 table 裁片 / SKIPPED">未评/无实例（${counts.unscored || 0}）</option>`,
      ].join("");
    }
    sel.value = String(state.ncDrawingFilter || "");
  }
  if (areaSel) {
    const wrap = areaSel.closest(".nc-viz-filter-field");
    if (isFields) {
      if (wrap) wrap.classList.remove("hidden");
      const ac = counts.area || { all: counts.all };
      const areaCur = String(state.ncAreaFilter || "");
      if (areaCur && !NC_AREA_FILTER_KEYS.includes(areaCur)) state.ncAreaFilter = "";
      areaSel.innerHTML = [
        `<option value="">全部区域（${ac.all || 0}）</option>`,
        ...NC_AREA_FILTER_KEYS.map(
          (k) => `<option value="${k}">${NC_AREA_FILTER_LABEL[k]}（${ac[k] || 0}）</option>`
        ),
      ].join("");
      areaSel.value = String(state.ncAreaFilter || "");
    } else {
      if (wrap) wrap.classList.add("hidden");
      state.ncAreaFilter = "";
    }
  }
}

function syncNcFieldsLegend(detail) {
  const legend = $("nc-viz-legend");
  if (!legend) return;
  if (ncIsFieldsCheck(detail)) {
    // 分档计数已在「判定筛选」下拉里，工具栏不再重复铺一排图例
    legend.innerHTML = "";
    legend.classList.add("hidden");
  } else {
    legend.classList.remove("hidden");
    legend.innerHTML = `
      <span class="lg-exact">完全正确</span>
      <span class="lg-wrong">完全没选对</span>
      <span class="lg-miss">少选或多选</span>`;
  }
}

function setNcDrawingFilter(key) {
  state.ncDrawingFilter = String(key || "");
  _ncApplyDrawingFilters();
}

function setNcAreaFilter(key) {
  state.ncAreaFilter = String(key || "");
  // 选了业务区域时，右侧子页签跟着切过去，便于对照
  if (state.ncAreaFilter && NC_AREA_FILTER_KEYS.includes(state.ncAreaFilter)) {
    state.ncFieldsArea = state.ncAreaFilter;
  }
  _ncApplyDrawingFilters();
}

function _ncApplyDrawingFilters() {
  syncNcFilterSelect();
  // 重建下拉并尽量留在当前图；若不在筛选结果中则跳到第一张
  const detail = state.ncDetail;
  if (!detail || !state.selectedNodeCheck) return;
  const list = ncFilteredDrawingList(detail);
  const sel = $("nc-viz-drawing");
  const isFields = ncIsFieldsCheck(detail);
  if (sel) {
    sel.innerHTML = list.map((d) => {
      const bits = isFields
        ? [
            d.drawing_id,
            d.status,
            (() => {
              const areaKey = String(state.ncAreaFilter || "");
              const f = ncFieldsF1ForFilter(d, areaKey);
              if (!d.has_gt || f == null) return "";
              const tag = areaKey ? (NC_AREA_FILTER_LABEL[areaKey] || areaKey) : "整图";
              return `${tag}F1 ${ncFmtRate(f)}`;
            })(),
          ]
        : [
            d.drawing_id,
            d.status,
            d.scored_n != null ? `exact ${d.exact_n ?? 0}/${d.scored_n}` : "",
          ];
      return `<option value="${esc(d.drawing_id)}">${esc(bits.filter(Boolean).join(" · "))}</option>`;
    }).join("");
  }
  const keep = list.some((d) => d.drawing_id === state.ncSelectedDrawing)
    ? state.ncSelectedDrawing
    : (list[0] && list[0].drawing_id);
  if (keep) {
    if (sel) sel.value = keep;
    loadNcDrawingViz(state.selectedNodeCheck, keep);
  } else {
    updateNcDrawingPos();
    const dataPane = $("nc-viz-data");
    if (dataPane) dataPane.innerHTML = `<p class="hint muted">当前筛选下无图纸。</p>`;
    const stats = $("nc-viz-drawing-stats");
    if (stats) stats.innerHTML = "";
    try { NcViz.clear(); } catch (_) { /* ignore */ }
  }
}

function updateNcDrawingPos() {
  const list = ncFilteredDrawingList(state.ncDetail);
  const pos = $("nc-drawing-pos");
  if (!pos) return;
  const idx = list.findIndex((d) => d.drawing_id === state.ncSelectedDrawing);
  const totalAll = ncDrawingList(state.ncDetail).length;
  const filtered = !!(state.ncDrawingFilter || (ncIsFieldsCheck(state.ncDetail) && state.ncAreaFilter));
  if (!list.length) {
    pos.textContent = filtered ? `0 / 0（共 ${totalAll}）` : "—";
    return;
  }
  // 当前图已不在判定筛选内（如改真值后升到 100%）：勿显示成「1 / N」
  if (idx < 0) {
    pos.textContent = filtered
      ? `已出当前筛选 · 共 ${list.length} 张可翻（总 ${totalAll}）`
      : "—";
    return;
  }
  const cur = `${idx + 1} / ${list.length}`;
  pos.textContent = filtered ? `${cur}（共 ${totalAll}）` : cur;
}

function updateNcDrawingStats(drawingId) {
  const el = $("nc-viz-drawing-stats");
  if (!el) return;
  const row = ncDrawingList(state.ncDetail).find((d) => d.drawing_id === drawingId);
  if (!row) {
    el.innerHTML = "";
    return;
  }
  if (ncIsFieldsCheck(state.ncDetail)) {
    const areaKey = String(state.ncAreaFilter || "");
    if (row.has_gt) {
      if (areaKey && ncDrawingHasBusinessArea(row, areaKey)) {
        const ba = (row.by_area && row.by_area[areaKey]) || {};
        const f = ncFieldsF1ForFilter(row, areaKey);
        el.innerHTML = `${esc(NC_AREA_FILTER_LABEL[areaKey] || areaKey)}`
          + ` F1 ${esc(ncFmtRate(f != null ? f : ba.f1))}`
          + ` · P ${esc(ncFmtRate(ba.precision))} / R ${esc(ncFmtRate(ba.recall))}`;
      } else if (Number.isFinite(Number(row.precision))) {
        const f = ncFieldsF1ForFilter(row, "");
        el.innerHTML = `整图 F1 ${esc(ncFmtRate(f != null ? f : row.f1))}`
          + ` · P ${esc(ncFmtRate(row.precision))} / R ${esc(ncFmtRate(row.recall))}`;
      } else {
        el.innerHTML = esc(String(row.status || "—"));
      }
    } else {
      el.innerHTML = esc(String(row.status || "—"));
    }
    return;
  }
  const ex = row.exact_n != null ? row.exact_n : "—";
  const noneN = row.none_correct_n != null ? row.none_correct_n : (row.wrong_n != null ? row.wrong_n : "—");
  const partialN = row.partial_n != null ? row.partial_n : (row.miss_n != null ? row.miss_n : "—");
  const sc = row.scored_n != null ? row.scored_n : "—";
  el.innerHTML = `<span class="st-exact">完全正确 ${esc(String(ex))}</span>`
    + ` · <span class="st-wrong">完全没选对 ${esc(String(noneN))}</span>`
    + ` · <span class="st-miss">少选或多选 ${esc(String(partialN))}</span>`
    + ` · 共评 ${esc(String(sc))}`;
}

/**
 * 保存真值 / 重打分后：刷新判定筛选计数与下拉文案，但始终留在 keepDrawingId，
 * 即使该图已掉出当前判定分档（避免跳回筛选列表第 1 张）。
 */
function refreshNcDrawingChromeAfterScoreChange(keepDrawingId) {
  const detail = state.ncDetail;
  if (!detail || !keepDrawingId) return;
  syncNcFilterSelect();
  const filtered = ncFilteredDrawingList(detail);
  const sel = $("nc-viz-drawing");
  const isFields = ncIsFieldsCheck(detail);
  const areaKey = String(state.ncAreaFilter || "");
  const optionLabel = (d) => {
    const bits = isFields
      ? [
          d.drawing_id,
          d.status,
          (() => {
            if (!d.has_gt) return "";
            const f = ncFieldsF1ForFilter(d, areaKey);
            if (f == null) return "";
            const tag = areaKey ? (NC_AREA_FILTER_LABEL[areaKey] || areaKey) : "整图";
            return `${tag}F1 ${ncFmtRate(f)}`;
          })(),
        ]
      : [
          d.drawing_id,
          d.status,
          d.scored_n != null ? `exact ${d.exact_n ?? 0}/${d.scored_n}` : "",
        ];
    return bits.filter(Boolean).join(" · ");
  };
  if (sel) {
    const inFilter = filtered.some((d) => d.drawing_id === keepDrawingId);
    const rows = inFilter
      ? filtered
      : (() => {
          const cur = ncDrawingList(detail).find((d) => d.drawing_id === keepDrawingId);
          return cur ? [cur, ...filtered] : filtered;
        })();
    sel.innerHTML = rows.map((d) =>
      `<option value="${esc(d.drawing_id)}">${esc(optionLabel(d))}</option>`
    ).join("");
    sel.value = keepDrawingId;
  }
  state.ncSelectedDrawing = keepDrawingId;
  updateNcDrawingPos();
  updateNcDrawingStats(keepDrawingId);
}

function navigateNcDrawing(delta) {
  const list = ncFilteredDrawingList(state.ncDetail);
  if (!list.length || !state.selectedNodeCheck) return;
  const curId = state.ncSelectedDrawing;
  let idx = list.findIndex((d) => d.drawing_id === curId);
  if (idx >= 0) {
    const next = Math.max(0, Math.min(list.length - 1, idx + delta));
    if (list[next] && list[next].drawing_id !== curId) {
      loadNcDrawingViz(state.selectedNodeCheck, list[next].drawing_id);
    }
    return;
  }
  // 当前图因改真值 / 重打分已掉出判定分档：按区域范围内的原顺序找仍在筛选中的相邻图，避免跳回第 1 张
  const scoped = ncAreaScopedDrawingList(state.ncDetail);
  const allIdx = scoped.findIndex((d) => d.drawing_id === curId);
  const inFilter = new Set(list.map((d) => d.drawing_id));
  if (allIdx < 0) {
    loadNcDrawingViz(state.selectedNodeCheck, list[0].drawing_id);
    return;
  }
  if (delta > 0) {
    for (let i = allIdx + 1; i < scoped.length; i += 1) {
      if (inFilter.has(scoped[i].drawing_id)) {
        loadNcDrawingViz(state.selectedNodeCheck, scoped[i].drawing_id);
        return;
      }
    }
    try { showToast("当前筛选下已无下一张（本图已改出分档）", "ok"); } catch (_) { /* ignore */ }
    return;
  }
  if (delta < 0) {
    for (let i = allIdx - 1; i >= 0; i -= 1) {
      if (inFilter.has(scoped[i].drawing_id)) {
        loadNcDrawingViz(state.selectedNodeCheck, scoped[i].drawing_id);
        return;
      }
    }
    try { showToast("当前筛选下已无上一张（本图已改出分档）", "ok"); } catch (_) { /* ignore */ }
  }
}

function renderNcDrawingsAndViz(detail) {
  const ws = $("nc-viz-workspace");
  const st = String(detail.status || "").toUpperCase();
  const running = st === "RUNNING" || st === "PENDING";
  const allRows = ncDrawingList(detail);
  const doneRows = ncFilteredDrawingList(detail);

  if (ws) {
    if (!allRows.length || running) {
      ws.classList.add("hidden");
      return;
    }
    ws.classList.remove("hidden");
    syncNcFilterSelect();
    syncNcFieldsLegend(detail);
    const sel = $("nc-viz-drawing");
    if (sel) {
      const prev = state.ncSelectedDrawing || sel.value || "";
      sel.innerHTML = doneRows.map((d) => {
        const isFields = String(detail.kind || (detail.summary && detail.summary.kind) || "") === "text_fields";
        const bits = isFields
          ? [
              d.drawing_id,
              d.status,
              (() => {
                if (!d.has_gt) return "";
                const areaKey = String(state.ncAreaFilter || "");
                const f = ncFieldsF1ForFilter(d, areaKey);
                if (f == null) return `P ${ncFmtRate(d.precision)} / R ${ncFmtRate(d.recall)}`;
                const tag = areaKey ? (NC_AREA_FILTER_LABEL[areaKey] || areaKey) : "整图";
                return `${tag}F1 ${ncFmtRate(f)}`;
              })(),
            ]
          : [
              d.drawing_id,
              d.status,
              d.scored_n != null ? `exact ${d.exact_n ?? 0}/${d.scored_n}` : "",
            ];
        return `<option value="${esc(d.drawing_id)}">${esc(bits.filter(Boolean).join(" · "))}</option>`;
      }).join("");
      const pick = (prev && doneRows.some((d) => d.drawing_id === prev))
        ? prev
        : (doneRows[0] && doneRows[0].drawing_id);
      if (pick) {
        sel.value = pick;
        if (!sel._ncBound) {
          sel.onchange = () => {
            if (state.selectedNodeCheck && sel.value) {
              loadNcDrawingViz(state.selectedNodeCheck, sel.value);
            }
          };
          sel._ncBound = true;
        }
        loadNcDrawingViz(state.selectedNodeCheck, pick);
      } else {
        updateNcDrawingPos();
        const dataPane = $("nc-viz-data");
        if (dataPane) dataPane.innerHTML = `<p class="hint muted">当前筛选下无图纸，可点「全部」或其它标签。</p>`;
      }
    }
  }
}

const TABLE_TAG_OPTIONS_FALLBACK = [
  { value: "title_block", label_zh: "标题栏" },
  { value: "bom", label_zh: "明细栏" },
  { value: "bom_body_only", label_zh: "明细续列" },
  { value: "revisions", label_zh: "变更栏" },
  { value: "additional_block", label_zh: "附加栏" },
  { value: "other", label_zh: "杂质/其它" },
];

async function rescoreSelectedNodeCheck() {
  const checkId = state.selectedNodeCheck;
  if (!checkId) {
    alert("请先在校验历史中选择一条记录");
    return;
  }
  const st = String((state.ncDetail && state.ncDetail.status) || "").toUpperCase();
  if (st === "RUNNING" || st === "PENDING") {
    alert("校验进行中，请完成后再刷新结果");
    return;
  }
  const btn = $("btn-nc-rescore");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "刷新中…";
  }
  try {
    const res = await api(`/api/node-checks/${encodeURIComponent(checkId)}/rescore`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    const detail = (res && res.check) || res;
    // 列表状态可能从 PARTIAL→DONE 等，先刷列表再进详情
    state.nodeChecks = await api("/api/node-checks");
    ncRenderHistoryList();
    state.ncDetail = detail;
    await selectNodeCheck(checkId);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "刷新结果";
    }
  }
}

async function refreshNodeChecks() {
  const list = $("nc-list");
  if (!list) return;
  state.nodeChecks = await api("/api/node-checks");
  ncRenderHistoryList();
  if (!state.selectedNodeCheck && state.nodeChecks.length) {
    await selectNodeCheck(state.nodeChecks[0].check_id);
  } else if (state.selectedNodeCheck) {
    await selectNodeCheck(state.selectedNodeCheck);
  } else {
    const box = $("nc-detail-summary");
    if (box) box.innerHTML = "";
    const ws = $("nc-viz-workspace");
    if (ws) ws.classList.add("hidden");
  }
}

async function selectNodeCheck(checkId) {
  if (state.selectedNodeCheck !== checkId) {
    state.ncSelectedDrawing = null;
    state.ncDrawingFilter = "";
    state.ncAreaFilter = "";
    state.ncFieldsArea = "";
    state.ncFieldsSide = "pred";
  }
  state.selectedNodeCheck = checkId;
  document.querySelectorAll("#nc-list .item").forEach((el) => {
    el.classList.toggle("active", el.dataset.checkId === checkId);
  });
  const detail = await api(`/api/node-checks/${encodeURIComponent(checkId)}`);
  state.ncDetail = detail;
  const titleEl = $("nc-detail-title");
  if (titleEl) titleEl.textContent = ncCheckTitle(detail);
  const idEl = $("nc-detail-id");
  if (idEl) idEl.textContent = checkId;

  const prog = detail.progress || {};
  const done = Number(prog.done) || 0;
  const total = Number(prog.total) || 0;
  const st = String(detail.status || "").toUpperCase();
  const running = st === "RUNNING" || st === "PENDING";
  const progBox = $("nc-detail-progress");
  if (progBox) {
    if (running) {
      const pct = total ? ncPct(done, total) : 8;
      progBox.classList.remove("hidden");
      progBox.innerHTML = `<div class="nc-prog-title">
          <span>${st === "PENDING" ? "排队中…" : ((detail.kind === "text_fields" ? "结构化校验进行中" : "打标校验进行中"))}</span>
          <span>${done}/${total || "—"}</span>
        </div>
        <div class="nc-progress-track ${running ? "pulse" : ""}"><i style="width:${pct}%"></i></div>
        <div class="nc-prog-sub">当前图纸：${esc(prog.current || "—")}</div>`;
    } else {
      progBox.classList.add("hidden");
      progBox.innerHTML = "";
    }
  }

  const sum = detail.summary || {};
  const micro = sum.micro || {};
  const isFields = String(detail.kind || sum.kind || "") === "text_fields";
  const exact = Number(micro.exact_n) || 0;
  const scored = Number(micro.scored_n) || 0;
  const box = $("nc-detail-summary");
  if (box) {
    if (running && !(isFields ? (micro.tp != null || micro.drawings_with_gt_n) : scored)) {
      box.innerHTML = `<div class="nc-meta-row">
        <span class="nc-status ${ncStatusClass(detail.status)}">${esc(detail.status)}</span>
        <span>源 Run：${esc(ncRunLabel(detail))}</span>
        <span class="muted">指标将在全部图纸完成后汇总</span>
      </div>`;
    } else if (isFields) {
      const gtDrawings = Number(micro.drawings_with_gt_n)
        || (Array.isArray(sum.drawings)
          ? sum.drawings.filter((d) => d && d.has_gt).length
          : 0);
      const failedN = Array.isArray(sum.drawings)
        ? sum.drawings.filter((d) => d && String(d.status || "").toUpperCase() === "FAILED").length
        : 0;
      const sampleErr = Array.isArray(sum.drawings)
        ? ((sum.drawings.find((d) => d && d.error) || {}).error || "")
        : "";
      const byArea = micro.by_area || {};
      const areaOrder = ["title_block", "bom", "revisions", "additional_block", "technical_requirements"];
      const areaLabels = {
        title_block: "标题栏",
        bom: "明细栏",
        revisions: "变更栏",
        additional_block: "附加栏",
        technical_requirements: "技术要求",
      };
      const areaKpis = areaOrder.map((k) => {
        const b = byArea[k] || {};
        const tp = Number(b.tp) || 0;
        const fp = Number(b.fp) || 0;
        const fn = Number(b.fn) || 0;
        const has = tp + fp + fn > 0 || b.precision != null || b.recall != null;
        const cell = b.cell || {};
        const cTp = Number(cell.tp) || 0;
        const cFp = Number(cell.fp) || 0;
        const cFn = Number(cell.fn) || 0;
        const hasCell = k !== "technical_requirements"
          && (cTp + cFp + cFn > 0 || cell.precision != null || cell.recall != null);
        const cellLine = hasCell
          ? `<div class="s nc-cell-line" title="格子级 micro（一行一格错不影响其它格）">格 F1 ${esc(ncFmtRate(cell.f1))} · P ${esc(ncFmtRate(cell.precision))} · R ${esc(ncFmtRate(cell.recall))} · TP ${cTp}</div>`
          : (k === "technical_requirements" ? "" : `<div class="s nc-cell-line muted">格 —</div>`);
        let headerLine = "";
        if (k === "bom" || k === "revisions") {
          const hdr = b.header || {};
          const hTp = Number(hdr.tp) || 0;
          const hFp = Number(hdr.fp) || 0;
          const hFn = Number(hdr.fn) || 0;
          const hasHdr = hTp + hFp + hFn > 0 || hdr.precision != null || hdr.recall != null;
          const hdrTitle = k === "bom"
            ? "明细表头列名 micro（与正文行分离；正文 F1 不含表头）"
            : "变更表头列名 micro（与正文行分离；正文 F1 不含表头）";
          headerLine = hasHdr
            ? `<div class="s nc-header-line" title="${esc(hdrTitle)}">表头 F1 ${esc(ncFmtRate(hdr.f1))} · P ${esc(ncFmtRate(hdr.precision))} · R ${esc(ncFmtRate(hdr.recall))} · TP ${hTp}</div>`
            : `<div class="s nc-header-line muted">表头 —</div>`;
        }
        return `<div class="metrics-kpi fields-kpi nc-area-kpi" title="${esc(areaLabels[k])} 正文行/字段级 F1（不含表头）；下方为格子级${(k === "bom" || k === "revisions") ? "/表头列名" : ""}">
            <div class="k">${esc(areaLabels[k])}</div>
            <div class="v">${has ? `F1 ${esc(ncFmtRate(b.f1))}` : "—"}</div>
            <div class="s">${has ? `行 P ${esc(ncFmtRate(b.precision))} · R ${esc(ncFmtRate(b.recall))} · TP ${tp}` : "本批无该区域"}</div>
            ${cellLine}
            ${headerLine}
          </div>`;
      }).join("");
      const failBanner = (failedN > 0 && !gtDrawings)
        ? `<div class="bad" style="margin:.5rem 0">全部/多数图纸失败（${failedN} 张）。${sampleErr ? `样例：${esc(String(sampleErr).slice(0, 220))}` : ""} 请确认 text-extract(:8070) 可达后重跑。</div>`
        : "";
      box.innerHTML = `<div class="nc-meta-row">
          <span class="nc-status ${ncStatusClass(detail.status)}">${esc(detail.status)}</span>
          <span>源 Run：${esc(ncRunLabel(detail))}</span>
          <span>输入：GT-A + GT-T → OCR/抽取</span>
          <span>对照：GT-E</span>
        </div>
        ${failBanner}
        <div class="metrics-kpis">
          <div class="metrics-kpi" title="字段/行级 micro Precision；下方为格子级">
            <div class="k">结构化 · Precision</div>
            <div class="v">${esc(ncFmtRate(micro.precision))}</div>
            <div class="s">行 TP ${esc(String(micro.tp ?? 0))} / Pred ${esc(String((Number(micro.tp)||0)+(Number(micro.fp)||0)))}</div>
            ${(() => {
              const c = micro.cell || {};
              const has = (Number(c.tp)||0)+(Number(c.fp)||0)+(Number(c.fn)||0) > 0 || c.precision != null;
              return has
                ? `<div class="s nc-cell-line" title="格子级 micro Precision">格 P ${esc(ncFmtRate(c.precision))} · TP ${esc(String(c.tp ?? 0))}</div>`
                : `<div class="s nc-cell-line muted">格 —</div>`;
            })()}
          </div>
          <div class="metrics-kpi" title="字段/行级 micro Recall；下方为格子级">
            <div class="k">结构化 · Recall</div>
            <div class="v">${esc(ncFmtRate(micro.recall))}</div>
            <div class="s">行 TP ${esc(String(micro.tp ?? 0))} / GT ${esc(String((Number(micro.tp)||0)+(Number(micro.fn)||0)))}</div>
            ${(() => {
              const c = micro.cell || {};
              const has = (Number(c.tp)||0)+(Number(c.fp)||0)+(Number(c.fn)||0) > 0 || c.recall != null;
              return has
                ? `<div class="s nc-cell-line" title="格子级 micro Recall">格 R ${esc(ncFmtRate(c.recall))} · TP ${esc(String(c.tp ?? 0))}</div>`
                : `<div class="s nc-cell-line muted">格 —</div>`;
            })()}
          </div>
          <div class="metrics-kpi" title="行级 F1；下方为格子级 F1（一行一格错不影响其它格）">
            <div class="k">结构化 · F1</div>
            <div class="v">${esc(ncFmtRate(micro.f1))}</div>
            <div class="s">行 · 错检 ${esc(String(micro.wrong_n ?? 0))} · 有真值 ${esc(String(gtDrawings))} 张</div>
            ${(() => {
              const c = micro.cell || {};
              const has = (Number(c.tp)||0)+(Number(c.fp)||0)+(Number(c.fn)||0) > 0 || c.f1 != null;
              return has
                ? `<div class="s nc-cell-line" title="格子级 micro F1">格 F1 ${esc(ncFmtRate(c.f1))} · P ${esc(ncFmtRate(c.precision))} · R ${esc(ncFmtRate(c.recall))}</div>`
                : `<div class="s nc-cell-line muted">格 —</div>`;
            })()}
          </div>
          <div class="metrics-kpi muted-kpi" title="校验墙钟耗时">
            <div class="k">耗时</div>
            <div class="v">${esc(ncFmtDuration(detail.duration_sec))}${detail.duration_live ? "…" : ""}</div>
            <div class="s">${detail.duration_live ? "进行中" : "墙钟"}</div>
          </div>
        </div>
        <div class="metrics-kpis nc-area-kpis">${areaKpis}</div>`;
    } else {
      const noneN = Number(micro.none_correct_n) || 0;
      const partialN = Number(micro.partial_n) || 0;
      const gtDrawings = Number(micro.drawings_with_gt_n)
        || (Array.isArray(sum.drawings)
          ? sum.drawings.filter((d) => d && Number(d.scored_n) > 0).length
          : 0);
      const ePct = scored ? ncPct(exact, scored) : 0;
      const nPct = scored ? ncPct(noneN, scored) : 0;
      const pPct = scored ? ncPct(partialN, scored) : 0;
      box.innerHTML = `<div class="nc-meta-row">
          <span class="nc-status ${ncStatusClass(detail.status)}">${esc(detail.status)}</span>
          <span>源 Run：${esc(ncRunLabel(detail))}</span>
          <span>切片：${esc(detail.crop_source === "pred" ? "Run 预测框" : "GT-A 真值框")}</span>
          <span>few-shot：${detail.fewshot_enabled ? `开 (n=${detail.fewshot_n ?? sum.fewshot_n ?? "—"})` : "关/未知"}</span>
        </div>
        <div class="metrics-kpis">
          <div class="metrics-kpi tags-kpi" title="文本区域业务标签是否与打标真值完全一致（与量化页口径相同）">
            <div class="k">语义标签确认 · 完全正确</div>
            <div class="v">${esc(ncFmtRate(micro.exact_rate))}</div>
            <div class="s">对了 ${exact} / 共评 ${scored || 0} 处</div>
            <div class="s">已有真值：${esc(String(gtDrawings))} 张图</div>
          </div>
          <div class="metrics-kpi tags-kpi" title="细标签与真值完全没有交集（含没标出来）">
            <div class="k">语义标签 · 完全没选对</div>
            <div class="v">${esc(ncFmtRate(micro.none_correct_rate))}</div>
            <div class="s">${noneN} / 共评 ${scored || 0} 处</div>
            <div class="s">一个真值标签都没对上</div>
          </div>
          <div class="metrics-kpi tags-kpi" title="有对上的标签，但仍少选或多选">
            <div class="k">语义标签 · 少选或多选</div>
            <div class="v">${esc(ncFmtRate(micro.partial_rate))}</div>
            <div class="s">${partialN} / 共评 ${scored || 0} 处</div>
            <div class="s">部分对，但漏了或多了</div>
          </div>
          <div class="metrics-kpi muted-kpi">
            <div class="k">已评实例</div>
            <div class="v">${esc(String(scored || 0))}</div>
            <div class="s">无 GT-T 图不计分母</div>
          </div>
          <div class="metrics-kpi muted-kpi" title="校验墙钟耗时（started_at → finished_at）">
            <div class="k">耗时</div>
            <div class="v">${esc(ncFmtDuration(detail.duration_sec))}${detail.duration_live ? "…" : ""}</div>
            <div class="s">${detail.duration_live ? "进行中" : "墙钟"}</div>
          </div>
        </div>
        <div class="nc-stack-legend">
          <span class="lg-exact">完全正确 ${exact}</span>
          <span class="lg-wrong">完全没选对 ${noneN}</span>
          <span class="lg-miss">少选或多选 ${partialN}</span>
        </div>
        <div class="nc-stack-bar" title="完全正确 / 完全没选对 / 少选或多选（三者互斥，与量化页一致）">
          <i class="seg-exact" style="width:${ePct}%"></i>
          <i class="seg-wrong" style="width:${nPct}%"></i>
          <i class="seg-miss" style="width:${pPct}%"></i>
        </div>`;
    }
  }

  renderNcDrawingsAndViz(detail);
  refreshNcSnapshots().catch(() => {});

  const rescoreBtn = $("btn-nc-rescore");
  if (rescoreBtn) {
    rescoreBtn.disabled = running;
    rescoreBtn.title = running
      ? "校验进行中，完成后可刷新"
      : (isFields
        ? "用数据集里最新的 GT-E 重打分，不重跑抽取"
        : "用数据集里最新的 GT-T 标签重打分，不重跑 VLM");
  }

  if (state.nodeCheckPollTimer) {
    clearTimeout(state.nodeCheckPollTimer);
    state.nodeCheckPollTimer = null;
  }
  if (running) {
    state.nodeCheckPollTimer = setTimeout(() => {
      api("/api/node-checks").then((list) => {
        state.nodeChecks = list || [];
        ncRenderHistoryList();
      }).catch(() => {});
      selectNodeCheck(checkId).catch(() => {});
    }, 2000);
  }
}

async function startNodeCheckFromRun(runId) {
  await switchTab("node_check");
  await refreshNodeCheckPanel();
  const sel = $("nc-source-run");
  if (sel && runId) sel.value = runId;
  const st = $("nc-start-status");
  if (st) st.textContent = `已选源 Run：${runId}，可点「开始打标校验」`;
}

function refreshNodeCheckPanel() {
  const sel = $("nc-source-run");
  if (!sel) return Promise.resolve();
  const prev = sel.value || state.selectedRun || "";
  return api("/api/runs").then((runs) => {
    state.runs = runs || state.runs;
    sel.innerHTML = (state.runs || []).map((r) =>
      `<option value="${esc(r.run_id)}">${esc(r.name || r.run_id)} · ${esc(r.status)}</option>`
    ).join("");
    if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
  }).then(() => refreshNcSnapshots());
}

function ncTrendZh(t) {
  return ({ improved: "变好", regressed: "变差", same: "持平", changed: "变化", "n/a": "—" })[t] || t || "—";
}

function ncFmtCmpVal(v, unit) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  if (unit === "rate") return ncFmtRate(v);
  if (unit === "sec") return ncFmtDuration(v);
  return String(Math.round(Number(v) * 1000) / 1000);
}

function ncFmtCmpDelta(delta, unit) {
  if (delta == null || Number.isNaN(Number(delta))) return "—";
  const n = Number(delta);
  const sign = n > 0 ? "+" : "";
  if (unit === "rate") return `${sign}${(n * 100).toFixed(1)}pp`;
  if (Math.abs(n - Math.round(n)) < 1e-9) return `${sign}${Math.round(n)}`;
  return `${sign}${Math.round(n * 1000) / 1000}`;
}

async function refreshNcSnapshots() {
  const listEl = $("nc-snap-list");
  if (!listEl) return;
  try {
    const data = await api("/api/node-checks/snapshots?limit=60");
    state.ncSnapshots = data.items || [];
    const items = state.ncSnapshots;
    if (!items.length) {
      listEl.innerHTML = `<span class="muted">暂无镜像。校验完成后点「打成镜像」即可留档。</span>`;
      return;
    }
    listEl.innerHTML = `<table class="metrics-table metrics-snap-table"><thead><tr>
      <th>标签</th><th>时间</th><th>exact</th><th>源 Run</th><th>源校验</th><th></th>
    </tr></thead><tbody>${items.map((it) => `<tr>
      <td><strong>${esc(it.label || it.snap_id)}</strong>${it.note ? `<div class="muted sm">${esc(it.note)}</div>` : ""}</td>
      <td class="muted">${esc(String(it.created_at || "").replace("T", " ").replace("Z", "") || "—")}</td>
      <td>${esc(ncFmtRate(it.exact_rate))} <span class="muted">(${esc(String(it.exact_n ?? "—"))}/${esc(String(it.scored_n ?? "—"))})</span></td>
      <td class="muted">${esc(it.source_run_name || it.source_run_id || "—")}</td>
      <td class="muted"><code>${esc(it.source_check_id || "—")}</code></td>
      <td class="snap-actions">
        <button type="button" class="ghost sm" data-nc-snap-cmp="${esc(it.snap_id)}">对比</button>
        <button type="button" class="ghost sm" data-nc-snap-ren="${esc(it.snap_id)}">改名</button>
        <button type="button" class="ghost sm danger" data-nc-snap-del="${esc(it.snap_id)}">删除</button>
      </td>
    </tr>`).join("")}</tbody></table>`;
    listEl.querySelectorAll("[data-nc-snap-cmp]").forEach((btn) => {
      btn.onclick = () => openNcCompareModal(btn.getAttribute("data-nc-snap-cmp")).catch((e) => alert(e.message));
    });
    listEl.querySelectorAll("[data-nc-snap-ren]").forEach((btn) => {
      btn.onclick = () => renameNcSnapshot(btn.getAttribute("data-nc-snap-ren")).catch((e) => alert(e.message));
    });
    listEl.querySelectorAll("[data-nc-snap-del]").forEach((btn) => {
      btn.onclick = () => deleteNcSnapshot(btn.getAttribute("data-nc-snap-del")).catch((e) => alert(e.message));
    });
  } catch (e) {
    listEl.innerHTML = `<span class="bad">加载镜像失败：${esc(e.message || String(e))}</span>`;
  }
}

async function createNcSnapshotFromUi() {
  const checkId = state.selectedNodeCheck;
  if (!checkId) {
    alert("请先选择一条校验历史");
    return;
  }
  const st = String((state.ncDetail && state.ncDetail.status) || "").toUpperCase();
  if (st === "RUNNING" || st === "PENDING") {
    alert("校验进行中，完成后才能打镜像");
    return;
  }
  const stamp = new Date().toISOString().slice(0, 16).replace("T", " ");
  const defaultLabel = `打标镜像 ${stamp}`;
  const label = prompt("镜像标签（便于以后辨认）", defaultLabel);
  if (label == null) return;
  if (!String(label).trim()) {
    alert("标签不能为空");
    return;
  }
  const note = prompt("备注（可选，例如：改 few-shot 前）", "") || "";
  const res = await api("/api/node-checks/snapshots", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ check_id: checkId, label: String(label).trim(), note }),
  });
  showToast(`已打镜像：${(res.snapshot && res.snapshot.label) || label}`, "ok");
  const panel = $("nc-snap-panel");
  if (panel) panel.open = true;
  await refreshNcSnapshots();
}

async function renameNcSnapshot(snapId) {
  const it = (state.ncSnapshots || []).find((x) => x.snap_id === snapId);
  const next = prompt("新标签", (it && it.label) || snapId);
  if (next == null) return;
  if (!String(next).trim()) {
    alert("标签不能为空");
    return;
  }
  await api(`/api/node-checks/snapshots/${encodeURIComponent(snapId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label: String(next).trim() }),
  });
  await refreshNcSnapshots();
}

async function deleteNcSnapshot(snapId) {
  const it = (state.ncSnapshots || []).find((x) => x.snap_id === snapId);
  if (!confirm(`确认删除镜像「${(it && it.label) || snapId}」？`)) return;
  await api(`/api/node-checks/snapshots/${encodeURIComponent(snapId)}`, { method: "DELETE" });
  await refreshNcSnapshots();
}

function renderNcCompareDiff(diff) {
  const panel = $("nc-cmp-panel");
  if (!panel) return;
  const b = diff.baseline || {};
  const c = diff.candidate || {};
  const sum = diff.summary || {};
  const warn = (diff.warnings || []).map((w) => `<li>${esc(w)}</li>`).join("");
  const overall = (diff.overall_rows || []).map((r) => `<tr class="trend-${esc(r.trend || "")}">
      <td>${esc(r.title || r.key)}</td>
      <td>${esc(ncFmtCmpVal(r.baseline, r.unit))}</td>
      <td>${esc(ncFmtCmpVal(r.candidate, r.unit))}</td>
      <td>${esc(ncFmtCmpDelta(r.delta, r.unit))}</td>
      <td>${esc(ncTrendZh(r.trend))}</td>
    </tr>`).join("");
  const drawings = (diff.drawing_rows || []).map((r) => {
    const bb = r.baseline || {};
    const cc = r.candidate || {};
    const dd = r.delta || {};
    return `<tr class="trend-${esc(r.trend || "")}">
      <td><code>${esc(r.drawing_id)}</code></td>
      <td>${esc(ncFmtRate(bb.exact_rate))} (${esc(String(bb.exact_n ?? "—"))}/${esc(String(bb.scored_n ?? "—"))})</td>
      <td>${esc(ncFmtRate(cc.exact_rate))} (${esc(String(cc.exact_n ?? "—"))}/${esc(String(cc.scored_n ?? "—"))})</td>
      <td>e ${esc(ncFmtCmpDelta(dd.exact_n, "count"))} · m ${esc(ncFmtCmpDelta(dd.miss_n, "count"))} · w ${esc(ncFmtCmpDelta(dd.wrong_n, "count"))}</td>
      <td>${esc(ncTrendZh(r.trend))}</td>
    </tr>`;
  }).join("");
  panel.classList.remove("hidden");
  panel.innerHTML = `
    <div class="metrics-cmp-head">
      <h3>单节点对比</h3>
      <p class="hint">基线 <strong>${esc(b.label || b.id)}</strong>（${esc(b.kind)}）
        → 本次 <strong>${esc(c.label || c.id)}</strong>（${esc(c.kind)}）
        · 总体 变好 ${esc(String(sum.improved || 0))} / 变差 ${esc(String(sum.regressed || 0))} / 持平 ${esc(String(sum.same || 0))}
        · 按图 变好 ${esc(String(sum.drawings_improved || 0))} / 变差 ${esc(String(sum.drawings_regressed || 0))}</p>
      ${warn ? `<ul class="hint warn-list">${warn}</ul>` : ""}
      <button type="button" class="ghost sm" id="btn-nc-cmp-close">关闭对比</button>
    </div>
    <h4 class="nc-cmp-sub">总体量化</h4>
    <table class="metrics-table"><thead><tr>
      <th>指标</th><th>基线</th><th>本次</th><th>Δ</th><th>趋势</th>
    </tr></thead><tbody>${overall || `<tr><td colspan="5" class="muted">无总体指标</td></tr>`}</tbody></table>
    <h4 class="nc-cmp-sub">按图结果</h4>
    <table class="metrics-table"><thead><tr>
      <th>drawing_id</th><th>基线 exact</th><th>本次 exact</th><th>Δ exact/miss/wrong</th><th>趋势</th>
    </tr></thead><tbody>${drawings || `<tr><td colspan="5" class="muted">无按图数据</td></tr>`}</tbody></table>`;
  const closeBtn = $("btn-nc-cmp-close");
  if (closeBtn) {
    closeBtn.onclick = () => {
      panel.classList.add("hidden");
      panel.innerHTML = "";
    };
  }
  panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function openNcCompareModal(preferSnapId) {
  const checkId = state.selectedNodeCheck;
  if (!checkId) {
    alert("请先选择当前校验任务（作为「本次」）");
    return;
  }
  await refreshNcSnapshots();
  const snaps = state.ncSnapshots || [];
  const checks = (state.nodeChecks || []).filter((c) => {
    const st = String(c.status || "").toUpperCase();
    return c.check_id !== checkId && (st === "DONE" || st === "PARTIAL");
  });
  if (!snaps.length && !checks.length) {
    alert("还没有可对比的基线。请先「打成镜像」，或保留其它已完成的校验任务。");
    return;
  }
  let overlay = $("nc-cmp-modal");
  if (overlay) overlay.remove();
  overlay = document.createElement("div");
  overlay.id = "nc-cmp-modal";
  overlay.className = "modal-overlay";
  overlay.setAttribute("role", "dialog");
  const snapOpts = snaps.map((it) => {
    const sel = preferSnapId && it.snap_id === preferSnapId ? " selected" : "";
    return `<option value="snap:${esc(it.snap_id)}"${sel}>镜像 · ${esc(it.label || it.snap_id)} · ${esc(ncFmtRate(it.exact_rate))}</option>`;
  }).join("");
  const checkOpts = checks.map((c) =>
    `<option value="check:${esc(c.check_id)}">校验 · ${esc(ncRunLabel(c))} · ${esc(c.check_id)}</option>`
  ).join("");
  overlay.innerHTML = `
    <div class="modal-panel rerun-modal-panel metrics-cmp-modal-panel">
      <h3>与镜像 / 校验对比</h3>
      <p class="hint">基线可选历史镜像或其它已完成校验；本次默认用当前选中的校验。</p>
      <label class="block-label">基线
        <select id="nc-cmp-base">${snapOpts}${checkOpts}</select>
      </label>
      <p class="muted sm">本次：当前校验 <code>${esc(checkId)}</code></p>
      <div class="actions compact">
        <button type="button" class="primary sm" id="nc-cmp-ok">开始对比</button>
        <button type="button" class="ghost sm" id="nc-cmp-cancel">取消</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
  const close = () => { overlay.remove(); };
  $("nc-cmp-cancel").onclick = close;
  overlay.onclick = (e) => { if (e.target === overlay) close(); };
  $("nc-cmp-ok").onclick = async () => {
    const base = $("nc-cmp-base").value;
    if (!base) return;
    try {
      const diff = await api("/api/node-checks/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          baseline: base,
          candidate: `check:${checkId}`,
        }),
      });
      close();
      renderNcCompareDiff(diff);
    } catch (e) {
      alert(e.message || String(e));
    }
  };
}

async function startNodeCheck() {
  const runId = ($("nc-source-run") && $("nc-source-run").value) || "";
  if (!runId) {
    alert("请选择源 Run");
    return;
  }
  const kind = (($("nc-kind") && $("nc-kind").value) || "table_tags").trim();
  const cropSource = kind === "text_fields"
    ? "gt_a"
    : (($("nc-crop-source") && $("nc-crop-source").value) || "gt_a");
  const st = $("nc-start-status");
  if (st) st.textContent = kind === "text_fields" ? "已创建，后台结构化抽取中…" : "已创建，后台打标中…";
  try {
    const man = await api("/api/node-checks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_run_id: runId,
        kind,
        crop_source: cropSource,
      }),
    });
    state.selectedNodeCheck = man.check_id;
    await refreshNodeChecks();
    if (st) st.textContent = `已创建「${ncRunLabel(man)}」· ${man.check_id}`;
  } catch (e) {
    if (st) st.textContent = "";
    alert(e.message || String(e));
  }
}

function syncNcKindUi() {
  const kind = (($("nc-kind") && $("nc-kind").value) || "table_tags").trim();
  const isFields = kind === "text_fields";
  const hint = $("nc-start-hint");
  if (hint) {
    hint.innerHTML = isFields
      ? "结构化节点：按 <strong>GT-A 真值框</strong>切片，注入 <strong>GT-T 真值标签</strong>后只跑 OCR+字段抽取，再与 <strong>GT-E</strong> 对比。不消费 Run 推理中间结果。当前仅 PDF 文本轨。"
      : "默认按 <strong>GT-A 真值框</strong>切片后只重跑打标（隔离打标节点），再与 GT-T 对比；可选「源 Run 预测框」做联合评测。结果写入 <code>node_checks/</code>，不改原 Run stages。";
  }
  const crop = $("nc-crop-source");
  if (crop) {
    crop.disabled = isFields;
    if (isFields) crop.value = "gt_a";
  }
  const btn = $("btn-nc-start");
  if (btn) btn.textContent = isFields ? "开始结构化校验" : "开始打标校验";
}

async function rerunRun(runId) {
  const run = (state.runs || []).find((r) => r.run_id === runId);
  const label = (run && (run.name || run.run_id)) || runId;
  const auditSource = String((run && run.audit_source) || "pred");
  const choice = await openRerunModal(label, auditSource);
  if (!choice) return;
  try {
    if (choice.auto_snapshot) {
      const stamp = new Date().toISOString().slice(0, 19).replace("T", " ");
      try {
        await api("/api/metrics/snapshots", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            run_id: runId,
            label: `重跑前 ${stamp}`,
            note: `重跑「${label}」前自动保存`,
          }),
        });
      } catch (snapErr) {
        const go = confirm(`自动打镜像失败：${snapErr.message || snapErr}\n仍要继续重跑吗？`);
        if (!go) return;
      }
    }
    await api(`/api/runs/${encodeURIComponent(runId)}/rerun`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reuse_parse: !!choice.reuse_parse }),
    });
    await selectRun(runId);
    switchTab("runs");
    refreshMetricsSnapshots().catch(() => {});
  } catch (e) { alert(e.message); }
}

/**
 * 重跑确认弹窗。
 * - 推理 Run：可选「复用解析缓存」
 * - 真值送审 Run：固定仍按原模式送审（后端也会保留 audit_source 并关闭复用解析）
 */
function openRerunModal(label, auditSource = "pred") {
  return new Promise((resolve) => {
    let overlay = $("rerun-modal");
    if (overlay) overlay.remove();
    overlay = document.createElement("div");
    overlay.id = "rerun-modal";
    overlay.className = "modal-overlay hidden";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.innerHTML = `
      <div class="modal-panel rerun-modal-panel">
        <h3>确认重跑</h3>
        <p class="rerun-modal-msg muted"></p>
        <p class="rerun-modal-mode hint"></p>
        <div class="rerun-modal-opts"></div>
        <p class="hint rerun-modal-warn">将覆盖该 Run 的原有结果（图纸产物与报告）。若要比改代码前后的量化数，请先打镜像或勾选下方「重跑前自动打镜像」。</p>
        <div class="actions compact">
          <button type="button" class="primary sm" id="rerun-modal-ok">确认重跑</button>
          <button type="button" class="ghost sm" id="rerun-modal-cancel">取消</button>
        </div>
      </div>`;
    document.body.appendChild(overlay);

    const src = String(auditSource || "pred").toLowerCase();
    const isTextOracle = src === "gt_e";
    const isAnnOracle = src === "gt_ann";
    const isOracle = isTextOracle || isAnnOracle;

    const msg = overlay.querySelector(".rerun-modal-msg");
    if (msg) msg.textContent = `确认重跑「${label}」？`;

    const modeEl = overlay.querySelector(".rerun-modal-mode");
    if (modeEl) {
      if (isAnnOracle) {
        modeEl.innerHTML = `本实验是<strong>标注真值送审</strong>：重跑仍用数据集里的<strong>人工标注信息</strong>重新送审，不会改成普通推理，也不跑版面/字段解析。`;
      } else if (isTextOracle) {
        modeEl.innerHTML = `本实验是<strong>文本真值送审</strong>：重跑仍用数据集里的<strong>字段真值</strong>重新送审，不会改成普通推理，也不跑版面/字段解析。`;
      } else {
        modeEl.innerHTML = `本实验是<strong>推理全链路</strong>：可选择是否复用已有解析结果，只重新跑审核。`;
      }
    }

    const opts = overlay.querySelector(".rerun-modal-opts");
    if (opts) {
      let body = "";
      if (isOracle) {
        body = `
          <ul class="rerun-mode-bullets muted">
            <li>送审方式与首次开跑相同（${isAnnOracle ? "标注真值" : "字段真值"}）</li>
            <li>已保存的业务期望真值不会被覆盖；未标的可之后在「链路溯源」补标</li>
            <li>确认后即按上述方式重新审核（无需勾选「复用解析」）</li>
          </ul>`;
      } else {
        body = `
          <label class="parse-opt rerun-reuse-opt">
            <input type="checkbox" id="rerun-reuse-parse" checked />
            复用解析缓存（仅重新审核；无缓存或复用失败时自动回退全量解析）
          </label>`;
      }
      body += `
          <label class="parse-opt rerun-reuse-opt">
            <input type="checkbox" id="rerun-auto-snap" checked />
            重跑前自动打镜像（保存当前量化汇总，便于之后对比）
          </label>`;
      opts.innerHTML = body;
    }

    const close = (val) => {
      overlay.classList.add("hidden");
      overlay.onclick = null;
      resolve(val);
    };
    const cb = $("rerun-reuse-parse");
    if (cb && !isOracle) cb.checked = true;
    const autoSnap = $("rerun-auto-snap");
    if (autoSnap) autoSnap.checked = true;

    $("rerun-modal-ok").onclick = () => {
      const snap = !!(autoSnap && autoSnap.checked);
      if (isOracle) close({ reuse_parse: false, auto_snapshot: snap });
      else close({ reuse_parse: !!(cb && cb.checked), auto_snapshot: snap });
    };
    $("rerun-modal-cancel").onclick = () => close(null);
    overlay.onclick = (e) => {
      if (e.target === overlay) close(null);
    };
    overlay.classList.remove("hidden");
  });
}

function trackBadgeClass(stateKey) {
  return ({
    done: "ok",
    running: "run",
    pending: "wait",
    failed: "bad",
    stale: "stale",
    skipped: "skip",
  }[stateKey] || "wait");
}

function renderRunTimeline(run) {
  const el = $("run-pipeline-board");
  if (!el) return;
  const tl = run && run.run_timeline;
  if (!tl || !(tl.drawings || []).length) {
    if (run && run.pipeline_status) renderPipelineBoard(run.pipeline_status);
    else el.innerHTML = '<span class="muted">选择 Run 查看流程进度</span>';
    return;
  }

  const nodeIcon = (st) => ({ done: "✓", running: "…", wait: "○", failed: "✗", skip: "−", stale: "!" }[st] || "○");

  function renderNodes(nodes, depth) {
    return (nodes || []).map((n) => {
      const cls = `tl-node depth-${depth} state-${n.state || "wait"}${n.emphasis_fail ? " emph-fail" : ""}`;
      let html = `<div class="${cls}">`;
      html += `<span class="tl-branch">${depth ? "└ " : ""}</span>`;
      html += `<span class="tl-icon">${nodeIcon(n.state)}</span>`;
      html += `<span class="tl-title">${esc(n.title)}</span>`;
      if (n.label) html += `<span class="tl-label">${esc(n.label)}</span>`;
      if (n.state === "skip") {
        html += `<span class="tl-dur skip">不计时</span>`;
      } else if (n.duration_sec != null) {
        html += `<span class="tl-dur">${Number(n.duration_sec).toFixed(1)}s</span>`;
      }
      html += `</div>`;
      if (n.children && n.children.length) html += renderNodes(n.children, depth + 1);
      return html;
    }).join("");
  }

  let html = `<div class="tl-header">${esc(tl.header)}</div>`;
  (tl.drawings || []).forEach((d) => {
    html += `<div class="tl-drawing-head">[${esc(d.index)}] 开始处理：<strong>${esc(d.drawing_id)}</strong>`
      + `${d.reuse_parse ? ' <span class="tl-label">· 复用解析</span>' : ""}`
      + `${String(d.status || "").toUpperCase() === "SKIPPED" ? ' <span class="tl-label">· 无 GT-E 跳过</span>' : ""}</div>`;
    html += `<div class="tl-tree">${renderNodes(d.nodes, 0)}</div>`;
    const tm = d.timings || {};
    const hasMeta = d.wall_sec != null || tm.parse_text_sec != null
      || tm.parse_ann_sec != null || tm.audit_text_sec != null || tm.audit_ann_sec != null
      || tm.queue_wait_sec != null || tm.elapsed_with_queue_sec != null || tm.active_sec != null;
    if (hasMeta) {
      html += `<div class="tl-meta">`;
      const active = tm.active_sec != null ? tm.active_sec : d.wall_sec;
      const queue = tm.queue_wait_sec;
      let withQ = tm.elapsed_with_queue_sec;
      if (withQ == null && active != null && queue != null) withQ = Math.round((Number(active) + Number(queue)) * 1000) / 1000;
      const headLines = [];
      if (active != null) headLines.push(`有效 ${active}s`);
      if (queue != null) headLines.push(`排队 ${queue}s`);
      if (withQ != null) headLines.push(`含排队 ${withQ}s`);
      if (headLines.length) {
        html += headLines.map((line) => `<div class="tl-lat-line">${esc(line)}</div>`).join("");
      }
      const bits = [];
      if (tm.parse_text_sec != null) bits.push(`文本解析 ${tm.parse_text_sec}s`);
      if (tm.parse_ann_sec != null) bits.push(`标注解析 ${tm.parse_ann_sec}s`);
      if (tm.audit_text_sec != null) bits.push(`文本审核 ${tm.audit_text_sec}s`);
      if (tm.audit_ann_sec != null) bits.push(`标注审核 ${tm.audit_ann_sec}s`);
      if (bits.length) html += `<div class="tl-lat-line">${esc(bits.join(" · "))}</div>`;
      // 审核汇总 / failure_class（audit_content）已在树上「审核结果」节点体现，此处不再重复
      html += `</div>`;
    }
  });
  if (tl.footer) html += `<div class="tl-footer">${esc(tl.footer)}</div>`;
  el.innerHTML = html;
}

function renderPipelineBoard(ps) {
  const el = $("run-pipeline-board");
  if (!el || !ps) {
    if (el) el.innerHTML = '<span class="muted">选择 Run 查看结构化进度</span>';
    return;
  }
  const prog = ps.progress || {};
  const parse = ps.parse_tracks || {};
  const audit = ps.audit_tracks || {};
  const jobs = ps.gateway_jobs || [];
  const jobLine = jobs.map((j) =>
    `<div class="pipe-job"><code>${esc(j.job_id || "—")}</code> · ${esc(j.status || "?")}${j.page ? ` · p${j.page}` : ""}${j.error ? ` · ${esc(j.error)}` : ""}</div>`
  ).join("") || '<div class="muted">—</div>';

  el.innerHTML = `
    <div class="pipe-head">
      <span class="pill ${ps.run_status === "RUNNING" ? "run" : ps.run_status === "DONE" ? "ok" : ""}">${esc(ps.run_status || "?")}</span>
      <span>图纸 <strong>${esc(ps.current_drawing || "—")}</strong> · ${prog.done || 0}/${prog.total || 0}`
      + (prog.skipped ? ` · 跳过 ${prog.skipped}` : "")
      + `</span>
      ${ps.wall_sec != null ? `<span>总耗时 ${ps.wall_sec}s</span>` : ""}
      ${ps.audit_overall ? `<span>审核 ${esc(ps.audit_overall)}</span>` : ""}
    </div>
    <div class="pipe-grid">
      <div class="pipe-col">
        <div class="pipe-title">解析服务</div>
        <div class="pipe-track"><span>文本轨</span><span class="track-badge ${trackBadgeClass(parse.text && parse.text.state)}">${esc((parse.text && parse.text.label) || "—")}</span></div>
        <div class="pipe-track"><span>标注轨</span><span class="track-badge ${trackBadgeClass(parse.annotations && parse.annotations.state)}">${esc((parse.annotations && parse.annotations.label) || "—")}</span></div>
      </div>
      <div class="pipe-col">
        <div class="pipe-title">审核服务</div>
        <div class="pipe-track"><span>文本轨</span><span class="track-badge ${trackBadgeClass(audit.text && audit.text.state)}">${esc((audit.text && audit.text.label) || "—")}</span></div>
        <div class="pipe-track"><span>标注轨</span><span class="track-badge ${trackBadgeClass(audit.annotations && audit.annotations.state)}">${esc((audit.annotations && audit.annotations.label) || "—")}</span></div>
      </div>
      <div class="pipe-col wide">
        <div class="pipe-title">Gateway Job · ${esc(ps.job_status || "—")}</div>
        ${jobLine}
      </div>
    </div>`;
}

async function selectRun(runId) {
  state.selectedRun = runId;
  const r = await api(`/api/runs/${runId}`);
  $("run-log").textContent = r.log_tail || "(暂无日志)";
  renderRunTimeline(r);
  $("btn-dl-report").href = `/api/runs/${runId}/report/download`;
  const lat = r.latency || {};
  const active = lat.active || lat.wall_clock || {};
  const queue = lat.queue_wait || {};
  const withQ = lat.with_queue || {};
  const runTotal = lat.run_total_sec;
  const model = r.model || {};
  const llm = model.llm || {};
  const vlm = model.vlm || {};
  const lines = [];
  if (model.provider_id || llm.model_name || vlm.model_name) {
    lines.push(
      `平台/模型：${model.provider_id || "—"} · LLM=${llm.model_name || "—"} · VLM=${vlm.model_name || "—"}`
    );
  }
  if (active.count || runTotal != null) {
    if (active.count) {
      lines.push(
        `§7 有效：n=${active.count} mean=${active.mean}s P50=${active.p50}s P95=${active.p95}s max=${active.max}s`
      );
    }
    if (queue.count) {
      lines.push(`排队：mean=${queue.mean}s P50=${queue.p50}s`);
    }
    if (withQ.count) {
      lines.push(`含排队：mean=${withQ.mean}s P50=${withQ.p50}s max=${withQ.max}s`);
    }
    if (runTotal != null) {
      lines.push(`本次实验总耗时：${runTotal}s`);
    }
  } else if (!lines.length) {
    lines.push("§7 耗时：尚无样本（跑完后汇总）");
  } else {
    lines.push("§7 耗时：尚无样本（跑完后汇总）");
  }
  $("run-latency").innerHTML = lines.map((line) => `<div class="lat-line">${esc(line)}</div>`).join("");
  const drawings = r.drawings || [];
  $("trace-drawing").innerHTML = drawings.map((d) =>
    `<option value="${esc(d.drawing_id)}">${esc(d.drawing_id)} [${esc(d.status)}${d.failure_class ? "/" + esc(d.failure_class) : ""}]</option>`
  ).join("") || "<option>—</option>";
  await refreshRuns();
  if (["PENDING", "RUNNING"].includes(r.status)) startPoll();
  else stopPoll();
}

function startPoll() {
  stopPoll();
  state.pollTimer = setInterval(() => {
    if (state.selectedRun) selectRun(state.selectedRun).catch(() => {});
  }, 2500);
}
function stopPoll() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  state.pollTimer = null;
}

$("btn-run-create").onclick = async () => {
  const dataset_id = $("run-dataset").value;
  const { package_ids, package_names } = selectedPackagePayload();
  if (!dataset_id) return alert("请选择数据集");
  if (!package_ids.length) return alert("请选择规则包");
  const parse_tracks = selectedParseTracks();
  const reuse_parse = selectedReuseParse();
  const parse_source_run_id = selectedParseSourceRunId();
  try {
    const body = {
      dataset_id,
      package_ids,
      package_names,
      name: $("run-name").value.trim(),
      parse_tracks,
      reuse_parse,
      audit_source: selectedAuditSource(),
    };
    if (reuse_parse && parse_source_run_id) {
      body.parse_source_run_id = parse_source_run_id;
    }
    const r = await api("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    await selectRun(r.run_id);
    switchTab("runs");
  } catch (e) { alert(e.message); }
};

/** 创建 Run 页：展示当前生效平台/模型 + 三套可选预设（只读） */
async function refreshModelConfig() {
  const el = $("run-model-config");
  if (!el) return;
  try {
    const data = await api("/api/model/config");
    const eff = data.effective || {};
    const llm = eff.llm || {};
    const vlm = eff.vlm || {};
    const pid = eff.provider_id || llm.provider || vlm.provider || "";
    const providers = data.providers || [];
    const curLabel = (providers.find((p) => p.id === pid) || {}).label || pid || "未知";
    const presetBits = providers.map((p) => {
      const mark = p.id === pid ? "✓ " : "";
      const vm = (p.vlm && p.vlm.model_name) || (p.llm && p.llm.model_name) || "";
      return `${mark}${p.label || p.id}${vm ? `（${vm}）` : ""}`;
    }).join(" · ");
    el.classList.remove("muted");
    el.innerHTML = `
      <div class="model-cfg-head">当前平台 / 模型 <button type="button" class="ghost sm" id="btn-model-refresh">刷新</button></div>
      <div class="model-cfg-row"><span class="k">平台</span><span class="v"><strong>${esc(curLabel)}</strong> <code>${esc(pid || "—")}</code></span></div>
      <div class="model-cfg-row"><span class="k">LLM（文本审核）</span><span class="v"><code>${esc(llm.model_name || "—")}</code> · ${esc(llm.api_base_url || "—")}</span></div>
      <div class="model-cfg-row"><span class="k">VLM（解析/打标）</span><span class="v"><code>${esc(vlm.model_name || "—")}</code> · ${esc(vlm.api_base_url || "—")}</span></div>
      <div class="model-cfg-presets muted">可选预设：${esc(presetBits || "—")}</div>`;
    const btn = $("btn-model-refresh");
    if (btn) btn.onclick = () => refreshModelConfig().catch((e) => alert(e.message));
  } catch (e) {
    el.classList.add("muted");
    el.textContent = `平台/模型加载失败：${e.message || e}`;
  }
}

$("btn-run-refresh").onclick = () => refreshRuns().catch((e) => alert(e.message));
if ($("btn-nc-start")) {
  $("btn-nc-start").onclick = () => startNodeCheck().catch((e) => alert(e.message));
}
if ($("nc-kind")) {
  $("nc-kind").onchange = () => syncNcKindUi();
  syncNcKindUi();
}
if ($("btn-nc-rescore")) {
  $("btn-nc-rescore").onclick = () => rescoreSelectedNodeCheck().catch((e) => alert(e.message || String(e)));
}
if ($("btn-nc-list-refresh")) {
  $("btn-nc-list-refresh").onclick = () => refreshNodeChecks().catch((e) => alert(e.message || String(e)));
}
if ($("btn-nc-snap")) {
  $("btn-nc-snap").onclick = () => createNcSnapshotFromUi().catch((e) => alert(e.message || String(e)));
}
if ($("btn-nc-cmp")) {
  $("btn-nc-cmp").onclick = () => openNcCompareModal().catch((e) => alert(e.message || String(e)));
}
if ($("btn-nc-viz-fit")) {
  $("btn-nc-viz-fit").onclick = () => {
    try {
      const ps = (NcViz.getPageSize && NcViz.getPageSize()) || null;
      if (ps) sizeNcVizWrapToPage(ps);
      NcViz.fit();
    } catch (e) { /* ignore */ }
  };
}
if ($("btn-nc-drawing-prev")) {
  $("btn-nc-drawing-prev").onclick = () => navigateNcDrawing(-1);
}
if ($("btn-nc-drawing-next")) {
  $("btn-nc-drawing-next").onclick = () => navigateNcDrawing(1);
}
if ($("nc-viz-filter") && !$("nc-viz-filter")._ncBound) {
  $("nc-viz-filter").onchange = () => {
    setNcDrawingFilter($("nc-viz-filter").value || "");
  };
  $("nc-viz-filter")._ncBound = true;
}
if ($("nc-viz-area-filter") && !$("nc-viz-area-filter")._ncBound) {
  $("nc-viz-area-filter").onchange = () => {
    setNcAreaFilter($("nc-viz-area-filter").value || "");
  };
  $("nc-viz-area-filter")._ncBound = true;
}
if ($("btn-nc-open-trace")) {
  $("btn-nc-open-trace").onclick = async () => {
    const runId = state.ncDetail && state.ncDetail.source_run_id;
    const did = state.ncSelectedDrawing || ($("nc-viz-drawing") && $("nc-viz-drawing").value);
    if (!runId || !did) return alert("请先选择校验与图纸");
    state.selectedRun = runId;
    const tr = $("trace-run");
    if (tr) tr.value = runId;
    state.traceStageId = "table_tags";
    await switchTab("trace");
    try {
      await ensureTraceRunDrawings();
      const dsel = $("trace-drawing");
      if (dsel) {
        dsel.value = did;
        dsel.dispatchEvent(new Event("change"));
      }
    } catch (e) { alert(e.message); }
  };
}
if ($("run-dataset")) {
  $("run-dataset").onchange = () => {
    const id = $("run-dataset").value;
    state.parseSourceRunId = "";
    refreshParseCache(id).catch((e) => alert(e.message));
    refreshGtCoverage(id).catch((e) => alert(e.message));
  };
}
$("btn-run-delete").onclick = () => {
  if (!state.selectedRun) return alert("先选择 run");
  deleteRun(state.selectedRun);
};
$("btn-open-trace").onclick = async () => {
  if (!state.selectedRun) return alert("先选择 run");
  $("trace-run").value = state.selectedRun;
  switchTab("trace");
  // switchTab 已触发 ensure；此处再 await 一次保证错误能弹窗（seq 去重）
  try {
    await ensureTraceRunDrawings();
    requestAnimationFrame(() => {
      try { if (state.trace) TraceViz.fit(); } catch (_) { /* ignore */ }
    });
  } catch (e) { alert(e.message); }
};

/* Trace workspace */
function assetUrl(runId, drawingId, rel) {
  return `/api/runs/${encodeURIComponent(runId)}/drawings/${encodeURIComponent(drawingId)}/assets/${rel.split("/").map(encodeURIComponent).join("/")}`;
}

function gtKey(view) {
  return view.gt_key || (typeof view.gt === "string" ? view.gt : "");
}

function fmtBbox(bbox) {
  if (!bbox || bbox.length < 4) return "—";
  return bbox.map((n) => Math.round(Number(n))).join(", ");
}

function bindRowSelect(container) {
  container.querySelectorAll("[data-oid]").forEach((node) => {
    node.onclick = () => {
      const oid = node.getAttribute("data-oid");
      TraceViz.focusItem(oid, { notify: false });
      container.querySelectorAll("[data-oid]").forEach((n) => n.classList.toggle("active", n.getAttribute("data-oid") === oid));
    };
  });
}

/** 审核明细「说明」展示上限（字符）；0=不截断 */
function auditReasonMaxChars() {
  const n = Number(state.auditReasonMaxChars);
  return Number.isFinite(n) ? Math.max(0, Math.floor(n)) : 150;
}

/** 审核明细「说明」：超出配置字数则折叠，可展开看全文（旧 Run 无需重跑） */
function formatAuditReasonHtml(text) {
  const raw = String(text == null ? "" : text).trim() || "—";
  const max = auditReasonMaxChars();
  if (raw === "—" || max <= 0 || raw.length <= max) {
    return `<div class="audit-detail-value audit-detail-reason">${esc(raw)}</div>`;
  }
  const short = raw.slice(0, Math.max(1, max - 1)).replace(/\s+$/, "");
  return `<div class="audit-detail-value audit-detail-reason is-collapsed">
    <span class="reason-short">${esc(short)}…</span>
    <span class="reason-full" hidden>${esc(raw)}</span>
    <button type="button" class="reason-toggle" data-reason-toggle>展开</button>
  </div>`;
}

function bindReasonToggles(root) {
  if (!root || root.dataset.reasonToggleBound === "1") return;
  root.dataset.reasonToggleBound = "1";
  root.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-reason-toggle]");
    if (!btn || !root.contains(btn)) return;
    const cell = btn.closest(".audit-detail-reason");
    if (!cell) return;
    const collapsed = cell.classList.toggle("is-collapsed");
    const short = cell.querySelector(".reason-short");
    const full = cell.querySelector(".reason-full");
    if (short) short.hidden = !collapsed;
    if (full) full.hidden = collapsed;
    btn.textContent = collapsed ? "展开" : "收起";
  });
}

function auditStatusBadgeClass(st) {
  const u = String(st || "").toUpperCase();
  if (u === "PASS") return "pass";
  if (u === "FAIL") return "fail";
  if (u === "SKIP") return "skip";
  return "";
}

function normalizeGtExpected(raw, fallback = "PASS") {
  const u = String(raw || fallback || "PASS").toUpperCase();
  return u === "PASS" || u === "FAIL" || u === "SKIP" ? u : "PASS";
}

/** 标注规则：规则级 pred 与条目审核结论对齐（兼容旧 run 仍写 PASS 的情况） */
function deriveRulePredStatus(r) {
  if (r && r.supports_instance_gt && Array.isArray(r.details) && r.details.length) {
    const sts = r.details.map((d) => String(d.item_status || "").toUpperCase());
    if (sts.some((s) => s === "FAIL")) return "FAIL";
    if (sts.some((s) => s === "PASS")) return "PASS";
    if (sts.length && sts.every((s) => s === "SKIP")) return "SKIP";
  }
  const summary = String((r && r.audit_summary) || "");
  const pred = String((r && r.pred) || "").toUpperCase();
  if (pred === "PASS" && (summary.includes("跳过审核") || summary.includes("无该类别标注"))) {
    return "SKIP";
  }
  return pred;
}

/** 兼容旧产物：文案写跳过但仍标 PASS → 按 SKIP 展示 */
function coerceAuditRowLegacySkip(r) {
  if (!r) return r;
  const summary = String(r.audit_summary || "");
  const looksSkip = summary.includes("跳过审核") || summary.includes("无该类别标注")
    || (summary.includes("无数据行") && summary.includes("跳过"));
  let pred = String(r.pred || "").toUpperCase();
  let out = r;
  if (pred === "PASS" && looksSkip) {
    out = { ...r, pred: "SKIP" };
    pred = "SKIP";
  }
  if (Array.isArray(out.details) && out.details.length) {
    const details = out.details.map((d) => {
      const reason = String((d && d.reason) || "");
      const st = String((d && d.item_status) || "").toUpperCase();
      if (st === "PASS" && (reason.includes("跳过审核") || reason.includes("无该类别"))) {
        return { ...d, item_status: "SKIP" };
      }
      return d;
    });
    out = { ...out, details };
  }
  return out;
}

/** 拆成「审核结果」(PASS/FAIL) 与「未送审核」(SKIP) */
function splitAuditRowsBySkip(rows) {
  const audited = [];
  const skipped = [];
  for (const raw of rows || []) {
    const r = coerceAuditRowLegacySkip(raw);
    if (r.supports_instance_gt && Array.isArray(r.details) && r.details.length) {
      const skipDetails = r.details.filter((d) => String(d.item_status || "").toUpperCase() === "SKIP");
      const auditDetails = r.details.filter((d) => String(d.item_status || "").toUpperCase() !== "SKIP");
      if (auditDetails.length) audited.push({ ...r, details: auditDetails });
      if (skipDetails.length) {
        skipped.push({ ...r, details: skipDetails, pred: "SKIP", supports_instance_gt: true });
      }
    } else if (deriveRulePredStatus(r) === "SKIP") {
      skipped.push(r);
    } else {
      audited.push(r);
    }
  }
  return { audited, skipped };
}

function gtExpectedSelectHtml(selected, extraClass = "", dataAttrs = "") {
  const cur = normalizeGtExpected(selected);
  return `<select class="${extraClass}" ${dataAttrs}>
    <option value="PASS" ${cur === "PASS" ? "selected" : ""}>PASS</option>
    <option value="FAIL" ${cur === "FAIL" ? "selected" : ""}>FAIL</option>
    <option value="SKIP" ${cur === "SKIP" ? "selected" : ""}>SKIP</option>
  </select>`;
}

function instanceVerdict(d) {
  const itemSt = String(d.item_status || "").toUpperCase();
  const pending = d.pending_review === true;
  const hasGt = d.has_gt_instance === true;
  const hasFile = d.has_gt_file === true || hasGt || pending;
  const gtExp = String(d.gt_expected || "").toUpperCase();
  if (pending) return { verdict: "pending_review", label: "待定", predSt: itemSt, expSt: gtExp };
  if (!hasGt) return { verdict: "pending", label: "待标真值", predSt: itemSt, expSt: "" };
  const aligned = itemSt === gtExp && (gtExp === "PASS" || gtExp === "FAIL" || gtExp === "SKIP");
  return {
    verdict: aligned ? "match" : "mismatch",
    label: aligned ? "推理正确" : "推理错误",
    predSt: itemSt,
    expSt: gtExp,
    hasFile,
  };
}

/** 一规则一卡片；标注多实例时每行自带真值下拉 + 更新按钮 */
function renderAuditRuleCard(r) {
  const safe = String(r.rule_id).replace(/[^a-zA-Z0-9_-]/g, "_");
  const sev = String(r.severity || "").toUpperCase();
  const predSt = deriveRulePredStatus(r);
  const expSt = String(r.expected || "").toUpperCase();
  const pending = r.pending_review === true;
  const hasGt = r.has_gt === true;
  const hasGtFile = r.has_gt_file === true || hasGt || pending;
  const isAnnInst = !!r.supports_instance_gt;
  let verdict = "pending";
  let verdictLabel = "待标真值";
  // 多实例规则不在卡头汇总「推理对错」（各实例结论可能不同）
  if (!isAnnInst && pending) {
    verdict = "pending_review";
    verdictLabel = "待定";
  } else if (!isAnnInst && hasGt) {
    const aligned = expSt === predSt && (expSt === "PASS" || expSt === "FAIL" || expSt === "SKIP");
    if (r.match === true || aligned) {
      verdict = "match";
      verdictLabel = "推理正确";
    } else {
      verdict = "mismatch";
      verdictLabel = "推理错误";
    }
  }
  const cardCls = isAnnInst
    ? "ann-multi"
    : (verdict === "match" ? "match" : (verdict === "mismatch" ? "mismatch" : (verdict === "pending_review" ? "pending-review" : (predSt === "FAIL" ? "fail" : (predSt === "SKIP" ? "skip" : "pass")))));
  const typeLabel = r.rule_type === "TEXT_AREA" ? "文本" : (String(r.rule_type || "").includes("ANNOTATION") ? "标注" : (r.rule_type || "—"));
  const prompt = (r.audit_prompt || "").trim();
  const sevLabel = ({ ERROR: "错误", WARNING: "警告", INFO: "建议" })[sev] || (sev || "");
  const instAcc = r.instance_accuracy || {};

  const details = (r.details || []).map((d, di) => {
    let areaBtn;
    if (d.id && d.bbox) {
      areaBtn = `<button type="button" class="audit-area-link" data-oid="${esc(d.id)}">${esc(d.area_label || d.annotation_id || "审核区域")}</button>`;
    } else if (d.area_label || d.annotation_id) {
      areaBtn = `<span title="本图无可用定位框">${esc(d.area_label || d.annotation_id)}</span>`;
    } else {
      areaBtn = `<span class="muted">—</span>`;
    }
    const itemSt = String(d.item_status || "").toUpperCase();
    const rowTone = itemSt === "FAIL" ? "fail" : (itemSt === "SKIP" ? "skip" : "");
    const defaultExp = (d.has_gt_instance || d.pending_review || d.has_gt_file)
      ? normalizeGtExpected(d.gt_expected || "PASS")
      : normalizeGtExpected(d.item_status || d.gt_expected || "PASS");
    const iv = instanceVerdict(d);
    if (isAnnInst) {
      const statusBadge = d.pending_review
        ? '<span class="badge pending-review" title="已标待定，待专家核验">待定</span>'
        : (d.has_gt_instance ? '<span class="badge pass" title="已写入业务期望">已保存</span>' : "");
      const verdictHtml = iv.verdict === "pending_review"
        ? `<span class="verdict-badge sm pending_review">${esc(iv.label)}</span>`
        : (iv.verdict !== "pending"
          ? `<span class="verdict-badge sm ${iv.verdict}">${esc(iv.label)}</span>`
          : `<span class="verdict-badge sm pending">待标真值</span>`);
      // 已待定：只保留「更新真值」用于确认，避免徽章+按钮两个「待定」叠在一起
      const pendingBtn = d.pending_review
        ? ""
        : `<button type="button" class="ghost gtc-pending-btn sm" data-gtc-pending-one="${esc(r.rule_id)}" data-idx="${di}" title="歧义待专家核验">待定</button>`;
      const updateLabel = d.pending_review ? "确认真值" : "更新真值";
      return `<div class="audit-detail-row ${rowTone}" data-detail-idx="${di}">
        <div><span class="audit-detail-label">审核实例</span><div class="audit-detail-value">${areaBtn}${d.content ? ` <span class="muted">· ${esc(d.content)}</span>` : ""}</div></div>
        <div><span class="audit-detail-label">审核结论</span><div class="audit-detail-value">
          <span class="badge ${auditStatusBadgeClass(itemSt)}">${esc(itemSt || "—")}</span>
          ${verdictHtml}
        </div></div>
        <div><span class="audit-detail-label">业务期望真值</span><div class="audit-detail-value gtc-inst-actions">
          ${gtExpectedSelectHtml(defaultExp, "gtc-inst-exp", `data-rule="${esc(r.rule_id)}" data-idx="${di}" data-ann-id="${esc(d.annotation_id || "")}"`)}
          ${statusBadge}
          <button type="button" class="warn gtc-update-btn sm" data-gtc-save-one="${esc(r.rule_id)}" data-idx="${di}">${updateLabel}</button>
          ${pendingBtn}
        </div></div>
        <div class="reason-cell"><span class="audit-detail-label">说明</span>${formatAuditReasonHtml(d.reason)}</div>
      </div>`;
    }
    return `<div class="audit-detail-row ${rowTone}" data-detail-idx="${di}">
      <div><span class="audit-detail-label">审核区域</span><div class="audit-detail-value">${areaBtn}${d.content ? ` <span class="muted">· ${esc(d.content)}</span>` : ""}</div></div>
      <div><span class="audit-detail-label">审核结论</span><div class="audit-detail-value"><span class="badge ${auditStatusBadgeClass(itemSt)}">${esc(d.item_status || "—")}</span></div></div>
      <div class="reason-cell"><span class="audit-detail-label">说明</span>${formatAuditReasonHtml(d.reason)}</div>
    </div>`;
  }).join("");

  const lockBtns = isAnnInst
    ? `<div class="gtc-action-bar">
        <span class="gtc-action-label">业务期望真值</span>
        <span class="muted gtc-action-hint">每个实例行可单独更新或标「待定」；未标过时默认跟 pred</span>
      </div>`
    : `<div class="gtc-action-bar">
        <span class="gtc-action-label">业务期望真值</span>
        ${gtExpectedSelectHtml(
          hasGtFile ? normalizeGtExpected(expSt) : normalizeGtExpected(predSt || "PASS"),
          "gtc-rule-exp",
          `id="gtc-${safe}"`
        )}
        <button type="button" class="warn gtc-update-btn" data-gtc-save="${esc(r.rule_id)}" data-safe="${safe}">更新真值 GT-C</button>
        <button type="button" class="ghost gtc-pending-btn" data-gtc-pending="${esc(r.rule_id)}" data-safe="${safe}" title="歧义待专家核验；可用顶部「真值→待定」筛出">待定</button>
        ${pending ? `<span class="badge pending-review" title="已标待定">待定</span>` : ""}
        ${!hasGtFile ? `<span class="muted gtc-action-hint">未标过：下拉已预填为本次 pred（${esc(predSt || "—")}）</span>` : ""}
      </div>`;

  const headExtra = isAnnInst
    ? `${sevLabel ? `<span class="sev-badge ${esc(sev)}" title="规则严重度">严重度：${esc(sevLabel)}</span>` : ""}`
    : `<span class="badge ${auditStatusBadgeClass(predSt)}" title="模型对本图的审核结论">审核结论：${esc(predSt || "—")}</span>
      <span class="verdict-badge ${verdict}" title="模型结论与业务期望是否一致">${esc(verdictLabel)}</span>
      ${sevLabel ? `<span class="sev-badge ${esc(sev)}" title="规则严重度">严重度：${esc(sevLabel)}</span>` : ""}`;

  const metaExtra = isAnnInst
    ? `${r.elapsed_sec != null ? ` · ${esc(Number(r.elapsed_sec).toFixed(2))}s` : ""}`
      + `${instAcc.total ? ` · 实例一致 ${instAcc.match}/${instAcc.total}` : ""}`
    : `${r.elapsed_sec != null ? ` · ${esc(Number(r.elapsed_sec).toFixed(2))}s` : ""}
      · 模型 pred <span class="badge ${auditStatusBadgeClass(predSt)}">${esc(predSt || "—")}</span>
      · 业务期望 <span class="badge ${auditStatusBadgeClass(expSt)}">${esc(expSt || "—")}</span>`;

  const isTextRule = String(r.rule_type || "").toUpperCase().includes("TEXT");
  const traceHtml = isTextRule && r.text_trace
    ? renderTextTraceCard(r.text_trace, {
      force: verdict === "mismatch" || (r.text_trace.applicability && r.text_trace.applicability !== "ok"),
    })
    : "";

  return `<div class="audit-card ${cardCls}" data-rule-id="${esc(r.rule_id)}">
    <div class="audit-card-head">
      <strong>${esc(r.rule_name)}</strong>
      ${headExtra}
    </div>
    <div class="audit-card-meta">${esc(typeLabel)} · <code>${esc(r.target || "—")}</code>${metaExtra}
    </div>
    ${prompt ? `<div class="audit-prompt"><strong>规则要求</strong>\n${esc(prompt)}</div>` : ""}
    <div class="audit-detail-list">${details || '<p class="muted sm">无明细</p>'}</div>
    ${traceHtml}
    ${r.modification_suggestion ? `<p class="hint">修改建议：${esc(r.modification_suggestion)}</p>` : ""}
    ${lockBtns}
  </div>`;
}

function auditUnitMatchesFilter(unit, filt, predStatus) {
  const hasGt = !!(unit && unit.hasGt);
  const pending = !!(unit && unit.pending);
  const hasFile = !!(unit && unit.hasFile) || hasGt || pending;
  const predOk = !!(unit && unit.predOk);
  const predFail = !!(unit && unit.predFail);
  if (filt.gt === "yes" && (!hasGt || pending)) return false;
  if (filt.gt === "no" && hasFile) return false;
  if (filt.gt === "pending" && !pending) return false;
  const pred = String(predStatus || "").toUpperCase();
  if (filt.result === "PASS" || filt.result === "FAIL") {
    if (pred !== filt.result) return false;
  }
  if (filt.verdict === "ok") {
    if (!hasGt || pending || !predOk) return false;
  }
  if (filt.verdict === "fail") {
    if (!hasGt || pending || !predFail) return false;
  }
  return true;
}

function filterAuditRowsForTrace(rows) {
  const filt = traceFilterValues();
  if (!hasActiveTraceFilters(filt)) return rows || [];
  return (rows || []).map((r) => {
    if (r.supports_instance_gt) {
      const details = (r.details || []).filter((d) => {
        const pending = d.pending_review === true;
        const hasGt = d.has_gt_instance === true;
        const hasFile = d.has_gt_file === true || hasGt || pending;
        const itemSt = String(d.item_status || "").toUpperCase();
        const gtExp = String(d.gt_expected || "").toUpperCase();
        const predOk = hasGt && !pending && itemSt === gtExp && (gtExp === "PASS" || gtExp === "FAIL" || gtExp === "SKIP");
        const predFail = hasGt && !pending && !predOk;
        return auditUnitMatchesFilter(
          { hasGt, pending, hasFile, predOk, predFail },
          filt,
          itemSt
        );
      });
      if (!details.length) return null;
      return { ...r, details, pending_review: details.some((d) => d.pending_review === true) };
    }
    const pending = r.pending_review === true;
    const hasGt = r.has_gt === true;
    const hasFile = r.has_gt_file === true || hasGt || pending;
    const predSt = deriveRulePredStatus(r);
    const expSt = String(r.expected || "").toUpperCase();
    const predOk = hasGt && !pending && (r.match === true || (predSt === expSt && (expSt === "PASS" || expSt === "FAIL" || expSt === "SKIP")));
    const predFail = hasGt && !pending && !predOk;
    if (!auditUnitMatchesFilter({ hasGt, pending, hasFile, predOk, predFail }, filt, predSt)) return null;
    return r;
  }).filter(Boolean);
}

$("trace-run").onchange = async () => {
  try {
    scheduleSaveUiState();
    // 换 Run 不立刻 force 全量正确率（会与换图抢 drawing_trace）
    await ensureTraceRunDrawings();
    refreshRunAccuracy({ soft: true }).catch(() => {});
  } catch (e) { alert(e.message); }
};

$("trace-drawing").onchange = () => {
  syncTraceDrawingMarks();
  scheduleSaveUiState();
  if ($("trace-run").value && $("trace-drawing").value) {
    loadTrace().catch((e) => alert(e.message));
  }
};

async function onTraceFilterChange() {
  const prev = $("trace-drawing") && $("trace-drawing").value;
  fillTraceDrawingSelect();
  refreshRunAccuracy().catch(() => {});
  const drawSel = $("trace-drawing");
  if (!drawSel || !drawSel.value) {
    if (state.trace) {
      state.trace = null;
      TraceViz.clear();
      $("trace-data-pred").innerHTML = `<p class="muted">无匹配图纸</p>`;
      if ($("trace-data-skip")) $("trace-data-skip").innerHTML = "";
      $("trace-data-gt").innerHTML = "";
    }
    return;
  }
  if (drawSel.value !== prev) {
    await loadTrace();
  } else if (state.trace) {
    // 同图仅重绘右侧与叠加框，保留相机
    renderTraceWorkspace(state.trace, { preserveCamera: true });
  } else {
    await loadTrace();
  }
}

if ($("trace-filter-result")) {
  $("trace-filter-result").onchange = () => { onTraceFilterChange().catch((e) => alert(e.message)); };
}
if ($("trace-filter-verdict")) {
  $("trace-filter-verdict").onchange = () => { onTraceFilterChange().catch((e) => alert(e.message)); };
}
if ($("trace-filter-gt")) {
  $("trace-filter-gt").onchange = () => { onTraceFilterChange().catch((e) => alert(e.message)); };
}

/** 右侧子页卡：审核阶段四档；解析阶段仅「推理结果 / 真值」 */
const DATA_SUBTABS_AUDIT = [
  { id: "skip", label: "未送审核" },
  { id: "pred", label: "审核结果" },
  { id: "completeness", label: "完整性" },
  { id: "gt", label: "真值 GT" },
];
const DATA_SUBTABS_PARSE = [
  { id: "pred", label: "推理结果" },
  { id: "gt", label: "真值" },
];

function dataSubtabsForView(view) {
  if (view && view.panel === "audit") {
    const oracle = String((state.trace && state.trace.audit_source) || "") === "gt_e";
    return [
      { id: "skip", label: "未送审核" },
      { id: "pred", label: oracle ? "审核结果（真值送审）" : "审核结果" },
      { id: "completeness", label: "完整性" },
      { id: "gt", label: "真值 GT" },
    ];
  }
  const oracle = String((state.trace && state.trace.audit_source) || "") === "gt_e";
  if (oracle && view && (view.gt_key === "E" || view.panel === "fields_table")) {
    return [
      { id: "pred", label: "送审输入（字段真值）" },
      { id: "gt", label: "真值" },
    ];
  }
  return DATA_SUBTABS_PARSE;
}

function syncDataSubtabs(view) {
  const host = $("trace-data-subtabs") || document.querySelector(".data-subtabs");
  if (!host) return;
  const tabs = dataSubtabsForView(view);
  const allowed = new Set(tabs.map((t) => t.id));
  if (!allowed.has(state.traceDataTab)) {
    state.traceDataTab = "pred";
  }
  host.innerHTML = tabs.map((t) =>
    `<button type="button" class="data-subtab${t.id === state.traceDataTab ? " active" : ""}" data-data-tab="${esc(t.id)}">${esc(t.label)}</button>`
  ).join("");
  document.querySelectorAll(".trace-data-body").forEach((p) => {
    const id = (p.id || "").replace(/^trace-data-/, "");
    const on = id === state.traceDataTab;
    p.classList.toggle("active", on);
    // 非当前模式的 pane 隐藏内容占位干扰（skip/completeness 在解析阶段不展示）
    p.hidden = !allowed.has(id);
  });
  scheduleSaveUiState();
}

function activateDataSubtab(tabId) {
  state.traceDataTab = tabId || "pred";
  scheduleSaveUiState();
  document.querySelectorAll(".data-subtab").forEach((b) => {
    b.classList.toggle("active", (b.getAttribute("data-data-tab") || "") === state.traceDataTab);
  });
  document.querySelectorAll(".trace-data-body").forEach((p) => {
    p.classList.toggle("active", p.id === `trace-data-${state.traceDataTab}`);
  });
  if (state.trace) {
    const view = (state.trace.stage_views || []).find((v) => v.id === state.traceStageId);
    if (view) {
      applyOverlayForDataTab(view, { keepSelection: true });
      renderTraceDataPane(state.trace, view);
    }
  }
}

const _dataSubtabsHost = $("trace-data-subtabs") || document.querySelector(".data-subtabs");
if (_dataSubtabsHost) {
  _dataSubtabsHost.addEventListener("click", (ev) => {
    const btn = ev.target && ev.target.closest && ev.target.closest(".data-subtab");
    if (!btn || !_dataSubtabsHost.contains(btn)) return;
    activateDataSubtab(btn.getAttribute("data-data-tab") || "pred");
  });
}

function renderTraceWorkspace(t, opts) {
  const hintEl = $("trace-hint");
  if (hintEl) {
    hintEl.textContent = "";
    hintEl.classList.add("hidden");
  }
  const banner = $("trace-mode-banner");
  if (banner) {
    const src = String(t && t.audit_source || "");
    const isTextOracle = src === "gt_e";
    const isAnnOracle = src === "gt_ann";
    const isOracle = isTextOracle || isAnnOracle;
    banner.hidden = !isOracle;
    banner.classList.toggle("hidden", !isOracle);
    if (isTextOracle) {
      banner.innerHTML = `<strong>本实验为文本真值送审</strong>：审核吃的是字段真值 GT-E，不是推理解析结果。`
        + ` 右侧「审核结果」是本次送审结论；「真值 GT」仍是业务期望，保存才会写回数据集，开跑不会覆盖已有 GT-C。`;
    } else if (isAnnOracle) {
      banner.innerHTML = `<strong>本实验为标注真值送审</strong>：审核吃的是标注解析全量包（检测框+OCR+recognition），不是推理解析结果。`
        + ` 自然语言规则按框裁切图给 VLM；结构化规则消费 recognition。开跑不会覆盖已有 GT-C。`;
    } else {
      banner.innerHTML = "";
    }
  }

  const tabs = $("trace-stage-tabs");
  if (!t.stage_views || !t.stage_views.length) {
    tabs.innerHTML = "";
    $("trace-stage-title").textContent = "—";
    $("trace-overlay-count").textContent = "";
    $("trace-data-pred").innerHTML = `<p class="hint">无法加载溯源视图。请<strong>重启 eval-console</strong> 后刷新页面。</p>`;
    if ($("trace-data-skip")) $("trace-data-skip").innerHTML = "";
    $("trace-data-gt").innerHTML = "";
    TraceViz.clear();
    return;
  }

  tabs.innerHTML = (t.stage_views || []).map((v) => {
    const gk = gtKey(v);
    const badge = gk ? ` <span class="badge">GT-${esc(gk)}</span>` : "";
    return `<button type="button" class="stage-tab ${v.id === state.traceStageId ? "active" : ""}" data-stage="${esc(v.id)}">
      ${esc(v.title)}${badge}
    </button>`;
  }).join("");
  tabs.querySelectorAll(".stage-tab").forEach((btn) => {
    btn.onclick = () => {
      state.traceStageId = btn.getAttribute("data-stage");
      state.traceRegionKey = "";
      scheduleSaveUiState();
      syncTraceFilterMode();
      fillTraceDrawingSelect();
      renderTraceStage(t, state.traceStageId);
      tabs.querySelectorAll(".stage-tab").forEach((b) => b.classList.toggle("active", b === btn));
    };
  });
  syncTraceFilterMode();
  renderTraceStage(t, state.traceStageId, opts);
}

function renderTraceStage(t, stageId, opts) {
  const view = (t.stage_views || []).find((v) => v.id === stageId);
  if (!view) return;
  const gk = gtKey(view);
  $("trace-stage-title").textContent = gk ? `${view.title}（GT-${gk}）` : view.title;

  // 按阶段切换右侧子页卡（审核四档 vs 解析「推理/真值」）
  syncDataSubtabs(view);

  const vcopy = { ...view };
  if (view.image_asset) {
    vcopy._image_url = assetUrl(t.run_id, t.drawing_id, view.image_asset);
  }
  // setStage 先用 pred overlay；随后按当前 data tab 切换
  if (state.traceDataTab === "gt" && view.gt_overlay) {
    vcopy.overlay = view.gt_overlay;
  }
  const preserve = !!(opts && opts.preserveCamera);
  TraceViz.setStage(vcopy, { preserveCamera: preserve });
  applyOverlayForDataTab(view, { keepSelection: preserve });
  renderTraceDataPane(t, view);
}

function renderRegionTable(rows, emptyMsg) {
  if (!rows || !rows.length) return `<p class="muted">${emptyMsg || "无数据"}</p>`;
  return `<table class="trace-table"><thead><tr>
    <th>#</th><th>类型</th><th>标识</th><th>坐标 [x1,y1,x2,y2]</th><th>置信度</th>
  </tr></thead><tbody>` + rows.map((r, i) =>
    `<tr class="clickable" data-oid="${esc(r.id)}">
      <td>${i + 1}</td>
      <td>${esc(r.kind === "text_area" ? "文本区" : (r.label_zh || r.region_type || r.class_name || r.kind || "—"))}</td>
      <td>${esc(r.label || r.id || "—")}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
      <td>${r.confidence != null ? esc(Number(r.confidence).toFixed(3)) : "—"}</td>
    </tr>`
  ).join("") + `</tbody></table>`;
}

function _evalVerdictRowClass(verdict) {
  if (verdict === "over" || verdict === "wrong_over") return " eval-row-over";
  if (verdict === "under") return " eval-row-under";
  if (verdict === "wrong") return " eval-row-wrong";
  if (verdict === "tp" || verdict === "exact") return " eval-row-ok";
  return "";
}

function _evalVerdictLegend(kind) {
  if (kind === "T") {
    return `<p class="hint eval-verdict-legend">行色：`
      + `<span class="eval-swatch over">推理错标/多标</span>`
      + `<span class="eval-swatch under">推理漏标</span>`
      + `<span class="eval-swatch wrong">对照差异</span>`
      + `</p>`;
  }
  return `<p class="hint eval-verdict-legend">行色：`
    + `<span class="eval-swatch over">推理多检</span>`
    + `<span class="eval-swatch under">推理漏检</span>`
    + `<span class="eval-swatch wrong">推理错检</span>`
    + `；错检行内 <span class="eval-swatch wrong">红格=错属性</span> / <span style="background:#dcfce7;padding:0 .25rem;border-radius:3px">绿格=该属性仍对</span>`
    + `（漏检行可拼在推理表底部）</p>`;
}

function _tagVerdictById(score) {
  const map = {};
  (score && score.per_instance || []).forEach((p) => {
    if (!p || !p.gt_crop_id) return;
    let v = "tp";
    if (p.exact) v = "tp";
    else if (p.wrong && p.miss) v = "wrong";
    else if (p.wrong) v = "over";
    else if (p.miss) v = "under";
    map[p.gt_crop_id] = v;
  });
  return map;
}

function renderTagTable(rows, emptyMsg, opts) {
  const o = opts || {};
  if (!rows || !rows.length) return `<p class="muted">${emptyMsg || "无分类打标结果"}</p>`;
  const byId = _tagVerdictById(o.score);
  const gtRows = (o.gtRows || []);
  const legend = o.showLegend !== false ? _evalVerdictLegend("T") : "";
  return legend + `<table class="trace-table"><thead><tr>
    <th>#</th><th>区域</th><th>类型</th><th>打标 tags</th><th>OCR</th><th>双面板</th><th>坐标</th><th>置信度</th>
  </tr></thead><tbody>` + rows.map((r, i) => {
    const tags = Array.isArray(r.tags) ? r.tags.join(" + ") : (r.tags_text || "—");
    const ocr = r.ocr_skipped ? "跳过" : "已跑";
    const dual = r.use_dual_panel === true ? "是" : (r.use_dual_panel === false ? "否" : "—");
    const typeLabel = r.fixed_tag ? `${r.region_type || "note"}（固定）` : (r.region_type || r.class_name || "—");
    let verdict = r.eval_verdict || byId[r.id] || byId[r.gt_crop_id] || "";
    // 推理侧：用 bbox 对齐到 GT-A 行，再取该行 verdict
    if (!verdict && o.side === "pred" && gtRows.length && r.bbox) {
      let best = null;
      let bestIou = 0.15;
      gtRows.forEach((g) => {
        const iou = _bboxIou(r.bbox, g.bbox);
        if (iou > bestIou) {
          bestIou = iou;
          best = g;
        }
      });
      if (best) verdict = byId[best.gt_crop_id || best.id] || "";
    }
    const cls = _evalVerdictRowClass(verdict);
    return `<tr class="clickable${cls}" data-oid="${esc(r.id)}" data-verdict="${esc(verdict || "")}">
      <td>${i + 1}</td>
      <td>${esc(r.label || r.id || "—")}</td>
      <td>${esc(typeLabel)}</td>
      <td><strong>${esc(tags)}</strong></td>
      <td>${esc(ocr)}</td>
      <td>${esc(dual)}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
      <td>${r.confidence != null ? esc(Number(r.confidence).toFixed(3)) : "—"}</td>
    </tr>`;
  }).join("") + `</tbody></table>`;
}

function _bboxIou(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length < 4 || b.length < 4) return 0;
  const ax1 = Number(a[0]); const ay1 = Number(a[1]); const ax2 = Number(a[2]); const ay2 = Number(a[3]);
  const bx1 = Number(b[0]); const by1 = Number(b[1]); const bx2 = Number(b[2]); const by2 = Number(b[3]);
  const ix1 = Math.max(ax1, bx1); const iy1 = Math.max(ay1, by1);
  const ix2 = Math.min(ax2, bx2); const iy2 = Math.min(ay2, by2);
  const iw = Math.max(0, ix2 - ix1); const ih = Math.max(0, iy2 - iy1);
  const inter = iw * ih;
  if (!inter) return 0;
  const areaA = Math.max(0, ax2 - ax1) * Math.max(0, ay2 - ay1);
  const areaB = Math.max(0, bx2 - bx1) * Math.max(0, by2 - by1);
  const uni = areaA + areaB - inter;
  return uni > 0 ? inter / uni : 0;
}

/** GT 打标编辑：评估范围=GT-A；细标签多选（组内互斥） */
function tagOptionLabelZh(value, opts) {
  const hit = (opts || []).find((o) => o && o.value === value);
  if (hit && hit.label_zh) return hit.label_zh;
  const fallback = {
    title_block: "标题栏",
    bom: "明细栏",
    bom_body_only: "明细续列",
    revisions: "变更栏",
    additional_block: "附加栏",
    other: "杂质/其它",
    technical_requirements: "技术要求",
  };
  return fallback[value] || value;
}

function renderTagGtEditor(view) {
  const rows = view.gt_rows || [];
  const opts = view.tag_options || [];
  if (!rows.length) {
    return `<p class="muted">尚无 GT-A 的 table/note。请先上传版面检测真值。</p>`;
  }
  const filled = rows.filter((r) => (r.tags || []).length && r.needs_tag !== false).length;
  let html = renderPrfStrip(view.score, {
    id: "gt-t-live-score",
    title: "打标 vs 推理",
    note: (view.score && view.score.note) || "",
    kind: "T",
  });
  html += `<p class="hint">评估范围 ${rows.length} 处（版面真值 GT-A）· 已标 ${filled}`
    + ` · ${esc(view.gt_hint || "多选标签后保存；明细组内互斥；变更一律变更栏")} · <span class="muted" id="gt-autosave-status">每 3 秒自动保存</span></p>`;
  html += _evalVerdictLegend("T");
  html += `<table class="trace-table gt-tag-editor"><thead><tr>
    <th>#</th><th>gt_crop_id</th><th>类型</th><th>预填</th><th>真值 tags</th><th>坐标</th>
  </tr></thead><tbody>`;
  const byId = _tagVerdictById(view.score);
  html += rows.map((r, i) => {
    const gid = r.gt_crop_id || r.id || "";
    const tags = Array.isArray(r.tags) ? r.tags : [];
    const prefill = Array.isArray(r.prefill_tags) ? r.prefill_tags : [];
    let tagCell;
    if (r.fixed_tag || !r.needs_tag) {
      tagCell = `<span class="badge">技术要求（固定）</span>`;
    } else {
      tagCell = `<div class="tag-checkboxes" data-gid="${esc(gid)}">` + opts.map((o) => {
        const v = o.value || "";
        const checked = tags.includes(v) ? " checked" : "";
        return `<label class="tag-check"><input type="checkbox" value="${esc(v)}"${checked}/> ${esc(o.label_zh || v)}</label>`;
      }).join("") + `</div>`;
    }
    const prefillZh = prefill.map((t) => tagOptionLabelZh(t, opts)).join(" + ");
    const prefillCell = prefill.length
      ? `<div class="gt-tag-prefill"><span class="gt-tag-prefill-tags">${esc(prefillZh)}</span>`
        + (r.needs_tag ? `<button type="button" class="ghost xs btn-apply-tag-prefill" data-gid="${esc(gid)}" data-tags="${esc(prefill.join(","))}">采纳</button>` : "")
        + `</div>`
      : "—";
    const verdict = byId[gid] || "";
    const cls = _evalVerdictRowClass(verdict);
    return `<tr class="clickable${cls}" data-oid="${esc(gid)}" data-verdict="${esc(verdict)}">
      <td>${i + 1}</td>
      <td class="mono">${esc(gid)}</td>
      <td>${esc(r.class_zh || r.region_type || "—")}</td>
      <td>${prefillCell}</td>
      <td>${tagCell}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
    </tr>`;
  }).join("");
  html += `</tbody></table>`;
  html += `<div class="gt-g-actions">
    <button type="button" class="primary" id="btn-save-table-tags">保存打标 GT</button>
    <span class="muted gt-autosave-hint">已开启自动保存</span>
    <button type="button" class="ghost" id="btn-apply-all-tag-prefill">全部采纳预填</button>
  </div>`;
  return html;
}

function wireTagCheckboxMutex(root) {
  const groups = [
    ["bom", "bom_body_only"],
  ];
  root.querySelectorAll(".tag-checkboxes").forEach((box) => {
    box.addEventListener("change", (ev) => {
      const input = ev.target;
      if (!input || input.type !== "checkbox" || !input.checked) return;
      const v = input.value;
      if (v === "other") {
        box.querySelectorAll("input[type=checkbox]").forEach((el) => {
          if (el !== input) el.checked = false;
        });
        return;
      }
      const other = box.querySelector('input[type=checkbox][value="other"]');
      if (other) other.checked = false;
      groups.forEach((g) => {
        if (!g.includes(v)) return;
        box.querySelectorAll("input[type=checkbox]").forEach((el) => {
          if (el !== input && g.includes(el.value)) el.checked = false;
        });
      });
    });
  });
}

function collectTableTagItems(root) {
  const items = [];
  root.querySelectorAll(".tag-checkboxes").forEach((box) => {
    const gid = box.getAttribute("data-gid") || "";
    const tags = [...box.querySelectorAll("input[type=checkbox]:checked")].map((el) => el.value);
    items.push({ gt_crop_id: gid, tags });
  });
  return items;
}

function applyTagPrefillToRow(root, gid, tagsCsv) {
  const box = root.querySelector(`.tag-checkboxes[data-gid="${CSS.escape(gid)}"]`);
  if (!box) return;
  const want = new Set(String(tagsCsv || "").split(",").map((s) => s.trim()).filter(Boolean));
  box.querySelectorAll("input[type=checkbox]").forEach((el) => {
    el.checked = want.has(el.value);
  });
}

function renderFieldsGtEditor(view) {
  const areas = normalizeGtEAreasForEditor(view);
  const labels = {
    title_block: "标题栏",
    bom: "明细栏",
    revisions: "变更栏",
    additional_block: "附加栏",
    technical_requirements: "技术要求",
  };
  const pred = _pickAreasObject(view.pred_areas || view.pred_data || {});
  const gt = _pickAreasObject(view.gt_data || {});
  const fromPredAll = !view.gt_present;
  // 有 GT 但某块为空、编辑器已按块回退 pred（如附加栏）
  const fromPredPartial =
    !!view.gt_present &&
    ["title_block", "additional_block", "bom", "revisions", "technical_requirements"].some(
      (k) => _gtBlockNeedsPredFallback(_asAreaList(gt[k]), _asAreaList(pred[k])),
    );
  let html = renderPrfStrip(view.score, {
    id: "gt-e-live-score",
    title: "结构化 vs 推理",
    note: (view.score && view.score.note) || "",
    kind: "E",
  });
  html += `<p class="hint">${esc(view.gt_hint || "表单增删改；无真值时默认带入推理结果；某块为空时也会预填该块推理。")}`
    + (fromPredAll ? ` <span class="badge">已预填推理</span>` : "")
    + (fromPredPartial ? ` <span class="badge">空块已预填推理</span>` : "")
    + ` · <span class="muted" id="gt-autosave-status">每 3 秒自动保存</span></p>`;
  html += `<div class="gt-e-toolbar">
    <button type="button" class="warn sm" id="btn-gte-fill-all-pred">全部用推理覆盖</button>
    <button type="button" class="primary" id="btn-save-gt-e">保存 GT-E</button>
    <span class="muted gt-autosave-hint">已开启自动保存</span>
  </div>`;

  html += renderGtETitleBlock(areas.title_block, labels.title_block, "title_block");
  html += renderGtETitleBlock(areas.additional_block, labels.additional_block, "additional_block");
  html += renderGtETableBlock("bom", areas.bom, labels.bom);
  html += renderGtETableBlock("revisions", areas.revisions, labels.revisions);
  html += renderGtETechBlock(areas.technical_requirements, labels.technical_requirements);
  return html;
}

const GT_E_META_KEYS = new Set([
  "ocr_line_indices", "box_page_norm", "box_page", "box_crop", "box",
  "is_inferred", "_source_crop", "_header_only", "_explicit_empty", "_headers",
]);

function _gtBlockExplicitlyEmpty(list) {
  return Array.isArray(list) && list.some((r) => r && r._explicit_empty);
}

function _gtBlockNeedsPredFallback(gtList, predList) {
  if (_gtBlockExplicitlyEmpty(gtList)) return false;
  return _areaListEmpty(gtList) && !_areaListEmpty(predList);
}

function _cloneJson(v) {
  try { return JSON.parse(JSON.stringify(v)); } catch (_) { return v; }
}

function _asAreaList(v) {
  if (v == null) return [];
  if (Array.isArray(v)) return _cloneJson(v);
  return [];
}

function _pickAreasObject(obj) {
  if (!obj || typeof obj !== "object") return {};
  if (obj.text_areas && typeof obj.text_areas === "object") return obj.text_areas;
  return obj;
}

function _areaListEmpty(list) {
  return !Array.isArray(list) || list.length === 0;
}

/**
 * 编辑器用文本区：
 * - 无 GT / 强制推理：整包用 pred
 * - 有 GT：按块取 GT；某块 GT 为空且 pred 有内容时回退 pred（附加栏等历史缺块可默认预填）
 */
function normalizeGtEAreasForEditor(view, forcePred) {
  const pred = _pickAreasObject(view.pred_areas || view.pred_data || {});
  const gt = _pickAreasObject(view.gt_data || {});
  const usePredAll = forcePred || !view.gt_present;
  const pickBlock = (key) => {
    if (usePredAll) return _asAreaList(pred[key]);
    const g = _asAreaList(gt[key]);
    const p = _asAreaList(pred[key]);
    if (_gtBlockExplicitlyEmpty(g)) return [{ _explicit_empty: true }];
    if (_areaListEmpty(g) && !_areaListEmpty(p)) return p;
    return g;
  };
  const techRaw = pickBlock("technical_requirements");
  const tech = techRaw.map((item) => {
    if (typeof item === "string") return { text: item };
    if (item && typeof item === "object") return _cloneJson(item);
    return { text: "" };
  });
  return {
    title_block: pickBlock("title_block"),
    additional_block: pickBlock("additional_block"),
    bom: pickBlock("bom"),
    revisions: pickBlock("revisions"),
    technical_requirements: tech,
  };
}

function renderGtETitleBlock(rows, title, areaId) {
  const area = areaId || "title_block";
  const body = (rows || []).map((r, i) => {
    const label = r && r.label != null ? String(r.label) : "";
    const value = r && r.value != null ? String(r.value) : "";
    return `<tr data-idx="${i}">
      <td class="gt-e-idx">${i + 1}</td>
      <td><input type="text" class="gt-e-input" data-field="label" value="${esc(label)}" placeholder="字段名（可空）" /></td>
      <td><input type="text" class="gt-e-input" data-field="value" value="${esc(value)}" placeholder="取值（可空）" /></td>
      <td class="gt-e-row-actions">${_gteRowMoveBtns()}</td>
    </tr>`;
  }).join("");
  return `<div class="gt-e-block" data-area="${esc(area)}">
    <div class="gt-e-block-head">
      <h4 class="gt-section-title">${esc(title)}</h4>
      <div class="gt-e-block-actions">
        <button type="button" class="ghost xs btn-gte-fill-pred" data-area="${esc(area)}">用推理覆盖</button>
        <button type="button" class="ghost xs btn-gte-add-row" data-area="${esc(area)}">＋ 行</button>
      </div>
    </div>
    <table class="trace-table gt-e-form-table"><thead><tr>
      <th>#</th><th>字段名 (label，可空)</th><th>取值 (value，可空)</th><th></th>
    </tr></thead><tbody class="gt-e-tbody">${body || ""}</tbody></table>
    ${!(rows || []).length ? `<p class="muted gt-e-empty">暂无条目，可点「＋ 行」或「用推理覆盖」</p>` : ""}
  </div>`;
}

function _gteRowMoveBtns() {
  return `<span class="gt-e-row-drag" draggable="true" title="按住拖拽整行排序">⠿</span>`
    + `<button type="button" class="ghost xs btn-gte-row-up" title="上移一行">↑</button>`
    + `<button type="button" class="ghost xs btn-gte-row-down" title="下移一行">↓</button>`
    + `<button type="button" class="ghost xs btn-gte-del-row" title="删除">删</button>`;
}

/** 窄列默认宽（约为原先一半）；普通列也给明确默认宽，避免被面板拉满 */
function _gteColDefaultWidthPx(colName) {
  const n = String(colName || "").trim();
  if (/^(序号|序|编号|no\.?|num|#|数量|qty|件|页码|页)$/i.test(n)) return 28;
  if (/^(重量|单位|备注)$/i.test(n)) return 40;
  if (/^(材料)$/i.test(n)) return 48;
  if (/^(名称|图号|图号或标准号|代号|标准号)$/i.test(n)) return 88;
  return 72;
}

function _gteColWidthStyle(colName, explicit) {
  if (explicit) return `width:${esc(explicit)};min-width:${esc(explicit)}`;
  const px = _gteColDefaultWidthPx(colName);
  return `width:${px}px;min-width:${px}px`;
}

function _gteNormalizeColName(name) {
  // 只去掉首尾空格/制表符，保留换行。
  // 若用 \s 裁切，回车产生的末尾 \n 会在 live-score / 自动保存里被立刻抹掉。
  return String(name == null ? "" : name).replace(/^[ \t\u00a0]+|[ \t\u00a0]+$/g, "");
}

function _gteColNameIsEmpty(name) {
  return !String(name == null ? "" : name).replace(/\s+/g, "");
}

function _gteColHeadHtml(cols, widths) {
  const wmap = widths || {};
  return cols.map((c) => {
    const st = _gteColWidthStyle(c, wmap[c]);
    const rows = Math.min(8, Math.max(2, String(c || "").split(/\n/).length));
    // 注意：整列 th 不再 draggable，避免拖拽属性吞掉 textarea 的回车换行
    return `<th data-col="${escAttr(c)}" class="gt-e-col-th" title="在下方编辑表头；左侧 ⠿ 拖拽调列序"${st ? ` style="${st}"` : ""}>
      <div class="gt-e-col-head">
        <div class="gt-e-col-head-top">
          <span class="gt-e-col-drag" draggable="true" title="拖拽调整列顺序">⠿</span>
          <button type="button" class="ghost xs danger btn-gte-del-col" data-col="${escAttr(c)}" title="删除本列">删列</button>
        </div>
        <textarea class="gt-e-col-name-input" rows="${rows}" data-col="${escAttr(c)}"
          placeholder="表头名（回车换行）" title="可编辑；回车换行">${esc(c)}</textarea>
      </div>
      <span class="gt-e-col-resizer" title="拖拽竖线调整列宽"></span>
    </th>`;
  }).join("") + `<th class="gt-e-col-actions"></th>`;
}

/** 按 data-col 精确匹配（支持多行表头，避免 CSS.escape 对换行不友好） */
function _gteQueryByCol(root, selector, col) {
  return [...root.querySelectorAll(selector)].filter(
    (el) => (el.getAttribute("data-col") || "") === col
  );
}

/** 从明细/变更块读取当前列名顺序（以可编辑表头为准） */
function _gteReadColNames(block) {
  const fromTa = [...block.querySelectorAll("thead textarea.gt-e-col-name-input")]
    .map((ta) => ta.value);
  if (fromTa.length) return fromTa;
  return (block.getAttribute("data-cols") || "").split("\u0001").filter((c) => c !== "");
}

/** 表头重命名：同步 th/input/删列按钮的 data-col 与 data-cols */
function _gteCommitColRename(ta, opts) {
  const quiet = !!(opts && opts.quiet);
  const block = ta.closest(".gt-e-block");
  const th = ta.closest("th.gt-e-col-th");
  if (!block || !th) return false;
  const oldName = th.getAttribute("data-col") || "";
  const newName = _gteNormalizeColName(ta.value);
  if (_gteColNameIsEmpty(newName)) {
    if (!quiet) {
      ta.value = oldName;
      showToast("表头不能为空", "warn");
    }
    return false;
  }
  if (newName === oldName) {
    // 勿写回 ta.value：否则会把用户刚敲的末尾换行裁掉
    return true;
  }
  const ordered = [...block.querySelectorAll("thead th.gt-e-col-th")].map((node) => {
    if (node === th) return newName;
    const other = node.querySelector("textarea.gt-e-col-name-input");
    return other ? _gteNormalizeColName(other.value) : (node.getAttribute("data-col") || "");
  });
  if (ordered.filter((c) => c === newName).length > 1) {
    if (!quiet) {
      ta.value = oldName;
      showToast("列名已存在", "warn");
    }
    return false;
  }
  // 保持输入框内容与 newName 一致（不去掉用户未失焦前的中间编辑态以外的换行）
  if (ta.value !== newName) ta.value = newName;
  th.setAttribute("data-col", newName);
  ta.setAttribute("data-col", newName);
  const delBtn = th.querySelector(".btn-gte-del-col");
  if (delBtn) delBtn.setAttribute("data-col", newName);
  _gteQueryByCol(block, "td.gt-e-col-td", oldName).forEach((td) => {
    td.setAttribute("data-col", newName);
  });
  _gteQueryByCol(block, "tbody .gt-e-input[data-col]", oldName).forEach((inp) => {
    inp.setAttribute("data-col", newName);
  });
  block.setAttribute("data-cols", ordered.join("\u0001"));
  _gteAutosizeMultiline(ta);
  return true;
}

/** 按内容行数撑开多行编辑框 */
function _gteAutosizeMultiline(el) {
  if (!el) return;
  const n = String(el.value || "").split(/\n/).length;
  const minR = el.classList.contains("gt-e-col-name-input") ? 2 : 1;
  el.rows = Math.min(10, Math.max(minR, n));
}

/**
 * 在 textarea 光标处插入换行（绕过父级 draggable 等导致原生 Enter 失效的问题）。
 * @returns {boolean} 是否已处理
 */
function _gteInsertNewlineAtCaret(ta) {
  if (!ta || ta.tagName !== "TEXTAREA") return false;
  const start = typeof ta.selectionStart === "number" ? ta.selectionStart : ta.value.length;
  const end = typeof ta.selectionEnd === "number" ? ta.selectionEnd : start;
  const v = ta.value || "";
  ta.value = `${v.slice(0, start)}\n${v.slice(end)}`;
  const pos = start + 1;
  try {
    ta.setSelectionRange(pos, pos);
  } catch (_) { /* ignore */ }
  _gteAutosizeMultiline(ta);
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  return true;
}

function _gteDataCellHtml(col, value, widths) {
  const v = value != null ? String(value) : "";
  const wmap = widths || {};
  const st = _gteColWidthStyle(col, wmap[col]);
  const inpMin = _gteColDefaultWidthPx(col);
  const rows = Math.min(6, Math.max(1, v.split(/\n/).length));
  const inpSt = inpMin > 0 ? ` style="min-width:${inpMin}px"` : "";
  return `<td class="gt-e-col-td" data-col="${escAttr(col)}"${st ? ` style="${st}"` : ""}>
    <textarea class="gt-e-input gt-e-cell-input" rows="${rows}" data-col="${escAttr(col)}"
      title="${esc(v)}" placeholder=""${inpSt}>${esc(v)}</textarea>
    <span class="gt-e-col-resizer" title="拖拽竖线调整列宽"></span>
  </td>`;
}

/** 居中输入弹窗（替代浏览器 prompt，避免贴顶） */
function showCenteredPrompt(opts) {
  const title = (opts && opts.title) || "请输入";
  const message = (opts && opts.message) || "";
  const def = (opts && opts.defaultValue) != null ? String(opts.defaultValue) : "";
  const placeholder = (opts && opts.placeholder) || "";
  const multiline = !!(opts && opts.multiline);
  return new Promise((resolve) => {
    const old = document.getElementById("gte-modal-root");
    if (old) old.remove();
    const root = document.createElement("div");
    root.id = "gte-modal-root";
    root.className = "gte-modal-root";
    const fieldHtml = multiline
      ? `<textarea class="gte-modal-input gte-modal-textarea" rows="4" placeholder="${esc(placeholder)}">${esc(def)}</textarea>`
      : `<input type="text" class="gte-modal-input" value="${esc(def)}" placeholder="${esc(placeholder)}" />`;
    root.innerHTML = `<div class="gte-modal-backdrop"></div>
      <div class="gte-modal-card" role="dialog" aria-modal="true">
        <h3 class="gte-modal-title">${esc(title)}</h3>
        ${message ? `<p class="gte-modal-msg">${esc(message)}</p>` : ""}
        ${fieldHtml}
        <div class="gte-modal-actions">
          <button type="button" class="ghost" data-act="cancel">取消</button>
          <button type="button" class="primary" data-act="ok">确定</button>
        </div>
      </div>`;
    document.body.appendChild(root);
    const input = root.querySelector(".gte-modal-input");
    const close = (val) => {
      root.remove();
      resolve(val);
    };
    root.querySelector('[data-act="cancel"]').onclick = () => close(null);
    root.querySelector(".gte-modal-backdrop").onclick = () => close(null);
    root.querySelector('[data-act="ok"]').onclick = () => {
      const raw = input.value || "";
      close(multiline ? _gteNormalizeColName(raw) || null : raw.trim() || null);
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !multiline) {
        e.preventDefault();
        close((input.value || "").trim() || null);
      }
      // 多行：Enter 换行，Ctrl/Cmd+Enter 确认
      if (e.key === "Enter" && multiline && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        close(_gteNormalizeColName(input.value || "") || null);
      }
      if (e.key === "Escape") {
        e.preventDefault();
        close(null);
      }
    });
    setTimeout(() => {
      input.focus();
      if (typeof input.select === "function") input.select();
    }, 0);
  });
}

/** 居中确认弹窗 */
function showCenteredConfirm(opts) {
  const title = (opts && opts.title) || "确认";
  const message = (opts && opts.message) || "";
  return new Promise((resolve) => {
    const old = document.getElementById("gte-modal-root");
    if (old) old.remove();
    const root = document.createElement("div");
    root.id = "gte-modal-root";
    root.className = "gte-modal-root";
    root.innerHTML = `<div class="gte-modal-backdrop"></div>
      <div class="gte-modal-card" role="dialog" aria-modal="true">
        <h3 class="gte-modal-title">${esc(title)}</h3>
        ${message ? `<p class="gte-modal-msg">${esc(message)}</p>` : ""}
        <div class="gte-modal-actions">
          <button type="button" class="ghost" data-act="cancel">取消</button>
          <button type="button" class="warn" data-act="ok">确定</button>
        </div>
      </div>`;
    document.body.appendChild(root);
    const close = (val) => {
      root.remove();
      resolve(val);
    };
    root.querySelector('[data-act="cancel"]').onclick = () => close(false);
    root.querySelector(".gte-modal-backdrop").onclick = () => close(false);
    root.querySelector('[data-act="ok"]').onclick = () => close(true);
    root.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        close(false);
      }
    });
  });
}

function _gteApplyColOrder(block, cols, widths) {
  const rowData = [];
  block.querySelectorAll("tbody.gt-e-tbody tr").forEach((tr) => {
    const row = {};
    tr.querySelectorAll(".gt-e-input[data-col]").forEach((inp) => {
      row[inp.getAttribute("data-col") || ""] = inp.value;
    });
    rowData.push(row);
  });
  const wmap = widths || {};
  if (!Object.keys(wmap).length) {
    block.querySelectorAll("thead th[data-col]").forEach((th) => {
      const c = th.getAttribute("data-col") || "";
      if (c && th.style.width) wmap[c] = th.style.width;
    });
  }
  const normalized = cols.map(_gteNormalizeColName).filter(Boolean);
  block.setAttribute("data-cols", normalized.join("\u0001"));
  const theadRow = block.querySelector("thead tr");
  if (theadRow) theadRow.innerHTML = _gteColHeadHtml(normalized, wmap);
  const tbody = block.querySelector("tbody.gt-e-tbody");
  if (!tbody) return;
  tbody.innerHTML = rowData.map((r, i) => {
    const cells = normalized.map((c) => _gteDataCellHtml(c, r[c], wmap)).join("");
    return `<tr data-idx="${i}" class="gt-e-data-row">${cells}<td class="gt-e-row-actions">${_gteRowMoveBtns()}</td></tr>`;
  }).join("");
}

function _gteSetColWidth(block, col, widthPx) {
  const w = Math.max(24, Math.round(widthPx));
  const css = `${w}px`;
  _gteQueryByCol(block, "thead th[data-col]", col).forEach((th) => {
    th.style.width = css;
    th.style.minWidth = css;
  });
  _gteQueryByCol(block, "td.gt-e-col-td", col).forEach((td) => {
    td.style.width = css;
    td.style.minWidth = css;
  });
  _gteQueryByCol(block, "tbody .gt-e-input[data-col]", col).forEach((inp) => {
    inp.style.minWidth = `${Math.max(20, w - 10)}px`;
  });
}

function _tableBusinessKeys(rows) {
  const keys = [];
  const seen = new Set();
  (rows || []).forEach((r) => {
    if (!r || typeof r !== "object") return;
    if (Array.isArray(r._headers)) {
      r._headers.forEach((h) => {
        const k = _gteNormalizeColName(h);
        if (_gteColNameIsEmpty(k) || seen.has(k)) return;
        seen.add(k);
        keys.push(k);
      });
    }
    Object.keys(r).forEach((k) => {
      if (GT_E_META_KEYS.has(k) || String(k).startsWith("_")) return;
      if (!seen.has(k)) {
        seen.add(k);
        keys.push(k);
      }
    });
  });
  return keys;
}

function renderGtETableBlock(area, rows, title) {
  const rawRows = (rows || []).filter((r) => !(r && r._explicit_empty));
  const contentRows = rawRows.filter((r) => !(r && r._header_only));
  const cols = _tableBusinessKeys(rawRows);
  const hasCols = cols.length > 0;
  const head = hasCols
    ? _gteColHeadHtml(cols)
    : `<th class="gt-e-col-placeholder muted">（尚无列：请「用推理覆盖」或「＋ 列」填写图上表头名）</th>`;
  const body = hasCols
    ? contentRows.map((r, i) => {
      const cells = cols.map((c) => _gteDataCellHtml(c, r && r[c])).join("");
      return `<tr data-idx="${i}" class="gt-e-data-row">${cells}
      <td class="gt-e-row-actions">${_gteRowMoveBtns()}</td>
    </tr>`;
    }).join("")
    : "";
  const headerOnly = rawRows.length > 0 && contentRows.length === 0;
  let emptyHint = "";
  if (!hasCols) {
    emptyHint = `<p class="muted gt-e-empty">暂无列/行。列名应与图上表头一致（如「序号」「名称」），不要用占位名。</p>`;
  } else if (headerOnly) {
    emptyHint = `<p class="muted gt-e-empty">仅表头、无记录内容（不算内容行；item 规则不会审空值）。可「＋ 行」补真值或保持为空。</p>`;
  } else if (!contentRows.length) {
    emptyHint = `<p class="muted gt-e-empty">暂无行，可点「＋ 行」或「用推理覆盖」</p>`;
  }
  return `<div class="gt-e-block" data-area="${esc(area)}" data-cols="${esc(cols.join("\u0001"))}">
    <div class="gt-e-block-head">
      <h4 class="gt-section-title">${esc(title)}</h4>
      <div class="gt-e-block-actions">
        <button type="button" class="ghost xs btn-gte-fill-pred" data-area="${esc(area)}">用推理覆盖</button>
        <button type="button" class="ghost xs btn-gte-add-col" data-area="${esc(area)}">＋ 列</button>
        <button type="button" class="ghost xs btn-gte-add-row" data-area="${esc(area)}">＋ 行</button>
      </div>
    </div>
    ${hasCols ? `<p class="gt-e-hint-scroll">表头/单元格可回车换行；左侧 ⠿ 拖列序；「删列」删整列；拖右侧竖线调列宽；行首 ⠿ 拖行</p>` : ""}
    <div class="gt-e-table-scroll">
      <table class="trace-table gt-e-form-table"><thead><tr>${head}</tr></thead>
      <tbody class="gt-e-tbody">${body}</tbody></table>
    </div>
    ${emptyHint}
  </div>`;
}

function renderGtETechBlock(rows, title) {
  const body = (rows || []).map((r, i) => {
    const text = r && r.text != null ? String(r.text) : (typeof r === "string" ? r : "");
    return `<tr data-idx="${i}">
      <td class="gt-e-idx">${i + 1}</td>
      <td><textarea class="gt-e-textarea" data-field="text" rows="3" placeholder="条文内容">${esc(text)}</textarea></td>
      <td class="gt-e-row-actions">${_gteRowMoveBtns()}</td>
    </tr>`;
  }).join("");
  return `<div class="gt-e-block" data-area="technical_requirements">
    <div class="gt-e-block-head">
      <h4 class="gt-section-title">${esc(title)}</h4>
      <div class="gt-e-block-actions">
        <button type="button" class="ghost xs btn-gte-fill-pred" data-area="technical_requirements">用推理覆盖</button>
        <button type="button" class="ghost xs btn-gte-add-row" data-area="technical_requirements">＋ 条</button>
      </div>
    </div>
    <p class="gt-e-hint-scroll">长条文可纵向拖拽右下角拉高编辑框</p>
    <table class="trace-table gt-e-form-table"><thead><tr>
      <th>#</th><th>条文</th><th></th>
    </tr></thead><tbody class="gt-e-tbody">${body || ""}</tbody></table>
    ${!(rows || []).length ? `<p class="muted gt-e-empty">暂无条文，可点「＋ 条」或「用推理覆盖」</p>` : ""}
  </div>`;
}

function collectGtEPayload(root) {
  const payload = {
    title_block: [],
    additional_block: [],
    bom: [],
    revisions: [],
    technical_requirements: [],
  };
  ["title_block", "additional_block"].forEach((kvArea) => {
    const titleBlock = root.querySelector(`.gt-e-block[data-area="${kvArea}"]`);
    if (!titleBlock) return;
    titleBlock.querySelectorAll("tbody.gt-e-tbody tr").forEach((tr) => {
      const labelEl = tr.querySelector('[data-field="label"]');
      const valueEl = tr.querySelector('[data-field="value"]');
      const label = labelEl ? labelEl.value.trim() : "";
      const valueRaw = valueEl ? valueEl.value : "";
      const value = valueRaw.trim() === "" ? null : valueRaw;
      if (!label && (value == null || value === "")) return;
      payload[kvArea].push({ label: label || null, value });
    });
  });
  ["bom", "revisions"].forEach((area) => {
    const block = root.querySelector(`.gt-e-block[data-area="${area}"]`);
    if (!block) return;
    // 只读表头当前值，勿在 input/live-score 路径里 commit（会把末尾换行抹掉）
    const cols = _gteReadColNames(block).map(_gteNormalizeColName).filter((c) => !_gteColNameIsEmpty(c));
    block.querySelectorAll("tbody.gt-e-tbody tr").forEach((tr) => {
      const row = {};
      let any = false;
      const inputs = [...tr.querySelectorAll(".gt-e-input[data-col]")];
      cols.forEach((col, colIdx) => {
        // 编辑中 data-col 可能尚未与表头换行同步：按列序兜底
        const cell = _gteQueryByCol(tr, ".gt-e-input[data-col]", col)[0] || inputs[colIdx];
        const v = cell ? cell.value : "";
        row[col] = v.trim() === "" ? null : v;
        if (v.trim() !== "") any = true;
      });
      if (any || Object.keys(row).length) payload[area].push(row);
    });
    // 仅有表头、无内容行：落盘 _header_only+_headers，否则保存后回读会丢列名
    if (!payload[area].length && cols.length) {
      payload[area].push({
        _header_only: true,
        _headers: cols.slice(),
      });
    } else if (!payload[area].length && !cols.length) {
      // 用户删光所有列：显式标记「本块不存在」，避免回读时被推理预填
      payload[area].push({ _explicit_empty: true });
    }
  });
  const tech = root.querySelector('.gt-e-block[data-area="technical_requirements"]');
  if (tech) {
    tech.querySelectorAll("tbody.gt-e-tbody tr").forEach((tr) => {
      const ta = tr.querySelector('[data-field="text"]');
      const text = ta ? ta.value.trim() : "";
      if (!text) return;
      payload.technical_requirements.push({ text });
    });
  }
  return payload;
}

function _gteRenumber(block) {
  block.querySelectorAll("tbody.gt-e-tbody tr").forEach((tr, i) => {
    tr.setAttribute("data-idx", String(i));
    const idx = tr.querySelector(".gt-e-idx");
    if (idx) idx.textContent = String(i + 1);
  });
  const empty = block.querySelector(".gt-e-empty");
  const n = block.querySelectorAll("tbody.gt-e-tbody tr").length;
  if (empty) empty.style.display = n ? "none" : "";
}

function wireGtEEditor(root, view) {
  if (root._gteWired) {
    root._gteView = view;
    return;
  }
  root._gteWired = true;
  root._gteView = view;

  const refillBlock = (area) => {
    const v = root._gteView || view;
    const areas = normalizeGtEAreasForEditor(v, true);
    const labels = {
      title_block: "标题栏",
      bom: "明细栏",
      revisions: "变更栏",
      additional_block: "附加栏",
      technical_requirements: "技术要求",
    };
    const block = root.querySelector(`.gt-e-block[data-area="${CSS.escape(area)}"]`);
    if (!block) return;
    let html = "";
    if (area === "title_block" || area === "additional_block") {
      html = renderGtETitleBlock(areas[area], labels[area], area);
    } else if (area === "technical_requirements") {
      html = renderGtETechBlock(areas.technical_requirements, labels.technical_requirements);
    } else html = renderGtETableBlock(area, areas[area], labels[area]);
    const tmp = document.createElement("div");
    tmp.innerHTML = html;
    const neu = tmp.firstElementChild;
    if (neu) block.replaceWith(neu);
  };

  root.addEventListener("click", (ev) => {
    const t = ev.target;
    if (!(t instanceof Element)) return;

    const fillAll = t.closest("#btn-gte-fill-all-pred");
    if (fillAll && root.contains(fillAll)) {
      ev.preventDefault();
      ev.stopPropagation();
      if (!confirm("用推理结果覆盖全部文本区的当前编辑内容？未保存的修改将丢失。")) return;
      ["title_block", "additional_block", "bom", "revisions", "technical_requirements"].forEach(refillBlock);
      return;
    }

    const fillOne = t.closest(".btn-gte-fill-pred");
    if (fillOne && root.contains(fillOne)) {
      ev.preventDefault();
      ev.stopPropagation();
      const area = fillOne.getAttribute("data-area") || "";
      if (!area) return;
      if (!confirm(`用推理结果覆盖「${area}」当前编辑内容？`)) return;
      refillBlock(area);
      return;
    }

    const addRow = t.closest(".btn-gte-add-row");
    if (addRow && root.contains(addRow)) {
      ev.preventDefault();
      ev.stopPropagation();
      const area = addRow.getAttribute("data-area") || "";
      const block = root.querySelector(`.gt-e-block[data-area="${CSS.escape(area)}"]`);
      if (!block) return;
      const tbody = block.querySelector("tbody.gt-e-tbody");
      if (!tbody) return;
      (async () => {
        const tr = document.createElement("tr");
        if (area === "title_block" || area === "additional_block") {
          tr.innerHTML = `<td class="gt-e-idx"></td>
            <td><input type="text" class="gt-e-input" data-field="label" value="" placeholder="字段名（可空）" /></td>
            <td><input type="text" class="gt-e-input" data-field="value" value="" placeholder="取值（可空）" /></td>
            <td class="gt-e-row-actions">${_gteRowMoveBtns()}</td>`;
        } else if (area === "technical_requirements") {
          tr.innerHTML = `<td class="gt-e-idx"></td>
            <td><textarea class="gt-e-textarea" data-field="text" rows="3" placeholder="条文内容"></textarea></td>
            <td class="gt-e-row-actions">${_gteRowMoveBtns()}</td>`;
        } else {
          block.querySelectorAll("thead textarea.gt-e-col-name-input").forEach((ta) => {
            _gteCommitColRename(ta);
          });
          let cols = _gteReadColNames(block).map(_gteNormalizeColName).filter(Boolean);
          if (!cols.length) {
            const name = await showCenteredPrompt({
              title: "添加第一列",
              message: "尚无列。请输入第一列表头名（与图上一致；可多行，Ctrl+Enter 确定）",
              placeholder: "如：序号",
              multiline: true,
            });
            if (!name) return;
            cols = [name];
            block.setAttribute("data-cols", cols.join("\u0001"));
            const theadRow = block.querySelector("thead tr");
            if (theadRow) theadRow.innerHTML = _gteColHeadHtml(cols);
          }
          tr.className = "gt-e-data-row";
          tr.innerHTML = cols.map((c) => _gteDataCellHtml(c, "")).join("")
            + `<td class="gt-e-row-actions">${_gteRowMoveBtns()}</td>`;
        }
        tbody.appendChild(tr);
        _gteRenumber(block);
      })();
      return;
    }

    const addCol = t.closest(".btn-gte-add-col");
    if (addCol && root.contains(addCol)) {
      ev.preventDefault();
      ev.stopPropagation();
      const area = addCol.getAttribute("data-area") || "";
      const block = root.querySelector(`.gt-e-block[data-area="${CSS.escape(area)}"]`);
      if (!block) return;
      (async () => {
        const name = await showCenteredPrompt({
          title: "添加列",
          message: "新列名须与图上表头一致（可多行；Ctrl+Enter 确定）",
          placeholder: "如：序号、名称、材料",
          multiline: true,
        });
        if (!name) return;
        block.querySelectorAll("thead textarea.gt-e-col-name-input").forEach((ta) => {
          _gteCommitColRename(ta);
        });
        const colsAttr = block.getAttribute("data-cols") || "";
        const cols = colsAttr.split("\u0001").filter(Boolean);
        if (cols.includes(name)) {
          alert("列已存在");
          return;
        }
        cols.push(name);
        _gteApplyColOrder(block, cols);
        const empty = block.querySelector(".gt-e-empty");
        if (empty && cols.length) {
          empty.textContent = block.querySelectorAll("tbody.gt-e-tbody tr").length
            ? ""
            : "暂无行，可点「＋ 行」或「用推理覆盖」";
          if (!empty.textContent) empty.style.display = "none";
          else empty.style.display = "";
        }
      })();
      return;
    }

    const delCol = t.closest(".btn-gte-del-col");
    if (delCol && root.contains(delCol)) {
      ev.preventDefault();
      ev.stopPropagation();
      const th = delCol.closest("th.gt-e-col-th");
      const block = delCol.closest(".gt-e-block");
      const ta = th && th.querySelector("textarea.gt-e-col-name-input");
      if (ta) _gteCommitColRename(ta);
      const col = (th && th.getAttribute("data-col")) || delCol.getAttribute("data-col") || "";
      if (!col || !block) return;
      (async () => {
        const ok = await showCenteredConfirm({
          title: "删除列",
          message: `确认删除列「${col}」？各行该列内容将一并去掉。`,
        });
        if (!ok) return;
        const cols = _gteReadColNames(block)
          .map(_gteNormalizeColName)
          .filter((c) => c && c !== col);
        if (!cols.length) {
          block.setAttribute("data-cols", "");
          const theadRow = block.querySelector("thead tr");
          if (theadRow) {
            theadRow.innerHTML = `<th class="gt-e-col-placeholder muted">（尚无列：请「用推理覆盖」或「＋ 列」填写图上表头名）</th>`;
          }
          const tbody = block.querySelector("tbody.gt-e-tbody");
          if (tbody) tbody.innerHTML = "";
          let empty = block.querySelector(".gt-e-empty");
          if (!empty) {
            empty = document.createElement("p");
            empty.className = "muted gt-e-empty";
            block.appendChild(empty);
          }
          empty.textContent = "暂无列/行。列名应与图上表头一致（如「序号」「名称」），不要用占位名。";
          empty.style.display = "";
          return;
        }
        _gteApplyColOrder(block, cols);
      })();
      return;
    }

    const delRow = t.closest(".btn-gte-del-row");
    if (delRow && root.contains(delRow)) {
      ev.preventDefault();
      ev.stopPropagation();
      const tr = delRow.closest("tr");
      const block = delRow.closest(".gt-e-block");
      if (tr) tr.remove();
      if (block) _gteRenumber(block);
      return;
    }

    const rowUp = t.closest(".btn-gte-row-up");
    if (rowUp && root.contains(rowUp)) {
      ev.preventDefault();
      ev.stopPropagation();
      const tr = rowUp.closest("tr");
      const block = rowUp.closest(".gt-e-block");
      if (tr && tr.previousElementSibling) {
        tr.parentNode.insertBefore(tr, tr.previousElementSibling);
        if (block) _gteRenumber(block);
      }
      return;
    }

    const rowDown = t.closest(".btn-gte-row-down");
    if (rowDown && root.contains(rowDown)) {
      ev.preventDefault();
      ev.stopPropagation();
      const tr = rowDown.closest("tr");
      const block = rowDown.closest(".gt-e-block");
      if (tr && tr.nextElementSibling) {
        tr.parentNode.insertBefore(tr.nextElementSibling, tr);
        if (block) _gteRenumber(block);
      }
    }
  });

  // 表头失焦提交重命名；回车换行（显式插入，避免被其它快捷键/拖拽逻辑干扰）
  root.addEventListener("focusout", (ev) => {
    const ta = ev.target instanceof Element ? ev.target.closest("textarea.gt-e-col-name-input") : null;
    if (!ta || !root.contains(ta)) return;
    _gteCommitColRename(ta);
  });
  root.addEventListener("keydown", (ev) => {
    const t = ev.target;
    if (!(t instanceof HTMLTextAreaElement) || !root.contains(t)) return;
    const isHeader = t.classList.contains("gt-e-col-name-input");
    const isCell = t.classList.contains("gt-e-cell-input");
    if (!isHeader && !isCell) return;
    if (ev.key !== "Enter") return;
    // 中文输入法组词确认：交给浏览器
    if (ev.isComposing || ev.keyCode === 229) return;
    // Ctrl/Cmd+Enter 不拦截（留给其它快捷键）；裸 Enter / Shift+Enter 一律换行
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    ev.preventDefault();
    ev.stopPropagation();
    _gteInsertNewlineAtCaret(t);
  }, true);
  root.addEventListener("input", (ev) => {
    const t = ev.target;
    if (!(t instanceof HTMLTextAreaElement) || !root.contains(t)) return;
    if (t.classList.contains("gt-e-col-name-input") || t.classList.contains("gt-e-cell-input")) {
      _gteAutosizeMultiline(t);
    }
  });

  // 表头列拖：仅从 ⠿ 手柄开始
  root.addEventListener("dragstart", (ev) => {
    const el = ev.target instanceof Element ? ev.target : (ev.target && ev.target.parentElement);
    if (!el) return;
    const handle = el.closest(".gt-e-col-drag");
    if (!handle || !root.contains(handle)) return;
    const th = handle.closest("th.gt-e-col-th");
    if (!th) return;
    th.querySelectorAll("textarea.gt-e-col-name-input").forEach((ta) => _gteCommitColRename(ta));
    const col = th.getAttribute("data-col") || "";
    try {
      ev.dataTransfer.setData("text/gte-col", col);
      ev.dataTransfer.setData("text/plain", col);
    } catch (_) { /* IE / 部分环境 */ }
    ev.dataTransfer.effectAllowed = "move";
    th.classList.add("gt-e-col-dragging");
  });
  root.addEventListener("dragend", (ev) => {
    const el = ev.target instanceof Element ? ev.target : (ev.target && ev.target.parentElement);
    const th = el && el.closest && el.closest("th.gt-e-col-th");
    if (th) th.classList.remove("gt-e-col-dragging");
    root.querySelectorAll("th.gt-e-col-drop").forEach((node) => node.classList.remove("gt-e-col-drop"));
  });
  root.addEventListener("dragover", (ev) => {
    const el = ev.target instanceof Element ? ev.target : (ev.target && ev.target.parentElement);
    if (!el) return;
    const th = el.closest("th.gt-e-col-th");
    if (!th || !root.contains(th)) return;
    // 仅列拖进行中时高亮（有 dragging 标记）
    if (!root.querySelector("th.gt-e-col-dragging")) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = "move";
    root.querySelectorAll("th.gt-e-col-drop").forEach((node) => node.classList.remove("gt-e-col-drop"));
    th.classList.add("gt-e-col-drop");
  });
  root.addEventListener("drop", (ev) => {
    const el = ev.target instanceof Element ? ev.target : (ev.target && ev.target.parentElement);
    if (!el) return;
    const th = el.closest("th.gt-e-col-th");
    if (!th || !root.contains(th)) return;
    const from = ev.dataTransfer.getData("text/gte-col");
    if (!from) return;
    ev.preventDefault();
    const block = th.closest(".gt-e-block");
    if (!block) return;
    block.querySelectorAll("thead textarea.gt-e-col-name-input").forEach((ta) => {
      _gteCommitColRename(ta);
    });
    const to = th.getAttribute("data-col") || "";
    if (!to || from === to) return;
    let cols = _gteReadColNames(block).map(_gteNormalizeColName).filter(Boolean);
    const fi = cols.indexOf(from);
    const ti = cols.indexOf(to);
    if (fi < 0 || ti < 0) return;
    cols.splice(fi, 1);
    cols.splice(ti, 0, from);
    _gteApplyColOrder(block, cols);
  });

  // 列宽拖拽（表头或任意单元格右侧竖线）
  root.addEventListener("mousedown", (ev) => {
    const handle = ev.target && ev.target.closest && ev.target.closest(".gt-e-col-resizer");
    if (!handle || !root.contains(handle)) return;
    ev.preventDefault();
    ev.stopPropagation();
    const cell = handle.closest("th.gt-e-col-th, td.gt-e-col-td");
    const block = handle.closest(".gt-e-block");
    if (!cell || !block) return;
    const col = cell.getAttribute("data-col") || "";
    if (!col) return;
    const startX = ev.clientX;
    const startW = cell.getBoundingClientRect().width;
    const onMove = (e) => {
      _gteSetColWidth(block, col, startW + (e.clientX - startX));
    };
    const onUp = () => {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      document.body.classList.remove("gt-e-resizing");
    };
    document.body.classList.add("gt-e-resizing");
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });

  // 行拖拽排序（按住 ⠿）
  root.addEventListener("dragstart", (ev) => {
    const el = ev.target instanceof Element ? ev.target : (ev.target && ev.target.parentElement);
    if (!el) return;
    const handle = el.closest(".gt-e-row-drag");
    if (!handle || !root.contains(handle)) return;
    const tr = handle.closest("tr");
    const tbody = tr && tr.parentElement;
    if (!tr || !tbody || !tbody.classList.contains("gt-e-tbody")) return;
    const idx = [...tbody.querySelectorAll("tr")].indexOf(tr);
    try {
      ev.dataTransfer.setData("text/gte-row", String(idx));
      ev.dataTransfer.setData("text/plain", String(idx));
    } catch (_) { /* ignore */ }
    ev.dataTransfer.effectAllowed = "move";
    tr.classList.add("gt-e-row-dragging");
  }, true);
  root.addEventListener("dragend", (ev) => {
    root.querySelectorAll("tr.gt-e-row-dragging, tr.gt-e-row-drop").forEach((n) => {
      n.classList.remove("gt-e-row-dragging", "gt-e-row-drop");
    });
  }, true);
  root.addEventListener("dragover", (ev) => {
    const el = ev.target instanceof Element ? ev.target : (ev.target && ev.target.parentElement);
    if (!el) return;
    const tr = el.closest("tbody.gt-e-tbody tr");
    if (!tr || !root.contains(tr)) return;
    // 仅当正在拖行时响应（避免与列拖冲突）
    if (!root.querySelector("tr.gt-e-row-dragging")) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = "move";
    root.querySelectorAll("tr.gt-e-row-drop").forEach((n) => n.classList.remove("gt-e-row-drop"));
    tr.classList.add("gt-e-row-drop");
  }, true);
  root.addEventListener("drop", (ev) => {
    const el = ev.target instanceof Element ? ev.target : (ev.target && ev.target.parentElement);
    if (!el) return;
    const tr = el.closest("tbody.gt-e-tbody tr");
    if (!tr || !root.contains(tr)) return;
    const raw = ev.dataTransfer.getData("text/gte-row") || "";
    if (raw === "") return;
    ev.preventDefault();
    const tbody = tr.parentElement;
    const block = tr.closest(".gt-e-block");
    if (!tbody) return;
    const rows = [...tbody.querySelectorAll("tr")];
    const from = parseInt(raw, 10);
    const to = rows.indexOf(tr);
    if (Number.isNaN(from) || from < 0 || to < 0 || from === to) return;
    const moving = rows[from];
    if (!moving) return;
    if (from < to) tbody.insertBefore(moving, tr.nextSibling);
    else tbody.insertBefore(moving, tr);
    if (block) _gteRenumber(block);
    root.querySelectorAll("tr.gt-e-row-drop").forEach((n) => n.classList.remove("gt-e-row-drop"));
  }, true);
}

function collectGtEPayloadLegacy(root) {
  // 兼容旧 textarea（若仍存在）
  const payload = {};
  const tas = root.querySelectorAll("textarea.gt-e-json");
  if (!tas.length) return null;
  tas.forEach((ta) => {
    const area = ta.getAttribute("data-area") || "";
    const raw = (ta.value || "").trim();
    if (!raw) {
      payload[area] = [];
      return;
    }
    try {
      payload[area] = JSON.parse(raw);
    } catch (e) {
      if (area === "technical_requirements") {
        payload[area] = raw.split(/\n+/).map((s) => s.trim()).filter(Boolean).map((t) => ({ text: t }));
      } else {
        throw new Error(`${area} JSON 无法解析：${e.message}`);
      }
    }
  });
  return payload;
}

function renderAnnOcrTable(rows, emptyMsg) {
  if (!rows || !rows.length) return `<p class="muted">${emptyMsg || "无 OCR 标注"}</p>`;
  return `<table class="trace-table"><thead><tr>
    <th>#</th><th>类型</th><th>文本</th><th>坐标</th><th>置信度</th>
  </tr></thead><tbody>` + rows.map((r, i) =>
    `<tr class="clickable" data-oid="${esc(r.id)}">
      <td>${i + 1}</td>
      <td>${esc(r.label_zh || r.label || "—")}</td>
      <td>${esc(r.text || r.content || "—")}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
      <td>${r.score != null ? esc(Number(r.score).toFixed(3)) : (r.confidence != null ? esc(Number(r.confidence).toFixed(3)) : "—")}</td>
    </tr>`
  ).join("") + `</tbody></table>`;
}

function renderAnnDetectTable(rows, emptyMsg) {
  if (!rows || !rows.length) return `<p class="muted">${emptyMsg || "无检测目标"}</p>`;
  return `<table class="trace-table"><thead><tr>
    <th>#</th><th>类型</th><th>内容</th><th>坐标</th><th>置信度</th>
  </tr></thead><tbody>` + rows.map((r, i) =>
    `<tr class="clickable" data-oid="${esc(r.id)}">
      <td>${i + 1}</td>
      <td>${esc(r.label_zh || r.label || "—")}</td>
      <td>${esc(r.content || r.text || "—")}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
      <td>${r.confidence != null ? esc(Number(r.confidence).toFixed(3)) : "—"}</td>
    </tr>`
  ).join("") + `</tbody></table>`;
}

function renderOcrTable(rows, emptyMsg) {
  if (!rows || !rows.length) return `<p class="muted">${emptyMsg || "无 OCR 行"}</p>`;
  const hasTags = rows.some((r) => Array.isArray(r.tags) && r.tags.length);
  return `<table class="trace-table"><thead><tr>
    <th>#</th><th>文本</th><th>坐标</th><th>区域</th>${hasTags ? "<th>打标</th>" : ""}<th>分数</th>
  </tr></thead><tbody>` + rows.map((r, i) =>
    `<tr class="clickable" data-oid="${esc(r.id)}">
      <td>${i + 1}</td>
      <td>${esc(r.text || r.content || r.label || "—")}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
      <td>${esc(r.crop_id || r.class_name || "—")}</td>
      ${hasTags ? `<td>${esc((r.tags || []).join(", ") || "—")}</td>` : ""}
      <td>${r.score != null ? esc(Number(r.score).toFixed(3)) : (r.confidence != null ? esc(Number(r.confidence).toFixed(3)) : "—")}</td>
    </tr>`
  ).join("") + `</tbody></table>`;
}

function ocrRegionKey(row) {
  // 按区域实例分开：note_00 / table_01，不再合并同类
  const cid = String(row.crop_id || "").trim();
  if (cid) return cid;
  return String(row.class_name || row.region_type || "其它");
}

function ocrRegionLabel(key, rows) {
  const k = String(key || "");
  const m = k.match(/^(note|table|title|drawing|bom)_?(\d+)?$/i);
  let base = k;
  if (m) {
    const kind = m[1].toLowerCase();
    const idx = m[2] != null ? String(Number(m[2])) : "";
    const names = { note: "注记", table: "表格", title: "标题", drawing: "绘图区", bom: "明细表" };
    const name = names[kind] || kind;
    base = idx !== "" ? `${name} ${kind}_${m[2]}` : `${name} ${kind}`;
  }
  const sample = (rows && rows[0]) || {};
  const tags = Array.isArray(sample.tags) ? sample.tags : [];
  const tagPart = tags.length ? ` · ${tags.join("+")}` : "";
  const skipPart = (sample.ocr_skipped || rows?.some?.((r) => r.kind === "crop_tag" && r.ocr_skipped))
    ? " · 跳过OCR" : "";
  return `${base}${tagPart}${skipPart}`;
}

function ocrRegionOrder(keys) {
  const rank = { note: 0, table: 1, title: 2, drawing: 3, bom: 4 };
  return [...keys].sort((a, b) => {
    const ma = String(a).match(/^([a-zA-Z_]+?)_?(\d+)?$/);
    const mb = String(b).match(/^([a-zA-Z_]+?)_?(\d+)?$/);
    const ka = (ma ? ma[1] : a).toLowerCase().replace(/_+$/, "");
    const kb = (mb ? mb[1] : b).toLowerCase().replace(/_+$/, "");
    const ra = rank[ka] != null ? rank[ka] : 50;
    const rb = rank[kb] != null ? rank[kb] : 50;
    if (ra !== rb) return ra - rb;
    const ia = ma && ma[2] != null ? Number(ma[2]) : -1;
    const ib = mb && mb[2] != null ? Number(mb[2]) : -1;
    if (ia !== ib) return ia - ib;
    return String(a).localeCompare(String(b));
  });
}

function fieldAreaOrder() {
  return ["title_block", "additional_block", "bom", "revisions", "technical_requirements"];
}

function fieldAreaLabel(key) {
  const m = {
    title_block: "标题栏",
    additional_block: "附加栏",
    bom: "明细栏",
    revisions: "变更栏",
    technical_requirements: "技术要求",
  };
  return m[key] || key;
}

function groupRowsBy(rows, keyFn) {
  const groups = {};
  (rows || []).forEach((r) => {
    const k = keyFn(r) || "其它";
    if (!groups[k]) groups[k] = [];
    groups[k].push(r);
  });
  return groups;
}

function regionTabBadgeCount(rows) {
  const list = rows || [];
  if (
    list.length
    && list.every((r) => r && (r.header_only || r.display === "table_header_cell" || r.kind === "table_header_cell"))
  ) {
    const bases = new Set(list.map((r) => String(r.id || "").replace(/_hdr_\d+$/, "") || "h"));
    return Math.max(1, bases.size);
  }
  return list.length;
}

function renderRegionSubtabs(groups, order, labelFn, activeKey) {
  const keys = [];
  // 有数据或显式占位（空数组）的区块都出 tab，便于翻页保持「技术要求」等选中态
  (order || []).forEach((k) => { if (Object.prototype.hasOwnProperty.call(groups, k)) keys.push(k); });
  Object.keys(groups).forEach((k) => { if (!keys.includes(k)) keys.push(k); });
  if (!keys.length) return { tabsHtml: "", active: "", keys: [] };
  const active = keys.includes(activeKey) ? activeKey : keys[0];
  const tabsHtml = `<div class="region-subtabs">` + keys.map((k) =>
    `<button type="button" class="region-subtab ${k === active ? "active" : ""}" data-region="${esc(k)}">
      ${esc(labelFn(k, groups[k]))} <span class="badge">${regionTabBadgeCount(groups[k])}</span>
    </button>`
  ).join("") + `</div>`;
  return { tabsHtml, active, keys };
}

function renderFieldsTable(rows, emptyMsg, opts) {
  const o = opts || {};
  const area = o.area || (rows && rows[0] && rows[0].area) || "";
  const side = o.side || "pred";
  const runId = o.runId || "";
  const drawingId = o.drawingId || "";
  const scoreBlock = (o.score && o.score.by_area && area) ? o.score.by_area[area] : null;
  let displayRows = (rows || []).slice();
  const cleanGt = side === "gt" || o.showVerdict === false;
  const verdictMeta = cleanGt
    ? displayRows.map(() => ({ verdict: "", cell_diffs: [] }))
    : _fieldVerdictMetaForRows(displayRows, scoreBlock, side);
  const verdicts = verdictMeta.map((x) => x.verdict || "");
  if (!cleanGt && side === "pred" && scoreBlock && Array.isArray(scoreBlock.gt_tokens) && Array.isArray(scoreBlock.gt_verdicts)) {
    scoreBlock.gt_verdicts.forEach((vv, j) => {
      if (!vv || vv.verdict !== "under") return;
      const tok = scoreBlock.gt_tokens[j];
      displayRows.push(_syntheticUnderRow(area, tok, j));
      verdicts.push("under");
      verdictMeta.push({ verdict: "under", cell_diffs: [] });
    });
  }
  if (!displayRows.length) return `<p class="muted">${emptyMsg || "无字段"}</p>`;
  const legend = (!cleanGt && o.showLegend !== false) ? _evalVerdictLegend("E") : "";
  const applyVerdict = !cleanGt;

  const isCropCard = (r) => r && (r.kind === "other_tech_crop" || r.display === "crop_card");
  const isTechLike = (r) => !!(r && (
    r.display === "string"
    || r.kind === "tech_line"
    || r.area === "technical_requirements"
    || r._synth_under_tech
    || isCropCard(r)
  ));
  const isStringMode = displayRows.every((r) => isTechLike(r));
  if (isStringMode) {
    const lineRows = displayRows.filter((r) => !isCropCard(r));
    const cropRows = displayRows.filter((r) => isCropCard(r));
    let html = legend;
    if (lineRows.length) {
      html += `<div class="tech-string-list">` + lineRows.map((r, i) => {
        const content = r.text || r.field_value || r.field_label || "—";
        const vi = displayRows.indexOf(r);
        const cls = applyVerdict ? _evalVerdictRowClass(verdicts[vi] || r.eval_verdict) : "";
        return `<div class="tech-string-item clickable${cls}" data-oid="${esc(r.id || "")}" data-verdict="${esc(applyVerdict ? (verdicts[vi] || "") : "")}">
          <span class="tech-idx">${i + 1}</span>
          <span class="tech-text">${esc(content)}${r._synth_under ? ' <span class="badge">漏检</span>' : ""}</span>
          <span class="mono tech-bbox">${esc(fmtBbox(r.bbox))}</span>
        </div>`;
      }).join("") + `</div>`;
    } else if (!cropRows.length) {
      html += `<p class="muted">${emptyMsg || "无字段"}</p>`;
    }
    if (cropRows.length) {
      html += `<div class="tech-other-crops">
        <div class="tech-other-crops-head">
          <strong>其它表格切图（other → 技术要求演示）</strong>
          <span class="muted">${cropRows.length} 张 · 仅评测台展示，不改对外 API</span>
        </div>
        <div class="tech-other-crop-grid">` + cropRows.map((r) => {
        const vi = displayRows.indexOf(r);
        const cls = applyVerdict ? _evalVerdictRowClass(verdicts[vi] || r.eval_verdict) : "";
        const img = (r.crop_asset && runId && drawingId)
          ? `<img class="tech-other-crop-img" src="${esc(assetUrl(runId, drawingId, r.crop_asset))}" alt="${esc(r.crop_id || r.id || "crop")}" loading="lazy" />`
          : `<div class="tech-other-crop-missing muted">切图未物化<br/>${esc(r.crop_id || "—")}</div>`;
        const tags = Array.isArray(r.tags) && r.tags.length ? r.tags.join("+") : "other";
        return `<div class="tech-other-crop-card clickable${cls}" data-oid="${esc(r.id || "")}" title="点击高亮左侧框">
          ${img}
          <div class="tech-other-crop-meta">
            <span class="badge">other</span>
            <span class="mono">${esc(r.crop_id || r.source_crop || "—")}</span>
            <span class="muted">${esc(tags)}</span>
          </div>
        </div>`;
      }).join("") + `</div></div>`;
    }
    return html;
  }
  const isTableMode = displayRows.every((r) => r.display === "table_row" || r.kind === "table_row"
    || r.display === "table_header_cell" || r.kind === "table_header_cell"
    || r.display === "table_header_band" || r.kind === "table_header_band"
    || r.area === "bom" || r.area === "revisions" || r._synth_under_table);
  if (isTableMode) {
    const isHeaderBand = (r) => !!(r && (r.display === "table_header_band" || r.kind === "table_header_band"));
    const isHeaderCell = (r) => !!(r && (r.header_only || r.display === "table_header_cell" || r.kind === "table_header_cell")
      && !isHeaderBand(r));
    const headerBands = displayRows.filter((r) => isHeaderBand(r));
    const headerCells = displayRows.filter((r) => isHeaderCell(r));
    const contentRows = displayRows.filter((r) => !isHeaderCell(r) && !isHeaderBand(r) && !r._synth_under);
    const underRows = displayRows.filter((r) => r._synth_under);
    // 变更表头汇总带：右侧仍按表格列展示；各列共用同一 band 坐标（一点即整条表头带）
    if (headerBands.length && !contentRows.length && !headerCells.length) {
      const band = headerBands[0];
      const headers = Array.isArray(band.headers) ? band.headers.slice() : [];
      const areaHint = band.area_label || band.area || "变更栏";
      if (!headers.length) {
        return legend + `<p class="hint">仅表头（无记录内容）· 未解析到列名</p>`;
      }
      const oid = band.id || "";
      const title = band.bbox ? `坐标 ${fmtBbox(band.bbox)}` : "无坐标";
      return legend
        + `<p class="hint muted">仅${esc(String(areaHint))}表头（无记录内容）· 点击表头列定位整条表头带</p>`
        + `<table class="trace-table header-only-table"><thead><tr>`
        + headers.map((h) => `<th class="clickable${oid ? "" : " muted"}" data-oid="${esc(oid)}" title="${esc(title)}">${esc(h)}</th>`).join("")
        + `</tr></thead><tbody><tr class="muted">`
        + headers.map(() => `<td class="clickable mono" data-oid="${esc(oid)}" title="点击定位整条表头带">${esc(fmtBbox(band.bbox))}</td>`).join("")
        + `</tr></tbody></table>`;
    }
    // 仅表头（旧：按列拆）：展示可点表头列 + 空内容行（坐标联动）
    if (headerCells.length && !contentRows.length) {
      const sorted = headerCells.slice().sort((a, b) => (Number(a.header_index) || 0) - (Number(b.header_index) || 0));
      const cols = sorted.length
        ? sorted
        : (() => {
            const headers = [];
            displayRows.forEach((r) => {
              (r.headers || []).forEach((h) => { if (h && !headers.includes(h)) headers.push(h); });
            });
            return headers.map((h, j) => ({ id: "", text: h, field_label: h, header_index: j, bbox: displayRows[0] && displayRows[0].bbox }));
          })();
      if (!cols.length) {
        return legend + `<p class="hint">仅表头（无记录内容）· 未解析到列名</p>`;
      }
      const areaHint = (displayRows[0] && (displayRows[0].area_label || displayRows[0].area)) || "表格";
      return legend
        + `<p class="hint muted">仅${esc(String(areaHint))}表头（无记录内容）· 点击表头列可定位图中坐标</p>`
        + `<table class="trace-table header-only-table"><thead><tr>`
        + cols.map((c) => {
          const label = c.text || c.field_label || "—";
          const oid = c.id || "";
          const title = c.bbox ? `坐标 ${fmtBbox(c.bbox)}` : "无坐标";
          return `<th class="clickable${oid ? "" : " muted"}" data-oid="${esc(oid)}" title="${esc(title)}">${esc(label)}</th>`;
        }).join("")
        + `</tr></thead><tbody><tr class="muted">`
        + cols.map((c) => {
          const oid = c.id || "";
          return `<td class="clickable mono" data-oid="${esc(oid)}" title="点击定位">${esc(fmtBbox(c.bbox))}</td>`;
        }).join("")
        + `</tr></tbody></table>`;
    }
    const tableRows = contentRows.concat(underRows);
    const colSet = [];
    // 若同区夹带表头单元格，用其列名补全表头顺序
    if (headerCells.length) {
      headerCells.slice().sort((a, b) => (Number(a.header_index) || 0) - (Number(b.header_index) || 0))
        .forEach((h) => {
          const name = h.text || h.field_label;
          if (name && !colSet.includes(name)) colSet.push(name);
        });
    }
    tableRows.forEach((r) => {
      const cells = r.cells && typeof r.cells === "object" ? r.cells : {};
      Object.keys(cells).forEach((k) => { if (!colSet.includes(k)) colSet.push(k); });
    });
    if (!colSet.length) {
      return `<p class="muted">表行无列数据</p>`;
    }
    const applyVerdict = side !== "gt" && o.showVerdict !== false;
    return legend + `<table class="trace-table"><thead><tr>
      <th>#</th>${colSet.map((c) => `<th>${esc(c)}</th>`).join("")}<th>坐标</th><th>错格</th>
    </tr></thead><tbody>` + tableRows.map((r, i) => {
      const cells = r.cells && typeof r.cells === "object" ? r.cells : {};
      const di = displayRows.indexOf(r);
      const meta = verdictMeta[di] || {};
      const rawV = meta.verdict || verdicts[di] || r.eval_verdict;
      const cls = applyVerdict ? _evalVerdictRowClass(rawV) : "";
      const diffs = meta.cell_diffs || [];
      const dmap = _cellDiffMap(diffs);
      const hint = (rawV === "wrong") ? _cellDiffHint(diffs) : "";
      return `<tr class="clickable${cls}" data-oid="${esc(r.id || "")}" data-verdict="${esc(applyVerdict ? (rawV || "") : "")}">
        <td>${i + 1}${r._synth_under ? ' <span class="badge">漏检</span>' : ""}</td>
        ${colSet.map((c) => {
          const v = cells[c];
          const diff = dmap[_softHeaderKeyJs(c)] || dmap[c];
          let cellCls = "";
          let title = "";
          if (applyVerdict && rawV === "wrong") {
            if (diff) {
              cellCls = " nc-cell-mismatch";
              title = `错格 ${c}：推理「${diff.pred || "—"}」≠ 真值「${diff.gt || "—"}」`;
            } else if (v != null && v !== "") {
              cellCls = " nc-cell-ok-in-wrong";
              title = "本格与真值一致";
            }
          } else if (applyVerdict && rawV === "under") {
            cellCls = " nc-cell-miss";
          }
          return `<td class="${cellCls.trim()}" title="${esc(title)}">${esc(v != null && v !== "" ? v : "—")}</td>`;
        }).join("")}
        <td class="mono">${esc(fmtBbox(r.bbox))}</td>
        <td class="nc-cell-diff-hint">${hint ? esc(hint) : (rawV === "wrong" ? "—" : "")}</td>
      </tr>`;
    }).join("") + `</tbody></table>`;
  }
  return legend + `<table class="trace-table"><thead><tr>
    <th>#</th><th>区块</th><th>字段</th><th>值</th><th>坐标</th><th>来源 crop</th><th>错格</th>
  </tr></thead><tbody>` + displayRows.map((r, i) => {
    const meta = verdictMeta[i] || {};
    const rawV = meta.verdict || verdicts[i] || r.eval_verdict;
    const cls = applyVerdict ? _evalVerdictRowClass(rawV) : "";
    const diffs = meta.cell_diffs || [];
    const dmap = _cellDiffMap(diffs);
    const hint = (rawV === "wrong") ? _cellDiffHint(diffs) : "";
    const labCls = (applyVerdict && rawV === "wrong" && dmap.label) ? " nc-cell-mismatch" : "";
    const valCls = (applyVerdict && rawV === "wrong" && dmap.value)
      ? " nc-cell-mismatch"
      : (applyVerdict && rawV === "wrong" && !dmap.value ? " nc-cell-ok-in-wrong" : "");
    return `<tr class="clickable${cls}" data-oid="${esc(r.id || "")}" data-verdict="${esc(applyVerdict ? (rawV || "") : "")}">
      <td>${i + 1}${r._synth_under ? ' <span class="badge">漏检</span>' : ""}</td>
      <td>${esc(r.area_label || r.area || "—")}</td>
      <td class="${labCls.trim()}" title="${esc(dmap.label ? `字段名：推理「${dmap.label.pred || "—"}」≠真值「${dmap.label.gt || "—"}」` : "")}">${esc(r.field_label != null && r.field_label !== "" ? r.field_label : "—")}</td>
      <td class="${valCls.trim()}" title="${esc(dmap.value ? `取值：推理「${dmap.value.pred || "—"}」≠真值「${dmap.value.gt || "—"}」` : "")}">${esc(r.field_value != null && r.field_value !== "" ? r.field_value : (r.text || "—"))}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
      <td>${esc(r.source_crop || (r._synth_under ? "真值漏检" : "—"))}</td>
      <td class="nc-cell-diff-hint">${hint ? esc(hint) : ""}</td>
    </tr>`;
  }).join("") + `</tbody></table>`;
}

function _softLabelJs(s) {
  return String(s || "").replace(/[\s\(\)（）\[\]【】<>《》]/g, "");
}

function _syntheticUnderRow(area, tok, j) {
  if (area === "technical_requirements") {
    return {
      id: `under_tech_${j}`,
      area,
      display: "string",
      kind: "tech_line",
      text: Array.isArray(tok) ? String(tok[0] || tok) : String(tok || ""),
      _synth_under: true,
      _synth_under_tech: true,
    };
  }
  if (area === "bom" || area === "revisions") {
    const cells = {};
    if (Array.isArray(tok)) {
      tok.forEach((pair) => {
        if (Array.isArray(pair) && pair.length >= 2) cells[pair[0]] = pair[1];
      });
    }
    return {
      id: `under_row_${j}`,
      area,
      display: "table_row",
      kind: "table_row",
      cells,
      _synth_under: true,
      _synth_under_table: true,
    };
  }
  // title
  const lab = Array.isArray(tok) ? (tok[0] || "") : "";
  const val = Array.isArray(tok) ? (tok[1] || "") : "";
  return {
    id: `under_title_${j}`,
    area,
    area_label: area === "title_block" ? "标题栏" : area,
    field_label: lab,
    field_value: val,
    _synth_under: true,
  };
}

/** 按 score 块的 tokens/verdicts 给当前展示行打 verdict（顺序优先精确匹配） */
function _fieldVerdictMetaForRows(rows, scoreBlock, side) {
  if (!scoreBlock) return (rows || []).map(() => ({ verdict: "", cell_diffs: [] }));
  const tokens = side === "gt" ? (scoreBlock.gt_tokens || []) : (scoreBlock.pred_tokens || []);
  const verdicts = side === "gt" ? (scoreBlock.gt_verdicts || []) : (scoreBlock.pred_verdicts || []);
  const used = new Set();
  return (rows || []).map((r) => {
    if (r && r._synth_under) return { verdict: "under", cell_diffs: [] };
    // 演示用 other 切图不参与 GT-E 字段对齐着色
    if (r && (r.kind === "other_tech_crop" || r.display === "crop_card" || r.demo_only)) {
      return { verdict: "", cell_diffs: [] };
    }
    const key = _rowTokenKey(r, scoreBlock);
    for (let i = 0; i < tokens.length; i += 1) {
      if (used.has(i)) continue;
      if (_tokenMatchesRow(tokens[i], r, key)) {
        used.add(i);
        const vv = verdicts[i] || {};
        return {
          verdict: vv.verdict || "",
          cell_diffs: Array.isArray(vv.cell_diffs) ? vv.cell_diffs : [],
        };
      }
    }
    return { verdict: "", cell_diffs: [] };
  });
}

function _fieldVerdictsForRows(rows, scoreBlock, side) {
  return _fieldVerdictMetaForRows(rows, scoreBlock, side).map((x) => x.verdict || "");
}

function _softHeaderKeyJs(s) {
  return String(s || "").replace(/\s+/g, "");
}

function _cellDiffHint(diffs) {
  if (!Array.isArray(diffs) || !diffs.length) return "";
  const parts = diffs.slice(0, 4).map((d) => {
    const k = d.key || "?";
    return `${k}:「${d.pred || "—"}」≠「${d.gt || "—"}」`;
  });
  const extra = diffs.length > 4 ? ` …+${diffs.length - 4}` : "";
  return parts.join("；") + extra;
}

function _cellDiffMap(diffs) {
  const m = {};
  (diffs || []).forEach((d) => {
    if (!d || d.key == null) return;
    m[_softHeaderKeyJs(d.key)] = d;
    m[String(d.key)] = d;
  });
  return m;
}

function _rowTokenKey(r) {
  if (!r) return "";
  if (r.area === "technical_requirements" || r.display === "string" || r.kind === "tech_line") {
    return `t:${_normFieldText(r.text || r.field_value || "")}`;
  }
  if (r.display === "table_row" || r.kind === "table_row" || r.area === "bom" || r.area === "revisions") {
    const cells = r.cells && typeof r.cells === "object" ? r.cells : {};
    const empty = new Set(["", "-", "—", "－", "/", "无", "n/a", "na", "null", "none"]);
    const parts = Object.keys(cells).sort().map((k) => {
      const v = _normFieldText(cells[k]);
      if (!v || empty.has(String(v).toLowerCase())) return null;
      return `${k}=${v}`;
    }).filter(Boolean);
    return `r:${parts.join("|")}`;
  }
  const lab = _normFieldText(r.field_label != null ? r.field_label : r.label);
  const val = _normFieldText(r.field_value != null ? r.field_value : r.value);
  return `kv:${lab}\u0000${val}`;
}

function _tokenMatchesRow(tok, r, rowKey) {
  if (rowKey.startsWith("t:")) {
    const t = Array.isArray(tok) ? String(tok[0] != null ? tok[0] : tok) : String(tok || "");
    return rowKey === `t:${_normFieldText(t)}`;
  }
  if (rowKey.startsWith("r:")) {
    if (!Array.isArray(tok)) return false;
    const cells = {};
    tok.forEach((pair) => {
      if (Array.isArray(pair) && pair.length >= 2) cells[pair[0]] = pair[1];
    });
    const parts = Object.keys(cells).sort().map((k) => `${k}=${_normFieldText(cells[k])}`);
    return rowKey === `r:${parts.join("|")}`;
  }
  if (!Array.isArray(tok) || tok.length < 2) return false;
  const lab = _normFieldText(tok[0]);
  const val = _normFieldText(tok[1]);
  return rowKey === `kv:${lab}\u0000${val}`;
}

function renderVlmTable(rows, emptyMsg) {
  if (!rows || !rows.length) return `<p class="muted">${emptyMsg || "无 VLM 结果"}</p>`;
  return `<table class="trace-table"><thead><tr>
    <th>#</th><th>标注</th><th>类型</th><th>VLM 摘要</th><th>坐标</th>
  </tr></thead><tbody>` + rows.map((r, i) =>
    `<tr class="clickable" data-oid="${esc(r.id)}">
      <td>${i + 1}</td>
      <td>${esc(r.id || "—")}</td>
      <td>${esc(r.class_name || r.label || "—")}</td>
      <td>${esc(String(r.vlm_summary || (r.vlm_json ? JSON.stringify(r.vlm_json).slice(0, 80) : "—")).slice(0, 120))}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
    </tr>`
  ).join("") + `</tbody></table>`;
}

/** GT-G：评估范围=标注目标检测(GT-B)实例；形位公差细类下拉；可采纳 VLM 预填 */
function renderVlmGtEditor(view) {
  const rows = view.gt_rows || [];
  const opts = view.subtype_options || [];
  if (!rows.length) {
    return `<p class="muted">尚无标注目标检测(GT-B)实例。请先上传目标检测真值并生成 instances。</p>`;
  }
  const optHtml = (selected) => {
    let h = `<option value="">— 未标注 —</option>`;
    opts.forEach((o) => {
      const v = o.value || "";
      const sel = v && v === selected ? " selected" : "";
      h += `<option value="${esc(v)}"${sel}>${esc(o.label_zh || v)}</option>`;
    });
    return h;
  };
  const filled = rows.filter((r) => r.tolerance_feature).length;
  const need = rows.filter((r) => r.needs_subtype).length;
  let html = `<p class="hint">评估范围 ${rows.length} 处（=GT-B 实例，非推理条数）· 已标细类 ${filled}`
    + (need ? ` · 形位公差 ${need}` : "")
    + ` · 下拉确认后点「保存 GT-G」</p>`;
  html += `<table class="trace-table gt-g-editor"><thead><tr>
    <th>#</th><th>gt_ann_id</th><th>粗类</th><th>VLM 预填</th><th>细类（真值）</th><th>坐标</th>
  </tr></thead><tbody>`;
  html += rows.map((r, i) => {
    const gid = r.gt_ann_id || r.id || "";
    const saved = r.tolerance_feature || "";
    const prefill = r.prefill_tolerance_feature || "";
    const current = saved || prefill || "";
    const prefillCell = prefill
      ? `${esc(r.prefill_feature_zh || prefill)}`
        + (prefill && prefill !== saved
          ? ` <button type="button" class="ghost sm btn-apply-prefill" data-gid="${esc(gid)}" data-val="${esc(prefill)}">采纳</button>`
          : "")
      : "—";
    const selectCell = r.needs_subtype
      ? `<select class="gt-g-subtype" data-gid="${esc(gid)}">${optHtml(current)}</select>`
      : `<span class="muted">—</span>`;
    return `<tr class="clickable" data-oid="${esc(gid)}">
      <td>${i + 1}</td>
      <td class="mono">${esc(gid)}</td>
      <td>${esc(r.class_zh || r.class_id || "—")}</td>
      <td>${prefillCell}</td>
      <td>${selectCell}</td>
      <td class="mono">${esc(fmtBbox(r.bbox))}</td>
    </tr>`;
  }).join("");
  html += `</tbody></table>`;
  html += `<div class="gt-g-actions">
    <button type="button" class="primary" id="btn-save-gt-g">保存 GT-G</button>
    <button type="button" class="ghost" id="btn-apply-all-prefill">全部采纳预填</button>
  </div>`;
  return html;
}

function fmtAcc(block) {
  if (!block || block.total == null || !block.total) return "—";
  const pct = block.rate != null ? `${Math.round(block.rate * 100)}%` : "—";
  return `${pct} (${block.match}/${block.total})`;
}

function fmtRate(v) {
  if (v == null || Number.isNaN(v)) return "—";
  return `${Math.round(Number(v) * 1000) / 10}%`;
}

function _scoreDetailList(title, items, cls) {
  const arr = Array.isArray(items) ? items : [];
  if (!arr.length) return "";
  const lis = arr.slice(0, 40).map((x) => `<li>${esc(String(x))}</li>`).join("");
  const more = arr.length > 40 ? `<li class="muted">…另有 ${arr.length - 40} 条</li>` : "";
  return `<div class="gt-score-detail ${cls || ""}">
    <div class="gt-score-detail-title">${esc(title)}（${arr.length}）</div>
    <ul class="gt-score-detail-list">${lis}${more}</ul>
  </div>`;
}

function renderPrfStrip(score, opts) {
  const o = opts || {};
  const kind = o.kind || "E";
  const src = score && score.gt_source === "prefill_pred"
    ? `<span class="badge">临时真值=推理预填</span>`
    : (score && score.gt_source === "saved"
      ? `<span class="badge pass">已存真值</span>`
      : (score && score.gt_source === "editing"
        ? `<span class="badge">编辑中（未存）</span>`
        : ""));
  const title = o.title || "对照推理";
  const note = o.note || (score && score.note) || "";

  // GT-T：实例级（table/note）
  if (kind === "T") {
    const n = score?.scored_crop_n ?? 0;
    const exact = score?.exact_crop_n ?? 0;
    const miss = score?.miss_crop_n ?? 0;
    const wr = score?.wrong_crop_n ?? 0;
    const acc = score ? fmtRate(score.instance_accuracy ?? score.exact_crop_rate) : "—";
    const missR = score ? fmtRate(score.miss_rate) : "—";
    const wrongR = score ? fmtRate(score.wrong_rate) : "—";
    const details = `<div class="gt-score-details">`
      + _scoreDetailList("推理错标（标错/多标）", score?.over_detected, "is-over")
      + _scoreDetailList("推理漏标（粗类未覆盖）", score?.under_detected, "is-under")
      + _scoreDetailList("推理↔真值对照", score?.wrong_detected, "is-wrong")
      + `</div>`;
    return `<div class="gt-live-score" id="${esc(o.id || "gt-live-score")}" title="${esc(note)}">
      <div class="comp-metrics">
        <div class="comp-metric">
          <div class="comp-metric-label">${esc(title)} · 推理正确率</div>
          <div class="comp-metric-value">${esc(acc)}</div>
          <div class="comp-metric-sub">推理正确 ${exact} / 共 ${n} 个 table·note</div>
        </div>
        <div class="comp-metric">
          <div class="comp-metric-label">推理漏标率</div>
          <div class="comp-metric-value">${esc(missR)}</div>
          <div class="comp-metric-sub">粗类未覆盖 ${miss} 个 · ${src}</div>
        </div>
        <div class="comp-metric">
          <div class="comp-metric-label">推理错标率</div>
          <div class="comp-metric-value">${esc(wrongR)}</div>
          <div class="comp-metric-sub">细标错误/多标 ${wr} 个</div>
        </div>
      </div>
      <p class="hint gt-score-hint">以下比率均评价<strong>推理</strong>相对真值：漏标=标题栏/明细/变更等粗类完全没标到；同粗类细标替换（如明细栏↔明细续列）只计错标、不计漏标。</p>
      ${details}
    </div>`;
  }

  const p = score ? fmtRate(score.precision) : "—";
  const r = score ? fmtRate(score.recall) : "—";
  const f1 = score ? fmtRate(score.f1) : "—";
  const sub = score
    ? `TP ${score.tp ?? 0} / FP ${score.fp ?? 0} / FN ${score.fn ?? 0}`
      + (score.gt_n != null ? ` · GT ${score.gt_n}` : "")
      + (score.pred_n != null ? ` · Pred ${score.pred_n}` : "")
    : "暂无可比单元";

  const areaLabels = {
    title_block: "标题栏",
    additional_block: "附加栏",
    bom: "明细栏",
    revisions: "变更栏",
    technical_requirements: "技术要求",
  };
  let areaHtml = "";
  if (score && score.by_area) {
    areaHtml = `<div class="comp-metrics gt-score-by-area">` + Object.keys(areaLabels).map((k) => {
      const b = score.by_area[k] || {};
      const empty = !(b.gt_n || b.pred_n || b.tp);
      return `<div class="comp-metric">
        <div class="comp-metric-label">${esc(areaLabels[k])}</div>
        <div class="comp-metric-value sm">${empty ? "—" : `P ${esc(fmtRate(b.precision))} · R ${esc(fmtRate(b.recall))}`}</div>
        <div class="comp-metric-sub">TP ${b.tp ?? 0} / FP ${b.fp ?? 0} / FN ${b.fn ?? 0}${b.wrong_n ? ` · 错检 ${b.wrong_n}` : ""}</div>
      </div>`;
    }).join("") + `</div>`;
  }

  let details = "";
  if (score && score.by_area) {
    const per = Object.keys(areaLabels).map((k) => {
      const b = score.by_area[k] || {};
      return [
        _scoreDetailList(`${areaLabels[k]} · 推理错检`, b.wrong_detected, "is-wrong"),
        _scoreDetailList(`${areaLabels[k]} · 推理多检`, b.over_detected, "is-over"),
        _scoreDetailList(`${areaLabels[k]} · 推理漏检`, b.under_detected, "is-under"),
      ].filter(Boolean).join("");
    }).filter(Boolean).join("");
    if (per) details = `<div class="gt-score-details">${per}</div>`;
  }

  const wrongHint = (score && score.wrong_n)
    ? ` · 错检 ${score.wrong_n}`
    : "";
  return `<div class="gt-live-score" id="${esc(o.id || "gt-live-score")}" title="${esc(note)}">
    <div class="comp-metrics">
      <div class="comp-metric">
        <div class="comp-metric-label">${esc(title)} · 推理准确率 P</div>
        <div class="comp-metric-value">${esc(p)}</div>
        <div class="comp-metric-sub">${esc(sub)}${wrongHint}</div>
      </div>
      <div class="comp-metric">
        <div class="comp-metric-label">推理查全率 R</div>
        <div class="comp-metric-value">${esc(r)}</div>
        <div class="comp-metric-sub">F1 ${esc(f1)} ${src}</div>
      </div>
    </div>
    <p class="hint gt-score-hint">口径≈目标检测：多检/漏检≈框 FP/FN；错检≈类错（列表单独展示，但每条计入 1 FP + 1 FN，会拉低 P/R）。</p>
    ${areaHtml}
    ${details}
  </div>`;
}

function _prfCounts(tp, fp, fn) {
  const precision = (tp + fp) ? tp / (tp + fp) : null;
  const recall = (tp + fn) ? tp / (tp + fn) : null;
  let f1 = null;
  if (precision != null && recall != null) {
    f1 = (precision + recall) ? (2 * precision * recall) / (precision + recall) : 0;
  }
  return { tp, fp, fn, precision, recall, f1, gt_n: tp + fn, pred_n: tp + fp };
}

function _normFieldText(v) {
  return String(v == null ? "" : v).trim().replace(/\s+/g, " ");
}

function _coarseTags(tags) {
  const out = new Set();
  (tags || []).forEach((t) => {
    if (t === "title_block") out.add("title_block");
    else if (t === "bom" || t === "bom_header_only" || t === "bom_body_only") out.add("bom");
    else if (t === "revisions" || t === "revisions_header_only") out.add("revisions");
    else if (t === "additional_block") out.add("additional_block");
    else if (t === "technical_requirements") out.add("technical_requirements");
  });
  return out;
}

function _tagsZh(tags, opts) {
  const map = {};
  (opts || []).forEach((o) => { if (o.value) map[o.value] = o.label_zh || o.value; });
  map.technical_requirements = map.technical_requirements || "技术要求";
  map.title_block = map.title_block || "标题栏";
  map.additional_block = map.additional_block || "附加栏";
  map.bom = map.bom || "明细栏";
  map.revisions = map.revisions || "变更栏";
  const arr = [...(tags || [])];
  return arr.length ? arr.map((t) => map[t] || t).join(",") : "—";
}

/** 前端即时：GT-T 按 table/note 实例；漏标看粗类，细标替换只计错标 */
function scoreTableTagsLive(root, view) {
  const opts = view.tag_options || [];
  const byPrefill = {};
  const byMeta = {};
  (view.gt_rows || []).forEach((r) => {
    const gid = r.gt_crop_id || r.id || "";
    byPrefill[gid] = Array.isArray(r.prefill_tags) ? r.prefill_tags : [];
    byMeta[gid] = r;
  });
  let exact = 0, miss = 0, wr = 0, scored = 0;
  const over = [];
  const under = [];
  const wrong = [];
  const per_instance = [];

  const scoredIds = new Set();
  root.querySelectorAll(".tag-checkboxes").forEach((box) => {
    const gid = box.getAttribute("data-gid") || "";
    scoredIds.add(gid);
    const gt = new Set([...box.querySelectorAll("input[type=checkbox]:checked")].map((el) => el.value));
    const pred = new Set(byPrefill[gid] || []);
    if (!gt.size && !pred.size) return;
    scored += 1;
    const gtC = _coarseTags(gt);
    const predC = _coarseTags(pred);
    const missedC = [...gtC].filter((t) => !predC.has(t));
    const meta = byMeta[gid] || {};
    const rt = meta.class_zh || meta.region_type || "table";
    const isExact = gt.size === pred.size && [...gt].every((t) => pred.has(t));
    let isMiss = missedC.length > 0;
    let isWrong = !isExact && pred.size > 0 && (
      [...predC].some((t) => !gtC.has(t)) || [...gtC].some((t) => predC.has(t))
    );
    if (!pred.size && gt.size) {
      isMiss = true;
      isWrong = false;
    }
    if (isExact) exact += 1;
    if (isMiss) {
      miss += 1;
      under.push(`${gid}（${rt}）推理漏标粗类: ${_tagsZh(missedC, opts)}`);
    }
    if (isWrong) {
      wr += 1;
      over.push(`${gid}（${rt}）推理错标: ${_tagsZh([...pred], opts)}（真值 ${_tagsZh([...gt], opts)}）`);
    }
    if (isMiss || isWrong) {
      wrong.push(`${gid}: 推理[${_tagsZh([...pred], opts)}] ↔ 真值[${_tagsZh([...gt], opts)}]`);
    }
    per_instance.push({ gt_crop_id: gid, exact: isExact, miss: isMiss, wrong: isWrong });
  });
  (view.gt_rows || []).forEach((r) => {
    const gid = r.gt_crop_id || r.id || "";
    if (scoredIds.has(gid)) return;
    if (!(r.fixed_tag || r.needs_tag === false)) return;
    scored += 1;
    exact += 1;
    per_instance.push({ gt_crop_id: gid, exact: true, miss: false, wrong: false });
  });

  const block = _prfCounts(exact, wr, miss);
  block.unit = "instance";
  block.scored_crop_n = scored;
  block.exact_crop_n = exact;
  block.miss_crop_n = miss;
  block.wrong_crop_n = wr;
  block.instance_accuracy = scored ? exact / scored : null;
  block.exact_crop_rate = block.instance_accuracy;
  block.miss_rate = scored ? miss / scored : null;
  block.wrong_rate = scored ? wr / scored : null;
  if (view.gt_present) block.gt_source = "saved";
  else if (miss === 0 && wr === 0) block.gt_source = "prefill_pred";
  else block.gt_source = "editing";
  block.over_detected = over;
  block.under_detected = under;
  block.wrong_detected = wrong;
  block.per_instance = per_instance;
  block.note = "评价推理：漏标=粗类未覆盖；明细栏↔续列只计错标";
  return block;
}

function _titleTokensPairs(rows) {
  return (rows || []).map((r) => {
    const label = _normFieldText(r && r.label);
    const value = _normFieldText(r && r.value);
    if (!label && !value) return null;
    return [label, value];
  }).filter(Boolean);
}

function _tableRowPairs(row) {
  if (!row || typeof row !== "object") return null;
  const skip = new Set([
    "ocr_line_indices", "box_page_norm", "box_page", "box_crop", "box",
    "is_inferred", "_source_crop", "_header_only", "confidence", "score",
  ]);
  const cells = Object.keys(row)
    .filter((k) => !k.startsWith("_") && !skip.has(k) && !k.endsWith("_box_page_norm") && !k.endsWith("_ocr_line_indices"))
    .sort()
    .map((k) => [k, _normFieldText(row[k])]);
  return cells.length ? cells : null;
}

function _bomTokenPairs(rows) {
  return (rows || []).map(_tableRowPairs).filter(Boolean);
}

const _TABLE_WRONG_AGREE_THRESH = 0.5;

function _tableColumnAgreement(a, b) {
  const pd = {};
  const gd = {};
  (a || []).forEach((p) => { if (p && p.length >= 2) pd[p[0]] = p[1] || ""; });
  (b || []).forEach((p) => { if (p && p.length >= 2) gd[p[0]] = p[1] || ""; });
  const keys = Object.keys(pd).filter((k) => Object.prototype.hasOwnProperty.call(gd, k));
  if (!keys.length) return 0;
  let hit = 0;
  keys.forEach((k) => { if ((pd[k] || "") === (gd[k] || "")) hit += 1; });
  return hit / keys.length;
}

function _titleMatchDetailed(gtPairs, predPairs) {
  const gt = (gtPairs || []).slice();
  const pred = (predPairs || []).slice();
  const usedG = new Set();
  const usedP = new Set();
  let tp = 0;
  const wrong = [];
  const predVerdicts = pred.map(() => ({ verdict: "pending" }));
  const gtVerdicts = gt.map(() => ({ verdict: "pending" }));

  pred.forEach((p, i) => {
    for (let j = 0; j < gt.length; j += 1) {
      if (usedG.has(j)) continue;
      if (p[0] === gt[j][0] && p[1] === gt[j][1]) {
        tp += 1;
        usedG.add(j);
        usedP.add(i);
        predVerdicts[i] = { verdict: "tp", pair_idx: j };
        gtVerdicts[j] = { verdict: "tp", pair_idx: i };
        break;
      }
    }
  });

  pred.forEach((p, i) => {
    if (usedP.has(i)) return;
    const softP = _softLabelJs(p[0]);
    let bestJ = -1;
    if (softP) {
      for (let j = 0; j < gt.length; j += 1) {
        if (usedG.has(j)) continue;
        if (_softLabelJs(gt[j][0]) === softP) { bestJ = j; break; }
      }
    }
    if (bestJ < 0 && p[1]) {
      for (let j = 0; j < gt.length; j += 1) {
        if (usedG.has(j)) continue;
        if (gt[j][1] === p[1]) { bestJ = j; break; }
      }
    }
    if (bestJ < 0) return;
    const g = gt[bestJ];
    if (p[0] === g[0]) wrong.push(`${p[0] || "（空label）"}: 推理「${p[1] || "—"}」≠ 真值「${g[1] || "—"}」`);
    else if (p[1] === g[1]) wrong.push(`值「${p[1] || "—"}」: 推理键「${p[0] || "—"}」≠ 真值键「${g[0] || "—"}」`);
    else wrong.push(`推理「${_fmtTitlePair(p)}」↔ 真值「${_fmtTitlePair(g)}」`);
    usedP.add(i);
    usedG.add(bestJ);
    predVerdicts[i] = { verdict: "wrong", pair_idx: bestJ };
    gtVerdicts[bestJ] = { verdict: "wrong", pair_idx: i };
  });

  const over = [];
  const under = [];
  pred.forEach((p, i) => {
    if (!usedP.has(i)) {
      over.push(_fmtTitlePair(p));
      predVerdicts[i] = { verdict: "over" };
    }
  });
  gt.forEach((g, j) => {
    if (!usedG.has(j)) {
      under.push(_fmtTitlePair(g));
      gtVerdicts[j] = { verdict: "under" };
    }
  });
  const block = _prfCounts(tp, over.length + wrong.length, under.length + wrong.length);
  block.wrong_n = wrong.length;
  block.fp_over = over.length;
  block.fn_under = under.length;
  block.over_detected = over;
  block.under_detected = under;
  block.wrong_detected = wrong;
  block.pred_verdicts = predVerdicts;
  block.gt_verdicts = gtVerdicts;
  block.pred_tokens = pred;
  block.gt_tokens = gt;
  return block;
}

function _tableMatchDetailed(gtRows, predRows) {
  const gt = (gtRows || []).slice();
  const pred = (predRows || []).slice();
  const usedG = new Set();
  const usedP = new Set();
  let tp = 0;
  const wrong = [];
  const predVerdicts = pred.map(() => ({ verdict: "pending" }));
  const gtVerdicts = gt.map(() => ({ verdict: "pending" }));
  const sameCells = (a, b) => {
    if (!a || !b || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
      if (a[i][0] !== b[i][0] || a[i][1] !== b[i][1]) return false;
    }
    return true;
  };

  pred.forEach((p, i) => {
    for (let j = 0; j < gt.length; j += 1) {
      if (usedG.has(j)) continue;
      if (sameCells(p, gt[j])) {
        tp += 1;
        usedG.add(j);
        usedP.add(i);
        predVerdicts[i] = { verdict: "tp", pair_idx: j };
        gtVerdicts[j] = { verdict: "tp", pair_idx: i };
        break;
      }
    }
  });

  const candidates = [];
  pred.forEach((p, i) => {
    if (usedP.has(i)) return;
    gt.forEach((g, j) => {
      if (usedG.has(j)) return;
      const agree = _tableColumnAgreement(p, g);
      if (agree > _TABLE_WRONG_AGREE_THRESH) candidates.push([agree, i, j]);
    });
  });
  candidates.sort((a, b) => (b[0] - a[0]) || (a[1] - b[1]) || (a[2] - b[2]));
  candidates.forEach(([agree, i, j]) => {
    if (usedP.has(i) || usedG.has(j)) return;
    wrong.push(`列一致 ${Math.round(agree * 100)}%: 推理${_fmtTablePairs(pred[i])} ↔ 真值${_fmtTablePairs(gt[j])}`);
    usedP.add(i);
    usedG.add(j);
    predVerdicts[i] = { verdict: "wrong", pair_idx: j, agree };
    gtVerdicts[j] = { verdict: "wrong", pair_idx: i, agree };
  });

  const over = [];
  const under = [];
  pred.forEach((p, i) => {
    if (!usedP.has(i)) {
      over.push(_fmtTablePairs(p));
      predVerdicts[i] = { verdict: "over" };
    }
  });
  gt.forEach((g, j) => {
    if (!usedG.has(j)) {
      under.push(_fmtTablePairs(g));
      gtVerdicts[j] = { verdict: "under" };
    }
  });
  const block = _prfCounts(tp, over.length + wrong.length, under.length + wrong.length);
  block.wrong_n = wrong.length;
  block.fp_over = over.length;
  block.fn_under = under.length;
  block.over_detected = over;
  block.under_detected = under;
  block.wrong_detected = wrong;
  block.pred_verdicts = predVerdicts;
  block.gt_verdicts = gtVerdicts;
  block.pred_tokens = pred;
  block.gt_tokens = gt;
  return block;
}

function _techMatchDetailed(gtItems, predItems) {
  const gt = (gtItems || []).slice();
  const pred = (predItems || []).slice();
  const usedG = new Set();
  let tp = 0;
  const predVerdicts = [];
  pred.forEach((p) => {
    let matched = false;
    for (let j = 0; j < gt.length; j += 1) {
      if (usedG.has(j)) continue;
      if (gt[j] === p) {
        usedG.add(j);
        tp += 1;
        predVerdicts.push({ verdict: "tp", pair_idx: j });
        matched = true;
        break;
      }
    }
    if (!matched) predVerdicts.push({ verdict: "over" });
  });
  const gtVerdicts = gt.map((_, j) => ({ verdict: usedG.has(j) ? "tp" : "under" }));
  const over = pred.filter((_, i) => predVerdicts[i].verdict === "over");
  const under = gt.filter((_, j) => !usedG.has(j));
  const block = _prfCounts(tp, over.length, under.length);
  block.wrong_n = 0;
  block.over_detected = over.map((x) => String(x));
  block.under_detected = under.map((x) => String(x));
  block.wrong_detected = [];
  block.pred_verdicts = predVerdicts;
  block.gt_verdicts = gtVerdicts;
  block.pred_tokens = pred;
  block.gt_tokens = gt;
  return block;
}

function _fmtTitlePair(p) {
  return `${(p && p[0]) || "（空label）"} = ${(p && p[1]) || "—"}`;
}

function _fmtTablePairs(cells) {
  const parts = (cells || []).slice(0, 8).map((c) => `${c[0]}:${c[1] || "—"}`);
  const extra = (cells || []).length > 8 ? ` …+${cells.length - 8}` : "";
  return `{ ${parts.join(" | ")}${extra} }`;
}

function _titleTokens(rows) {
  return _titleTokensPairs(rows).map((p) => `${p[0]}\u0000${p[1]}`);
}

/** 用可打印分隔符，避免 \\u0001 在页面显示成 ☒ */
function _tableRowToken(row) {
  const cells = _tableRowPairs(row);
  if (!cells) return null;
  return cells.map((c) => `${c[0]}=${c[1]}`).join(" | ");
}

function _bomTokens(rows) {
  return (rows || []).map(_tableRowToken).filter(Boolean);
}

function _techTokens(rows) {
  return (rows || []).map((r) => {
    if (typeof r === "string") return _normFieldText(r);
    return _normFieldText(r && r.text);
  }).filter(Boolean);
}

function _multisetPrfDetailed(gtItems, predItems, opts) {
  // 兼容旧调用：字符串 token 列表；新逻辑走 *_MatchDetailed
  const o = opts || {};
  if (o.kind === "title_pairs") return _titleMatchDetailed(gtItems, predItems);
  if (o.kind === "table_pairs") return _tableMatchDetailed(gtItems, predItems);
  if (o.kind === "tech") return _techMatchDetailed(gtItems, predItems);
  return _techMatchDetailed(gtItems, predItems);
}

function _fmtTitleTok(tok) {
  const [lab, val] = String(tok).split("\u0000");
  return `${lab || "（空label）"} = ${val || "—"}`;
}

function _fmtTableTok(tok) {
  // 兼容旧分隔符 \u0001，避免页面出现 ☒
  const s = String(tok || "").replace(/\u0001/g, " | ").replace(/\u0000/g, "=");
  return s.length > 120 ? `${s.slice(0, 117)}…` : s;
}

/** 前端即时：GT-E 当前表单 vs pred_areas */
function scoreGtELive(root, view) {
  const pred = _pickAreasObject(view.pred_areas || view.pred_data || {});
  let payload;
  try {
    payload = collectGtEPayload(root);
  } catch (_) {
    payload = normalizeGtEAreasForEditor(view);
  }
  const by_area = {
    title_block: _titleMatchDetailed(
      _titleTokensPairs(payload.title_block),
      _titleTokensPairs(pred.title_block),
    ),
    additional_block: _titleMatchDetailed(
      _titleTokensPairs(payload.additional_block),
      _titleTokensPairs(pred.additional_block),
    ),
    bom: _tableMatchDetailed(_bomTokenPairs(payload.bom), _bomTokenPairs(pred.bom)),
    revisions: _tableMatchDetailed(
      _bomTokenPairs(payload.revisions),
      _bomTokenPairs(pred.revisions),
    ),
    technical_requirements: _techMatchDetailed(
      _techTokens(payload.technical_requirements),
      _techTokens(pred.technical_requirements),
    ),
  };
  const tp = Object.values(by_area).reduce((s, b) => s + b.tp, 0);
  const fp = Object.values(by_area).reduce((s, b) => s + b.fp, 0);
  const fn = Object.values(by_area).reduce((s, b) => s + b.fn, 0);
  const wrong_n = Object.values(by_area).reduce((s, b) => s + (b.wrong_n || 0), 0);
  const block = _prfCounts(tp, fp, fn);
  if (view.gt_present) block.gt_source = "saved";
  else if (fp === 0 && fn === 0 && wrong_n === 0) block.gt_source = "prefill_pred";
  else block.gt_source = "editing";
  block.note = "口径≈目标检测：错检单独列表，但计入 1 FP+1 FN 影响 P/R";
  block.wrong_n = wrong_n;
  block.by_area = by_area;
  return block;
}

function refreshLiveScore(root, view, kind) {
  const el = root.querySelector(".gt-live-score");
  if (!el) return;
  const score = kind === "T" ? scoreTableTagsLive(root, view) : scoreGtELive(root, view);
  view.score = score;
  const wrap = document.createElement("div");
  wrap.innerHTML = renderPrfStrip(score, {
    id: el.id,
    title: kind === "T" ? "打标 vs 推理" : "结构化 vs 推理",
    kind,
  });
  const neu = wrap.firstElementChild;
  if (neu) el.replaceWith(neu);
  // 同步刷新编辑表行色
  if (kind === "T") {
    const byId = _tagVerdictById(score);
    root.querySelectorAll("tr[data-oid]").forEach((tr) => {
      const gid = tr.getAttribute("data-oid") || "";
      const v = byId[gid] || "";
      tr.classList.remove("eval-row-over", "eval-row-under", "eval-row-wrong", "eval-row-ok");
      const cls = _evalVerdictRowClass(v).trim();
      if (cls) tr.classList.add(cls);
      tr.setAttribute("data-verdict", v);
    });
  }
}

function wireLiveScoreRefresh(root, view, kind) {
  const bump = () => refreshLiveScore(root, view, kind);
  root.addEventListener("change", bump);
  root.addEventListener("input", bump);
  // 初次按当前 DOM 再刷一次（与服务端 score 对齐）
  bump();
}

function showToast(msg, kind) {
  let el = $("app-toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "app-toast";
    el.className = "app-toast";
    document.body.appendChild(el);
  }
  el.className = `app-toast show ${kind || "ok"}`;
  el.textContent = msg;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.classList.remove("show");
  }, 2200);
}

/** GT-T / GT-E 自动保存：离开页签或换图时清掉定时器 */
const _gtAutosave = { timer: null, key: "", saving: false, lastPayload: "" };

function stopGtAutosave() {
  if (_gtAutosave.timer) {
    clearInterval(_gtAutosave.timer);
    _gtAutosave.timer = null;
  }
  _gtAutosave.key = "";
  _gtAutosave.lastPayload = "";
  _gtAutosave.saving = false;
}

function _setAutosaveStatus(text, kind) {
  const el = document.getElementById("gt-autosave-status");
  if (!el) return;
  el.textContent = text;
  el.className = kind === "err" ? "bad" : "muted";
}

function startGtAutosave(key, saveFn) {
  stopGtAutosave();
  _gtAutosave.key = key;
  _gtAutosave.timer = setInterval(async () => {
    if (_gtAutosave.key !== key || _gtAutosave.saving) return;
    try {
      _gtAutosave.saving = true;
      const result = await saveFn({ silent: true, autosave: true });
      if (result === "skipped") {
        /* 内容未变 */
      } else if (result === "ok" || result === true) {
        const ts = new Date();
        const hh = String(ts.getHours()).padStart(2, "0");
        const mm = String(ts.getMinutes()).padStart(2, "0");
        const ss = String(ts.getSeconds()).padStart(2, "0");
        _setAutosaveStatus(`已自动保存 ${hh}:${mm}:${ss}`, "ok");
      }
    } catch (e) {
      _setAutosaveStatus(`自动保存失败：${e.message || e}`, "err");
    } finally {
      _gtAutosave.saving = false;
    }
  }, 3000);
}


async function refreshRunAccuracy(opts) {
  const el = $("trace-run-acc");
  if (!el) return;
  const runId = $("trace-run") && $("trace-run").value;
  if (!runId) {
    el.textContent = "正确率：—";
    return;
  }
  const soft = !!(opts && opts.soft);
  const force = !!(opts && opts.force);
  const filt = traceFilterValues();
  const board = state.traceBoardByRun[runId];
  const allDrawings = state.traceDrawingsAll || [];
  const totalDrawings = allDrawings.length;

  const renderFullAcc = (acc) => {
    const text = fmtAcc(acc.text);
    const ann = fmtAcc(acc.annotation);
    const n = acc.drawings_done != null ? acc.drawings_done : "—";
    const total = acc.drawings_total != null ? acc.drawings_total : "—";
    el.innerHTML = `全量 · 文本 ${esc(text)} · 标注实例 ${esc(ann)}`
      + ` <span class="muted">（${esc(String(n))}/${esc(String(total))} 图）</span>`;
    el.title = "当前 Run 下全部图纸 × 规则包的汇总正确率（与单图口径一致）；筛选后会切换为筛选统计";
  };

  // 有筛选时：按 board 命中单元统计（与图纸下拉同一口径），勿继续展示全量 79/93
  if (hasActiveTraceFilters(filt) && board && Array.isArray(board.rows)) {
    const hitRows = board.rows.filter((r) => boardRowMatchesFilter(r, filt));
    const hitDrawings = new Set(hitRows.map((r) => String(r.drawing_id)));
    let textT = 0;
    let annT = 0;
    let textM = 0;
    let annM = 0;
    hitRows.forEach((r) => {
      const st = String(r.state || "");
      // track=annotation 含：实例明细，以及标注 PASS 无 item_details 时的规则级回退
      const isAnn = r.track === "annotation" || r.granularity === "instance";
      if (isAnn) {
        annT += 1;
        if (st === "match") annM += 1;
      } else {
        textT += 1;
        if (st === "match") textM += 1;
      }
    });
    const nDraw = `${hitDrawings.size}/${totalDrawings || "—"} 图`;
    const parts = [];
    if (filt.result === "PASS") parts.push("通过");
    else if (filt.result === "FAIL") parts.push("不通过");
    if (filt.verdict === "ok") parts.push("正确");
    else if (filt.verdict === "fail") parts.push("错误");
    if (filt.gt === "yes") parts.push("有真值");
    else if (filt.gt === "no") parts.push("无真值");
    else if (filt.gt === "pending") parts.push("待定");
    const label = parts.length ? `筛选·${parts.join("·")}` : "筛选";
    if (filt.result || filt.verdict) {
      el.innerHTML = `${esc(label)} · 文本 ${textT} 条 · 标注 ${annT} 条`
        + ` <span class="muted">（${esc(nDraw)}）</span>`;
      el.title = "文本=文本规则；标注=标注轨。正确率仅计送审(PASS/FAIL)；未送审见「未送审核」页卡";
    } else {
      const text = textT ? `${Math.round((textM / textT) * 100)}% (${textM}/${textT})` : "—";
      const ann = annT ? `${Math.round((annM / annT) * 100)}% (${annM}/${annT})` : "—";
      el.innerHTML = `${esc(label)} · 文本 ${esc(text)} · 标注 ${esc(ann)}`
        + ` <span class="muted">（${esc(nDraw)}）</span>`;
      el.title = "当前筛选条件下的命中单元统计；分母为命中条数";
    }
    return;
  }

  // 换图 soft：有缓存直接展示，不打全量接口
  if (soft && !force && state.traceAccByRun[runId]) {
    renderFullAcc(state.traceAccByRun[runId]);
    return;
  }

  // 有 board 时优先本地汇总（录入真值高频路径），避免每次打全量 gtc-accuracy（会逐图 drawing_trace）
  if (!force && applyAccuracyFromBoard(runId)) return;

  try {
    const acc = await api(`/api/runs/${encodeURIComponent(runId)}/gtc-accuracy`);
    state.traceAccByRun[runId] = acc;
    renderFullAcc(acc);
  } catch (e) {
    el.textContent = "全量正确率：—";
  }
}

/** 用 gtc-board 本地汇总正确率（与筛选统计同口径；避免逐图 drawing_trace） */
function applyAccuracyFromBoard(runId) {
  const el = $("trace-run-acc");
  const board = state.traceBoardByRun[runId];
  if (!el || !board || !Array.isArray(board.rows) || !board.rows.length) return false;
  let textT = 0;
  let annT = 0;
  let textM = 0;
  let annM = 0;
  const drawings = new Set();
  board.rows.forEach((r) => {
    if (!r || r.error) return;
    const did = String(r.drawing_id || "");
    if (did) drawings.add(did);
    if (!r.has_gt) return;
    if (r.pending_review === true || String(r.state || "") === "pending_review") return;
    const pred = String(r.pred || "").toUpperCase();
    // 与全量正确率一致：仅计送审 PASS/FAIL
    if (pred !== "PASS" && pred !== "FAIL") return;
    const isAnn = r.track === "annotation" || r.granularity === "instance";
    const st = String(r.state || "");
    if (isAnn) {
      annT += 1;
      if (st === "match") annM += 1;
    } else {
      textT += 1;
      if (st === "match") textM += 1;
    }
  });
  const totalDrawings = (state.traceDrawingsAll || []).length || drawings.size;
  const acc = {
    drawings_done: drawings.size,
    drawings_total: totalDrawings,
    text: { match: textM, total: textT, rate: textT ? textM / textT : null },
    annotation: { match: annM, total: annT, rate: annT ? annM / annT : null },
  };
  state.traceAccByRun[runId] = acc;
  const text = fmtAcc(acc.text);
  const ann = fmtAcc(acc.annotation);
  el.innerHTML = `全量 · 文本 ${esc(text)} · 标注实例 ${esc(ann)}`
    + ` <span class="muted">（${esc(String(acc.drawings_done))}/${esc(String(acc.drawings_total))} 图）</span>`;
  el.title = "由收集板本地汇总（录入真值后即时更新）；与逐图全量接口口径接近";
  return true;
}

/**
 * 保存 GT-C 后增量改 board，避免每次扫全 Run pred_report。
 * body 为刚提交的 accept 载荷。
 * 注意：实例级只改命中的那一行（annotation_id / bbox），绝不能在 aid 为空时广播到同规则全部实例，
 * 否则「真值=不存在」筛选会误判本图已标完并跳到下一张。
 */
function patchTraceBoardAfterGtC(runId, drawingId, rid, body) {
  const board = state.traceBoardByRun[runId];
  if (!board || !Array.isArray(board.rows)) return false;
  const did = String(drawingId || "");
  const rule = String(rid || "");
  const instances = Array.isArray(body && body.instances) ? body.instances : null;
  let touched = 0;

  const sameBb = (a, b) => {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length < 4 || b.length < 4) return false;
    return a.slice(0, 4).every((v, i) => Math.abs(Number(v) - Number(b[i])) < 1.5);
  };
  const rowMatchesInst = (row, inst) => {
    const aid = String((inst && inst.annotation_id) || "").trim();
    const rowAid = String((row && row.annotation_id) || "").trim();
    if (aid && rowAid) return aid === rowAid;
    if (aid || rowAid) return false;
    return sameBb(row && row.bbox, inst && inst.bbox);
  };

  const setRow = (row, exp, isPending) => {
    const pred = String(row.pred || "").toUpperCase();
    row.expected = exp;
    row.has_gt_file = true;
    row.pending_review = !!isPending;
    row.has_gt = !isPending;
    if (isPending) row.state = "pending_review";
    else if (pred === exp && (exp === "PASS" || exp === "FAIL" || exp === "SKIP")) row.state = "match";
    else if (pred === "PASS" || pred === "FAIL" || pred === "SKIP") row.state = "mismatch";
    else row.state = "need_gt";
    touched += 1;
  };

  const bodyPending = !!(body && body.pending_review);
  if (instances && instances.length) {
    instances.forEach((inst) => {
      const exp = normalizeGtExpected((inst && inst.expected) || "PASS");
      const instPending = !!(inst && inst.pending_review) || bodyPending;
      let hit = false;
      board.rows.forEach((row) => {
        if (String(row.drawing_id) !== did || String(row.rule_id) !== rule) return;
        if (row.granularity !== "instance") return;
        if (!rowMatchesInst(row, inst)) return;
        setRow(row, exp, instPending);
        hit = true;
      });
      // 无 annotation_id/bbox 对得上时：不要广播；仅当本规则只剩 1 条未标实例时才兜底
      if (!hit) {
        const open = board.rows.filter((row) => (
          String(row.drawing_id) === did
          && String(row.rule_id) === rule
          && row.granularity === "instance"
          && !row.has_gt
          && !row.pending_review
        ));
        if (open.length === 1) setRow(open[0], exp, instPending);
      }
    });
  } else {
    const exp = normalizeGtExpected((body && body.expected_status) || "PASS");
    board.rows.forEach((row) => {
      if (String(row.drawing_id) !== did || String(row.rule_id) !== rule) return;
      setRow(row, exp, bodyPending);
    });
  }

  if (!touched) return false;
  let pending = 0;
  let matched = 0;
  let mismatch = 0;
  board.rows.forEach((r) => {
    const st = String((r && r.state) || "");
    if (st === "match") matched += 1;
    else if (st === "mismatch") mismatch += 1;
    else if (st === "need_gt" || st === "no_pred" || st === "pending_review" || !r.has_gt) pending += 1;
  });
  board.summary = Object.assign({}, board.summary || {}, {
    pending,
    matched,
    mismatch,
    rows: board.rows.length,
  });
  return true;
}

/** 保存后立刻改当前图 pred_rows 的实例真值标记，供筛选立刻生效 */
function patchLocalTraceAfterGtC(rid, body) {
  const t = state.trace;
  if (!t || !Array.isArray(t.stage_views)) return;
  const view = t.stage_views.find((v) => v && (v.id === "audit" || v.panel === "audit" || v.gt_key === "C"));
  if (!view || !Array.isArray(view.pred_rows)) return;
  const rule = String(rid || "");
  const row = view.pred_rows.find((r) => String(r.rule_id) === rule);
  if (!row) return;
  const instances = Array.isArray(body && body.instances) ? body.instances : null;
  const bodyPending = !!(body && body.pending_review);
  const sameBb = (a, b) => {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length < 4 || b.length < 4) return false;
    return a.slice(0, 4).every((v, i) => Math.abs(Number(v) - Number(b[i])) < 1.5);
  };
  if (instances && instances.length && row.supports_instance_gt) {
    instances.forEach((inst) => {
      const aid = String((inst && inst.annotation_id) || "").trim();
      const exp = normalizeGtExpected((inst && inst.expected) || "PASS");
      const pending = !!(inst && inst.pending_review) || bodyPending;
      (row.details || []).forEach((d) => {
        const dAid = String((d && d.annotation_id) || "").trim();
        const hit = (aid && dAid && aid === dAid)
          || (!aid && !dAid && sameBb(d && d.bbox, inst && inst.bbox));
        if (!hit) return;
        d.gt_expected = exp;
        d.has_gt_file = true;
        d.pending_review = pending;
        d.has_gt_instance = !pending;
      });
    });
    row.pending_review = (row.details || []).some((d) => d.pending_review === true);
    row.has_gt_file = true;
    row.has_gt = (row.details || []).some((d) => d.has_gt_instance === true)
      && !(row.details || []).some((d) => d.pending_review === true && !d.has_gt_instance);
  } else {
    const exp = normalizeGtExpected((body && body.expected_status) || "PASS");
    row.expected = exp;
    row.has_gt_file = true;
    row.pending_review = bodyPending;
    row.has_gt = !bodyPending;
    row.match = !bodyPending && String(deriveRulePredStatus(row)).toUpperCase() === exp;
    (row.details || []).forEach((d) => {
      d.gt_expected = exp;
      d.has_gt_file = true;
      d.pending_review = bodyPending;
      d.has_gt_instance = !bodyPending && !row.supports_instance_gt;
    });
  }
}

function renderAuditGtPane(view) {
  const rows = view.gt_rows || [];
  if (!rows.length) {
    return `<p class="hint">尚无业务期望真值。可在「审核结果」中修改后点击「更新真值 GT-C」写入。</p>`;
  }
  const textRows = rows.filter((r) => r.rule_kind === "text" || r.kind === "audit_rule");
  const annRows = rows.filter((r) => r.rule_kind === "annotation" || r.kind === "audit_instance");
  let html = `<p class="hint">文本类按规则/区域；标注类按实例（bbox）。点击行可与左侧图纸双向高亮。</p>`;

  if (textRows.length) {
    html += `<h4 class="gt-section-title">文本区域规则</h4>`;
    html += `<table class="trace-table"><thead><tr>
      <th>规则名称</th><th>规则要求</th><th>实例</th><th>业务期望真值</th>
    </tr></thead><tbody>`;
    html += textRows.map((r) =>
      `<tr class="clickable" data-oid="${esc(r.id)}">
        <td>${esc(r.rule_name || r.rule_id || "—")}</td>
        <td class="gt-prompt-cell">${esc((r.audit_prompt || "").slice(0, 120) || "—")}</td>
        <td>${esc(r.instance_label || "—")}</td>
        <td><span class="badge ${r.expected === "PASS" ? "pass" : r.expected === "SKIP" ? "skip" : "fail"}">${esc(r.expected)}</span></td>
      </tr>`
    ).join("") + `</tbody></table>`;
  }

  if (annRows.length) {
    html += `<h4 class="gt-section-title">标注信息规则（实例级）</h4>`;
    html += `<table class="trace-table"><thead><tr>
      <th>规则名称</th><th>规则要求</th><th>标注类别</th><th>实例</th><th>业务期望真值</th>
    </tr></thead><tbody>`;
    html += annRows.map((r) =>
      `<tr class="clickable" data-oid="${esc(r.id)}">
        <td>${esc(r.rule_name || r.rule_id || "—")}</td>
        <td class="gt-prompt-cell">${esc((r.audit_prompt || "").slice(0, 120) || "—")}</td>
        <td>${esc(r.category_zh || "—")}</td>
        <td>${esc(r.instance_label || r.annotation_id || "—")}</td>
        <td><span class="badge ${r.expected === "PASS" ? "pass" : r.expected === "SKIP" ? "skip" : "fail"}">${esc(r.expected)}</span></td>
      </tr>`
    ).join("") + `</tbody></table>`;
  }

  if (!textRows.length && !annRows.length) {
    html += `<p class="muted">尚无业务期望真值</p>`;
  }
  return html;
}

function renderAuditPane(t, view, isGt, opts) {
  if (isGt) return renderAuditGtPane(view);

  const mode = (opts && opts.mode) || "audit"; // audit | skip
  const pred = view.pred || {};
  const acc = pred.accuracy || {};
  const textAcc = acc.text || {};
  const annAcc = acc.annotation || {};
  const allRows = filterAuditRowsForTrace(view.pred_rows || pred.rows || []);
  const split = splitAuditRowsBySkip(allRows);
  const rows = mode === "skip" ? split.skipped : split.audited;

  if (mode === "skip") {
    let html = `<div class="audit-summary">未送审核（SKIP）· ${rows.length} 条`
      + ` · <span class="muted">含：本图无该类别、子类型不匹配等代码判定；不计入正确率分母</span></div>`;
    html += rows.map((r) => renderAuditRuleCard(r)).join("") || '<p class="muted">本图无未送审核条目</p>';
    return html;
  }

  let html = `<div class="audit-summary">`
    + (String((t && t.audit_source) || "") === "gt_e"
      ? `<div class="audit-oracle-note">本次结论由字段真值送审得到，用来评审核模块；与「推理 Run 的审核对错」不是同一个数。</div>`
      : "")
    + `文本规则正确率：${fmtAcc(textAcc)}`
    + ` · 标注实例正确率：${fmtAcc(annAcc)}`
    + ` · <span class="muted">正确率仅计送审(PASS/FAIL)且已标真值；SKIP 见「未送审核」</span>`
    + ` · 点击「审核实例」定位左侧图纸</div>`;
  html += rows.map((r) => renderAuditRuleCard(r)).join("") || '<p class="muted">无审核结果</p>';
  return html;
}

function fmtClassZhEn(zh, en) {
  const a = String(zh || "").trim();
  const b = String(en || "").trim();
  if (a && b && a !== b) return `${a} (${b})`;
  return a || b || "—";
}

function _areaLabelZh(key) {
  const map = {
    title_block: "标题栏",
    additional_block: "附加栏",
    bom: "明细栏",
    revisions: "变更栏",
    technical_requirements: "技术要求",
  };
  return map[key] || key || "—";
}

function _expectStatusZh(st) {
  if (st === "AUDITED") return "应审核";
  if (st === "SKIP") return "应跳过";
  return st || "—";
}

function _formatTraceFields(fields) {
  const list = fields || [];
  if (!list.length) return `<span class="muted">（空）</span>`;
  return `<ul class="comp-list">${list.map((f) => {
    if (!f) return "";
    if (f.kind === "kv") {
      const lab = (f.label == null || String(f.label).trim() === "") ? "（无字段名）" : f.label;
      return `<li>${esc(lab)} = <code>${esc(f.value == null ? "null" : f.value)}</code></li>`;
    }
    return `<li>${esc(f.text || "—")}</li>`;
  }).join("")}</ul>`;
}

/** 文本规则全流程溯源卡（适用性 / 内容 → OCR/VLM推导 等） */
function renderTextTraceCard(tr, opts) {
  if (!tr || typeof tr !== "object") return "";
  const force = !!(opts && opts.force);
  const app = tr.applicability || "ok";
  const kind = tr.mismatch_kind || "none";
  const show = force || app !== "ok" || kind === "content";
  if (!show) return "";

  let title = "文本轨溯源";
  let tone = "info";
  if (app === "under_audit") {
    title = "少送审（该审却跳过）";
    tone = "bad";
  } else if (app === "over_audit") {
    title = "多送审（该跳却送审）";
    tone = "warn";
  } else if (kind === "content") {
    title = "内容不一致（已送审但对错不符）";
    tone = "bad";
  }

  const chain = "版面检测 → table分类打标 → OCR/VLM推导 → 模型审核";
  const kindZh = tr.text_audit_grain === "item" || tr.applicability_kind === "field"
    ? "item（空块跳过）"
    : (tr.text_audit_grain === "area" || tr.applicability_kind === "existence"
      ? "area（空块仍审）" : "");
  return `<details class="text-trace-card" open>
    <summary class="text-trace-sum ${tone}">${esc(title)}</summary>
    <div class="text-trace-body">
      <p class="hint">链路：${esc(chain)}</p>
      <p class="hint muted">「期望适用」由 text_audit_grain 纯代码判定：area=缺块仍应审；item=缺块应跳。与「GT-C 期望」(PASS/FAIL) 不是同一层。</p>
      <div class="text-trace-grid">
        <div><span class="muted">目标块</span><div>${esc(_areaLabelZh(tr.target))}${kindZh ? ` <span class="muted sm">· ${esc(kindZh)}</span>` : ""}</div></div>
        <div><span class="muted">期望适用</span><div><span class="badge ${tr.expected_status === "AUDITED" ? "pass" : "skip"}">${esc(_expectStatusZh(tr.expected_status))}</span></div></div>
        <div><span class="muted">实际结论</span><div><span class="badge ${auditStatusBadgeClass(tr.pred_status)}">${esc(tr.pred_status || "—")}</span></div></div>
        ${tr.gtc_expected ? `<div><span class="muted">GT-C 期望</span><div><span class="badge ${auditStatusBadgeClass(tr.gtc_expected)}">${esc(tr.gtc_expected)}</span></div></div>` : ""}
      </div>
      ${tr.attribution || tr.blame_zh
        ? `<div class="comp-callout ${tone}"><strong>归因节点：</strong>${esc(tr.attribution || tr.blame_zh)}</div>`
        : ""}
      <div class="comp-split">
        <div><h5 class="comp-subh">GT-E 内容（内容真值）</h5>${_formatTraceFields(tr.gt_fields)}</div>
        <div><h5 class="comp-subh">推理文本区</h5>${_formatTraceFields(tr.pred_fields)}</div>
      </div>
      <p class="muted sm">内容不一致时，优先视为「OCR/VLM推导」阶段问题（OCR 行级真值后续可再补）。</p>
    </div>
  </details>`;
}

function renderCompletenessPane(t) {
  const c = t && t.completeness;
  if (!c || c.error) {
    return `<div class="comp-empty">
      <p class="hint">暂无完整性报告。</p>
      <ol class="comp-howto">
        <li>在数据集上传 <strong>GT-B 目标检测</strong>（及可选 OCR 区检）</li>
        <li>完成相关真值（打标 GT-T / 细类 GT-G / 字段 GT-E）后跑 Run</li>
        <li>或调用 completeness?recompute=1 重算</li>
      </ol>
      ${c && c.error ? `<p class="muted">${esc(c.error)}</p>` : ""}
    </div>`;
  }
  const det = (c.completeness && c.completeness.detection) || (c.align && c.align.summary) || {};
  const sum = (c.completeness && c.completeness.summary) || {};
  const rules = (c.completeness && c.completeness.rules) || [];
  const links = (c.align && c.align.links) || [];
  const fn = links.filter((x) => x.status === "FN");
  const fp = links.filter((x) => x.status === "FP");
  const tp = links.filter((x) => x.status === "TP");
  const covPct = det.coverage != null ? Math.round(det.coverage * 100) + "%" : "—";
  const et = c.expected_text || {};
  const etRules = et.per_rule || [];
  const areas = et.areas_present || [];
  const areasZh = areas.map(_areaLabelZh).join("、") || "（无）";
  const taa = c.text_area_align || {};
  const taSum = taa.summary || {};
  const taFn = taa.fn || [];
  const taFp = taa.fp || [];
  const taTp = taa.tp || [];
  const taCov = taSum.coverage != null ? Math.round(taSum.coverage * 100) + "%" : "—";

  let html = `<div class="comp-pane">`;
  html += `<p class="comp-lead">完整性分两条链路看：
    <strong>标注轨</strong>——检测框漏检/误检 + 规则该审/该跳；
    <strong>文本轨</strong>——语义块是否漏提/多提 + 文本规则该审/该跳。
    <span class="muted">与审核对错率分母无关。</span></p>`;

  html += `<div class="comp-metrics">
    <div class="comp-metric">
      <div class="comp-metric-label">标注检测覆盖</div>
      <div class="comp-metric-value">${esc(covPct)}</div>
      <div class="comp-metric-sub">TP ${det.tp ?? "—"} / FN ${det.fn ?? "—"} / FP ${det.fp ?? "—"}</div>
    </div>
    <div class="comp-metric">
      <div class="comp-metric-label">文本块覆盖</div>
      <div class="comp-metric-value">${esc(taCov)}</div>
      <div class="comp-metric-sub">TP ${taSum.tp ?? "—"} / FN ${taSum.fn ?? "—"} / FP ${taSum.fp ?? "—"}</div>
    </div>
    <div class="comp-metric">
      <div class="comp-metric-label">标注应审实例</div>
      <div class="comp-metric-value">${esc(String(sum.expected_audited_n ?? "—"))}</div>
      <div class="comp-metric-sub">应跳过规则 ${esc(String(sum.expected_skip_rules_n ?? "—"))}</div>
    </div>
    <div class="comp-metric">
      <div class="comp-metric-label">文本应审</div>
      <div class="comp-metric-value">${esc(String(et.expected_audited_n ?? "—"))}</div>
      <div class="comp-metric-sub">应跳过 ${esc(String(et.expected_skip_rules_n ?? "—"))}</div>
    </div>
  </div>`;

  html += `<section class="comp-section">
    <h4 class="comp-section-title">① 标注检测对齐 <span class="muted">评估范围 = 标注目标检测 GT-B</span></h4>
    <p class="hint">把 GT-B 实例与推理检测框按 IoU≥0.5 匹配：命中=TP，真值有推理无=漏检FN，推理有真值无=误检FP。</p>`;
  if (!fn.length && !fp.length && !tp.length) {
    html += `<p class="muted">暂无对齐明细（可能尚未上传 GT-B 或未写出 align）。</p>`;
  } else {
    if (fn.length) {
      html += `<div class="comp-callout bad"><strong>漏检 FN（${fn.length}）</strong> — 真值有、模型没检出，优先补检或查坐标缩放。
        <ul class="comp-list">${fn.map((x) =>
          `<li><code>${esc(x.gt_ann_id)}</code> ${esc(fmtClassZhEn(x.gt_class_zh, x.gt_class_id))}</li>`
        ).join("")}</ul></div>`;
    } else {
      html += `<div class="comp-callout ok"><strong>无漏检 FN</strong> — GT-B 实例均被推理命中（或无 GT 实例）。</div>`;
    }
    if (fp.length) {
      html += `<div class="comp-callout warn"><strong>误检 FP（${fp.length}）</strong> — 模型多检了真值没有的框。
        <ul class="comp-list">${fp.map((x) =>
          `<li><code>${esc(x.pred_ann_id)}</code> ${esc(x.pred_class_id || "—")}</li>`
        ).join("")}</ul></div>`;
    }
    if (tp.length) {
      html += `<details class="comp-details"><summary>已匹配 TP（${tp.length}）</summary>
        <ul class="comp-list">${tp.map((x) =>
          `<li><code>${esc(x.gt_ann_id)}</code> → <code>${esc(x.pred_ann_id || "—")}</code>
            ${esc(fmtClassZhEn(x.gt_class_zh, x.gt_class_id))}</li>`
        ).join("")}</ul></details>`;
    }
  }
  html += `</section>`;

  // 文本轨：语义块漏提/多提（与标注框 IoU 对齐并列）
  {
    const gtZh = (taa.gt_areas || []).map(_areaLabelZh).join("、") || "（无）";
    const predZh = (taa.pred_areas || []).map(_areaLabelZh).join("、") || "（无）";
    html += `<section class="comp-section">
      <h4 class="comp-section-title">①′ 文本块存在性对齐 <span class="muted">文本信息审核链路</span></h4>
      <p class="hint">对照「真值认定存在的语义块」与「推理文本区是否抽出内容」：
        真值有、推理空 = <strong>漏提</strong>；推理有、真值未认定 = <strong>多提</strong>。
        （按标题栏/明细栏/变更栏/附加栏/技术要求，不是检测框 IoU。）</p>
      <div class="comp-callout info">
        <div><strong>真值认定：</strong>${esc(gtZh)}</div>
        <div style="margin-top:0.2rem"><strong>推理抽出：</strong>${esc(predZh)}</div>
      </div>`;
    if (!(taa.gt_areas || []).length && !(taa.pred_areas || []).length) {
      html += `<p class="muted">暂无文本块对照（请先完成 GT-T/GT-E，并确保 Run 产出了文本区结构化结果）。</p>`;
    } else {
      if (taFn.length) {
        html += `<div class="comp-callout bad"><strong>漏提 FN（${taFn.length}）</strong> — 真值认定有该块，但推理对应文本区为空。
          <ul class="comp-list">${taFn.map((k) => `<li>${esc(_areaLabelZh(k))}</li>`).join("")}</ul></div>`;
      } else if ((taa.gt_areas || []).length) {
        html += `<div class="comp-callout ok"><strong>无漏提</strong> — 真值认定的文本块，推理均抽出了内容。</div>`;
      }
      if (taFp.length) {
        html += `<div class="comp-callout warn"><strong>多提 FP（${taFp.length}）</strong> — 推理抽出了内容，但打标/GT-E 未认定该块。
          <ul class="comp-list">${taFp.map((k) => `<li>${esc(_areaLabelZh(k))}</li>`).join("")}</ul></div>`;
      }
      if (taTp.length) {
        html += `<details class="comp-details"><summary>双方均有 TP（${taTp.length}）</summary>
          <ul class="comp-list">${taTp.map((k) => `<li>${esc(_areaLabelZh(k))}</li>`).join("")}</ul></details>`;
      }
    }
    html += `</section>`;
  }

  if (rules.length) {
    const skipBad = rules.filter((r) => r.skip_consistency === "SKIP_BAD");
    html += `<section class="comp-section">
      <h4 class="comp-section-title">② 标注规则应审 / 应跳过 <span class="muted">依赖 GT-G 细类</span></h4>
      <p class="hint">「期望」来自真值实例是否命中规则 annotation_type；「pred」是模型审核结论。SKIP_OK=该跳且确实跳了；SKIP_BAD=该跳但模型仍审了。</p>`;
    if (skipBad.length) {
      html += `<div class="comp-callout bad"><strong>${skipBad.length} 条 SKIP_BAD</strong>：真值认为应跳过，但 pred 仍给出了审核结果。</div>`;
    }
    html += `<table class="trace-table comp-table"><thead><tr>
      <th>规则</th><th>期望</th><th>模型</th><th>应审数</th><th>已匹配</th><th>覆盖</th>
    </tr></thead><tbody>`;
    html += rules.map((r) => {
      const exp = r.expected_status || "—";
      const expZh = _expectStatusZh(exp);
      const skipNote = r.skip_consistency
        ? ` <span class="badge ${r.skip_consistency === "SKIP_OK" ? "pass" : "fail"}">${esc(r.skip_consistency)}</span>`
        : "";
      return `<tr>
        <td>${esc(r.rule_name || r.rule_id)}</td>
        <td><span class="badge ${exp === "AUDITED" ? "pass" : "skip"}">${esc(expZh)}</span>${skipNote}</td>
        <td><span class="badge ${auditStatusBadgeClass(r.pred_status)}">${esc(r.pred_status || "—")}</span></td>
        <td>${esc(String(r.expected_audited_n ?? "—"))}</td>
        <td>${esc(String(r.matched_n ?? "—"))}</td>
        <td>${r.coverage != null ? Math.round(r.coverage * 100) + "%" : "—"}</td>
      </tr>`;
    }).join("") + `</tbody></table></section>`;
  }

  if (etRules.length || areas.length) {
    const audited = etRules.filter((r) => r.expected_status === "AUDITED");
    const skipped = etRules.filter((r) => r.expected_status === "SKIP");
    html += `<section class="comp-section">
      <h4 class="comp-section-title">③ 文本规则应审 / 应跳过 <span class="muted">评估范围 = 打标GT ∪ GT-E 非空块</span></h4>
      <div class="comp-callout info">
        <strong>图上已认定存在的文本块：</strong>${esc(areasZh)}
        <div class="muted" style="margin-top:0.25rem">来自 GT-T 打标 + GT-E 文本区非空并集。
          适用性看规则 <strong>text_audit_grain</strong>（纯代码）：
          <strong>area</strong> = 缺块仍应审核；
          <strong>item</strong> = 缺块应跳过。
          与「GT-C 期望」(PASS/FAIL) 不是同一层。</div>
      </div>`;
    if (skipped.length && !areas.length) {
      html += `<div class="comp-callout warn">当前没有任何文本块被认定为「存在」。若图上其实有明细/标题等，请先在 <strong>GT-T</strong> 打标或补全 <strong>GT-E</strong>。（area 层级规则仍会列入「应审核」。）</div>`;
    }
    if (etRules.length) {
      html += `<div class="comp-split">
        <div><h5 class="comp-subh">应审核（${audited.length}）</h5>`;
      if (!audited.length) {
        html += `<p class="muted">无</p>`;
      } else {
        html += `<table class="trace-table comp-table"><thead><tr><th>规则</th><th>目标块</th><th>层级</th></tr></thead><tbody>`
          + audited.map((r) => {
            const g = r.text_audit_grain || (r.applicability_kind === "field" ? "item" : "area");
            return `<tr><td>${esc(r.rule_name || r.rule_id)}</td><td>${esc(_areaLabelZh(r.target))}</td><td class="muted">${esc(g)}</td></tr>`;
          }).join("")
          + `</tbody></table>`;
      }
      html += `</div><div><h5 class="comp-subh">应跳过（${skipped.length}）</h5>`;
      if (!skipped.length) {
        html += `<p class="muted">无</p>`;
      } else {
        html += `<table class="trace-table comp-table"><thead><tr><th>规则</th><th>目标块</th><th>原因</th></tr></thead><tbody>`
          + skipped.map((r) => {
            const tgt = r.target || "";
            let reason = `图上未认定存在「${_areaLabelZh(tgt)}」（item 层级）`;
            if (areas.includes(tgt)) reason = "块存在但仍跳过（检查规则配置）";
            else if ((r.text_audit_grain || "") === "area" || r.applicability_kind === "existence") {
              reason = "area 层级异常被标跳过（应检查）";
            }
            return `<tr><td>${esc(r.rule_name || r.rule_id)}</td><td>${esc(_areaLabelZh(tgt))}</td>
              <td class="muted">${esc(reason)}</td></tr>`;
          }).join("")
          + `</tbody></table>`;
      }
      html += `</div></div>`;
    }
    html += `</section>`;
  }

  // ④ 应审集合 vs 实审集合（多送 / 少送）+ 内容不一致
  const tac = c.text_audit_completeness || {};
  const over = tac.over_audit || [];
  const under = tac.under_audit || [];
  const contentMm = tac.content_mismatch || [];
  if (tac.per_rule || over.length || under.length || contentMm.length
      || tac.expected_audited_n != null || tac.actual_audited_n != null) {
    html += `<section class="comp-section">
      <h4 class="comp-section-title">④ 文本规则送审差集 <span class="muted">期望应审 vs 实际送审</span></h4>
      <p class="hint">与正确率分母无关：这里只看「该不该送审」。多送=真值应跳却审了；少送=真值应审却跳了。
        内容不一致=双方均已送审，但 PASS/FAIL 与 GT-C 不符（对照 GT-E → OCR/VLM推导）。</p>
      <div class="comp-metrics">
        <div class="comp-metric">
          <div class="comp-metric-label">期望应审</div>
          <div class="comp-metric-value">${esc(String(tac.expected_audited_n ?? "—"))}</div>
        </div>
        <div class="comp-metric">
          <div class="comp-metric-label">实际送审</div>
          <div class="comp-metric-value">${esc(String(tac.actual_audited_n ?? "—"))}</div>
        </div>
        <div class="comp-metric">
          <div class="comp-metric-label">多送审</div>
          <div class="comp-metric-value">${esc(String(tac.over_audit_n ?? over.length))}</div>
        </div>
        <div class="comp-metric">
          <div class="comp-metric-label">少送审</div>
          <div class="comp-metric-value">${esc(String(tac.under_audit_n ?? under.length))}</div>
        </div>
      </div>`;
    if (under.length) {
      html += `<div class="comp-callout bad"><strong>少送审（${under.length}）</strong>
        <ul class="comp-list">${under.map((r) =>
          `<li><strong>${esc(r.rule_name || r.rule_id)}</strong> · ${_areaLabelZh(r.target)}
            · 期望应审 / 实际 <span class="badge ${auditStatusBadgeClass(r.pred_status)}">${esc(r.pred_status || "—")}</span>
            <div class="muted">${esc(r.blame_zh || r.attribution || "")}</div></li>`
        ).join("")}</ul></div>`;
    } else {
      html += `<div class="comp-callout ok"><strong>无少送审</strong> — 期望应审的规则均已送审（或尚无文本规则）。</div>`;
    }
    if (over.length) {
      html += `<div class="comp-callout warn"><strong>多送审（${over.length}）</strong>
        <ul class="comp-list">${over.map((r) =>
          `<li><strong>${esc(r.rule_name || r.rule_id)}</strong> · ${_areaLabelZh(r.target)}
            · 期望应跳 / 实际 <span class="badge ${auditStatusBadgeClass(r.pred_status)}">${esc(r.pred_status || "—")}</span>
            <div class="muted">${esc(r.blame_zh || r.attribution || "")}</div></li>`
        ).join("")}</ul></div>`;
    } else {
      html += `<div class="comp-callout ok"><strong>无多送审</strong> — 未发现「应跳却送审」的文本规则。</div>`;
    }
    if (contentMm.length) {
      html += `<div class="comp-callout bad"><strong>内容不一致（${contentMm.length}）</strong> — 已送审但对错与 GT-C 不符；对照 GT-E。
        <ul class="comp-list">${contentMm.map((r) =>
          `<li><strong>${esc(r.rule_name || r.rule_id)}</strong>
            · pred <span class="badge ${auditStatusBadgeClass(r.pred_status)}">${esc(r.pred_status)}</span>
            · GT-C <span class="badge ${auditStatusBadgeClass(r.gtc_expected)}">${esc(r.gtc_expected || "—")}</span>
            <div class="muted">${esc(r.attribution || "OCR/VLM推导")}</div></li>`
        ).join("")}</ul></div>`;
    }
    html += `</section>`;
  }

  html += `</div>`;
  return html;
}

function renderTraceDataPane(t, view) {
  stopGtAutosave();
  const predEl = $("trace-data-pred");
  const skipEl = $("trace-data-skip");
  const compEl = $("trace-data-completeness");
  const gtEl = $("trace-data-gt");
  const panel = view.panel || "list";
  const predRows = view.pred_rows || [];
  const gtRows = view.gt_rows || [];
  const gk = gtKey(view);
  const canAccept = view.accept_pred === true;

  if (panel === "audit") {
    if (predEl) predEl.innerHTML = renderAuditPane(t, view, false, { mode: "audit" });
    if (skipEl) skipEl.innerHTML = renderAuditPane(t, view, false, { mode: "skip" });
    if (compEl) compEl.innerHTML = renderCompletenessPane(t);
    if (gtEl) gtEl.innerHTML = renderAuditPane(t, view, true);
    const saveGtC = async (rid, body) => {
      // 串行化：连点时排队，避免 loadTrace / board 请求堆积越点越卡
      const prev = state._gtcSaveChain || Promise.resolve();
      let release;
      const gate = new Promise((r) => { release = r; });
      state._gtcSaveChain = prev.then(() => gate);
      try {
        await prev.catch(() => {});
        document.querySelectorAll(".gtc-update-btn, .gtc-pending-btn").forEach((b) => { b.disabled = true; });
        await api(`/api/runs/${t.run_id}/drawings/${encodeURIComponent(t.drawing_id)}/gt-c`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        showToast(
          body && body.pending_review
            ? "已标为待定（待专家核验）"
            : "真值已确认并更新",
          "ok"
        );
        // 本地先改 trace 行，使「不存在/待定」筛选立刻藏掉本条，避免整页跳图才像「换条目」
        patchLocalTraceAfterGtC(rid, body);
        const patched = patchTraceBoardAfterGtC(t.run_id, t.drawing_id, rid, body);
        if (!patched) {
          try {
            await refreshTraceBoard(t.run_id);
          } catch (e) {
            console.warn("gtc-board refresh", e);
          }
        }
        const stayDrawing = String(t.drawing_id || "");
        if (hasActiveTraceFilters(traceFilterValues())) {
          fillTraceDrawingSelect();
          const nowDrawing = ($("trace-drawing") && $("trace-drawing").value) || "";
          if (nowDrawing && stayDrawing && nowDrawing !== stayDrawing) {
            showToast("本图在当前筛选下已无匹配项，已跳到下一张", "ok");
            await loadTrace({ preserveView: false });
          } else {
            // 仍留在本图：只重绘右侧，已标条目按筛选消失
            if ($("trace-drawing") && stayDrawing) $("trace-drawing").value = stayDrawing;
            await loadTrace({ preserveView: true });
          }
        } else {
          syncTraceDrawingMarks();
          await loadTrace({ preserveView: true });
        }
        refreshRunAccuracy({ soft: true }).catch(() => {});
      } finally {
        document.querySelectorAll(".gtc-update-btn, .gtc-pending-btn").forEach((b) => { b.disabled = false; });
        if (release) release();
      }
    };
    const sameBbox = (a, b) => {
      if (!Array.isArray(a) || !Array.isArray(b) || a.length < 4 || b.length < 4) return false;
      return a.slice(0, 4).every((v, i) => Math.abs(Number(v) - Number(b[i])) < 1.5);
    };
    const instKey = (x) => {
      const aid = String((x && x.annotation_id) || "").trim();
      if (aid) return `id:${aid}`;
      const bb = (x && x.bbox) || null;
      if (Array.isArray(bb) && bb.length >= 4) {
        return `bb:${bb.slice(0, 4).map((v) => Math.round(Number(v))).join(",")}`;
      }
      return "";
    };
    /** 只更新当前点击的那一条实例；其它实例仅保留已有真值，绝不按 pred 自动补写 */
    const buildMergedInstancesForOne = (rid, tip, expected, opts) => {
      const pendingFlag = !!(opts && opts.pending_review);
      const rawRow = (view.pred_rows || []).find((x) => String(x.rule_id) === String(rid));
      const allDetails = (rawRow && rawRow.details) || [];
      // 已有真值从「未筛选」明细取，避免筛「不存在」时丢已标实例
      const seed = [];
      allDetails.forEach((d, i) => {
        if (!(d.has_gt_instance || d.pending_review || d.has_gt_file)) return;
        if (!(d.annotation_id || (Array.isArray(d.bbox) && d.bbox.length >= 4))) return;
        seed.push({
          annotation_id: d.annotation_id || "",
          bbox: d.bbox || null,
          expected: d.gt_expected || "PASS",
          reason: d.reason || "",
          class_name: d.class_name || "",
          content: d.content || "",
          gt_id: d.gt_id || `gt_${rid}_${i}`,
          pending_review: d.pending_review === true,
        });
      });
      const gtDoc = (view.gt_data && view.gt_data[rid]) || {};
      (gtDoc.per_annotation || []).forEach((ex, i) => {
        if (!ex || typeof ex !== "object") return;
        if (!(ex.annotation_id || (Array.isArray(ex.bbox) && ex.bbox.length >= 4))) return;
        const k = instKey(ex);
        if (k && seed.some((s) => instKey(s) === k)) return;
        seed.push({
          annotation_id: ex.annotation_id || "",
          bbox: ex.bbox || null,
          expected: normalizeGtExpected(ex.expected || "PASS"),
          reason: ex.reason || "",
          class_name: ex.class_name || "",
          content: ex.content || "",
          gt_id: ex.gt_id || `gt_${rid}_${i}`,
          pending_review: !!ex.pending_review,
        });
      });

      const aid = String((tip && tip.annotation_id) || "").trim();
      const oid = String((tip && tip.detailId) || "").trim();
      let target = null;
      if (aid) target = allDetails.find((d) => String(d.annotation_id || "") === aid) || null;
      if (!target && oid) target = allDetails.find((d) => String(d.id || "") === oid) || null;
      if (!target && tip && tip.idx != null && Number.isFinite(tip.idx)) {
        // data-idx 来自当前筛选后的列表
        const shown = filterAuditRowsForTrace(rawRow ? [rawRow] : []).find((x) => String(x.rule_id) === String(rid));
        target = ((shown && shown.details) || [])[tip.idx] || null;
      }
      if (!target) return [];

      const byKey = new Map();
      seed.forEach((ex, i) => {
        const k = instKey(ex) || `ex:${i}`;
        byKey.set(k, {
          annotation_id: ex.annotation_id || "",
          bbox: ex.bbox || null,
          expected: normalizeGtExpected(ex.expected || "PASS"),
          reason: ex.reason || "",
          class_name: ex.class_name || "",
          content: ex.content || "",
          gt_id: ex.gt_id || `gt_${rid}_${i}`,
          pending_review: !!ex.pending_review,
        });
      });

      const targetKey = instKey(target) || `shown:${aid || oid || tip.idx}`;
      let prev = byKey.get(targetKey);
      if (!prev) {
        prev = [...byKey.values()].find((ex) => (
          (target.annotation_id && ex.annotation_id && String(ex.annotation_id) === String(target.annotation_id))
          || sameBbox(target.bbox, ex.bbox)
        ));
      }
      byKey.set(targetKey, {
        annotation_id: target.annotation_id || "",
        bbox: target.bbox || null,
        expected: normalizeGtExpected(expected),
        reason: target.reason || "",
        class_name: target.class_name || "",
        content: target.content || "",
        gt_id: (prev && prev.gt_id) || target.gt_id || `gt_${rid}_${aid || tip.idx || 0}`,
        pending_review: pendingFlag,
      });

      return [...byKey.values()].filter((x) => x.annotation_id || (Array.isArray(x.bbox) && x.bbox.length >= 4));
    };
    const bindGtcHandlers = (root) => {
      if (!root) return;
      root.querySelectorAll("[data-gtc-save]").forEach((btn) => {
        btn.onclick = async () => {
          const rid = btn.getAttribute("data-gtc-save");
          const safe = btn.getAttribute("data-safe");
          try {
            await saveGtC(rid, {
              rule_id: rid,
              expected_status: $(`gtc-${safe}`).value,
              notes: "",
              use_pred: true,
              pending_review: false,
            });
          } catch (e) { alert(e.message); }
        };
      });
      root.querySelectorAll("[data-gtc-pending]").forEach((btn) => {
        btn.onclick = async () => {
          const rid = btn.getAttribute("data-gtc-pending");
          const safe = btn.getAttribute("data-safe");
          try {
            await saveGtC(rid, {
              rule_id: rid,
              expected_status: $(`gtc-${safe}`).value,
              notes: "pending_review",
              use_pred: true,
              pending_review: true,
            });
          } catch (e) { alert(e.message); }
        };
      });
      root.querySelectorAll("[data-gtc-save-one]").forEach((btn) => {
        btn.onclick = async () => {
          const rid = btn.getAttribute("data-gtc-save-one");
          const idx = Number(btn.getAttribute("data-idx"));
          const row = btn.closest(".audit-detail-row") || btn.closest(".audit-card");
          // 优先用行内 select，避免 rule_id 特殊字符导致属性选择器失败
          const sel = (row && row.querySelector(".gtc-inst-exp")) || null;
          const expected = (sel && sel.value) || "PASS";
          const annId = (sel && sel.getAttribute("data-ann-id")) || "";
          const oidBtn = row && row.querySelector("[data-oid]");
          const detailId = (oidBtn && oidBtn.getAttribute("data-oid")) || "";
          try {
            const instances = buildMergedInstancesForOne(
              rid, { idx, annotation_id: annId, detailId }, expected, { pending_review: false }
            );
            if (!instances.length) throw new Error("未找到可保存的标注实例");
            await saveGtC(rid, {
              rule_id: rid,
              instances,
              notes: "",
              use_pred: false,
              pending_review: false,
            });
          } catch (e) { alert(e.message); }
        };
      });
      root.querySelectorAll("[data-gtc-pending-one]").forEach((btn) => {
        btn.onclick = async () => {
          const rid = btn.getAttribute("data-gtc-pending-one");
          const idx = Number(btn.getAttribute("data-idx"));
          const row = btn.closest(".audit-detail-row") || btn.closest(".audit-card");
          const sel = (row && row.querySelector(".gtc-inst-exp")) || null;
          const expected = (sel && sel.value) || "PASS";
          const annId = (sel && sel.getAttribute("data-ann-id")) || "";
          const oidBtn = row && row.querySelector("[data-oid]");
          const detailId = (oidBtn && oidBtn.getAttribute("data-oid")) || "";
          try {
            const instances = buildMergedInstancesForOne(
              rid, { idx, annotation_id: annId, detailId }, expected, { pending_review: true }
            );
            if (!instances.length) throw new Error("未找到可保存的标注实例");
            await saveGtC(rid, {
              rule_id: rid,
              instances,
              notes: "pending_review",
              use_pred: false,
              pending_review: true,
            });
          } catch (e) { alert(e.message); }
        };
      });
      bindRowSelect(root);
      bindReasonToggles(root);
    };
    bindGtcHandlers(predEl);
    bindGtcHandlers(skipEl);
    bindRowSelect(gtEl);
    return;
  }

  const renderByPanel = (rows, empty, panelOpts) => {
    const po = panelOpts || {};
    if (panel === "regions") return renderRegionTable(rows, empty);
    if (panel === "tag_table") return renderTagTable(rows, empty, {
      score: view.score,
      side: po.side || "pred",
      gtRows: view.gt_rows || [],
    });
    if (panel === "ocr_lines") return renderOcrTable(rows, empty);
    if (panel === "ann_ocr_table") return renderAnnOcrTable(rows, empty);
    if (panel === "ann_detect_table") return renderAnnDetectTable(rows, empty);
    if (panel === "fields_table") {
      return renderFieldsTable(rows, empty, {
        score: view.score,
        side: po.side || "pred",
        area: po.area || state.traceRegionKey || "",
        runId: t.run_id,
        drawingId: t.drawing_id,
      });
    }
    if (panel === "vlm_table") return renderVlmTable(rows, empty);
    return `<pre class="log mini">${esc(JSON.stringify(rows, null, 2).slice(0, 3000))}</pre>`;
  };

  function fillGroupedPane(el, rows, emptyHint, applyOverlay, side) {
    const paneSide = side || "pred";
    if (panel === "ocr_lines") {
      const groups = groupRowsBy(rows, ocrRegionKey);
      const { tabsHtml, active, keys } = renderRegionSubtabs(
        groups, ocrRegionOrder(Object.keys(groups)), ocrRegionLabel, state.traceRegionKey
      );
      state.traceRegionKey = active;
      const filtered = groups[active] || [];
      const sample = filtered[0] || {};
      const tagHint = Array.isArray(sample.tags) && sample.tags.length
        ? `<p class="hint">当前区域打标：<strong>${esc(sample.tags.join(" + "))}</strong>`
          + `${sample.ocr_skipped || filtered.some((r) => r.kind === "crop_tag" && r.ocr_skipped) ? "（已跳过 OCR）" : ""}</p>`
        : "";
      el.innerHTML = `<p class="hint">${rows.length} 条 · 区域 ${keys.length} · 点击行高亮左侧</p>`
        + tabsHtml + tagHint + renderByPanel(filtered, emptyHint, { side: paneSide });
      el.querySelectorAll(".region-subtab").forEach((btn) => {
        btn.onclick = () => {
          state.traceRegionKey = btn.getAttribute("data-region") || "";
          renderTraceDataPane(t, view);
        };
      });
      if (applyOverlay) {
        const ovItems = ((state.traceDataTab === "gt" && view.gt_overlay) ? view.gt_overlay : view.overlay)?.items || [];
        const ids = new Set(filtered.map((r) => r.id));
        TraceViz.setItems(ids.size ? ovItems.filter((it) => ids.has(it.id)) : ovItems);
      }
      return;
    }
    if (panel === "fields_table") {
      const groups = groupRowsBy(rows, (r) => r.area || "其它");
      const { tabsHtml, active, keys } = renderRegionSubtabs(
        groups, fieldAreaOrder(), fieldAreaLabel, state.traceRegionKey
      );
      state.traceRegionKey = active;
      const filtered = groups[active] || [];
      el.innerHTML = `<p class="hint">${rows.length} 条 · 区块 ${keys.length} · 点击行高亮左侧</p>`
        + tabsHtml + renderByPanel(filtered, emptyHint, { side: paneSide, area: active });
      el.querySelectorAll(".region-subtab").forEach((btn) => {
        btn.onclick = () => {
          state.traceRegionKey = btn.getAttribute("data-region") || "";
          renderTraceDataPane(t, view);
        };
      });
      if (applyOverlay) {
        const ovItems = ((state.traceDataTab === "gt" && view.gt_overlay) ? view.gt_overlay : view.overlay)?.items || [];
        const ids = new Set(filtered.map((r) => r.id));
        TraceViz.setItems(ids.size ? ovItems.filter((it) => ids.has(it.id)) : ovItems);
      }
      return;
    }
    el.innerHTML = `<p class="hint">${rows.length} 条推理 · 点击行高亮并居中左侧对应框</p>`
      + renderByPanel(rows, emptyHint, { side: paneSide });
  }

  const onPred = state.traceDataTab !== "gt";
  fillGroupedPane(predEl, predRows, "无推理结果", onPred, "pred");

  let gtExtra = "";
  if (canAccept) {
    gtExtra = `<button class="warn" id="btn-lock-gt">接纳 pred → 锁定 GT-${esc(gk)}</button>`;
  } else if (gk === "A" || gk === "B") {
    gtExtra = `<p class="hint">GT-${esc(gk)} 为外部标注（LabelMe），不支持用推理结果替代。</p>`;
  }

  const isGtGEditor = view.gt_panel === "vlm_gt_editor" || (panel === "vlm_table" && gk === "G");
  const isTagEditor = view.gt_panel === "tag_gt_editor" || (panel === "tag_table" && gk === "T");
  const isFieldsEditor = view.gt_panel === "fields_gt_editor" || (panel === "fields_table" && gk === "E" && state.traceDataTab === "gt");

  if (isTagEditor) {
    gtEl.innerHTML = `<p class="hint">打标 GT ${view.gt_present ? '<span class="badge pass">已存在</span>' : '<span class="badge miss">未标注</span>'}</p>`
      + renderTagGtEditor(view);
    bindRowSelect(predEl);
    bindRowSelect(gtEl);
    wireTagCheckboxMutex(gtEl);
    gtEl.querySelectorAll(".btn-apply-tag-prefill").forEach((btn) => {
      btn.onclick = (ev) => {
        ev.stopPropagation();
        applyTagPrefillToRow(gtEl, btn.getAttribute("data-gid") || "", btn.getAttribute("data-tags") || "");
        refreshLiveScore(gtEl, view, "T");
      };
    });
    const applyAll = gtEl.querySelector("#btn-apply-all-tag-prefill");
    if (applyAll) {
      applyAll.onclick = () => {
        (view.gt_rows || []).forEach((r) => {
          if (!r.needs_tag || !(r.prefill_tags || []).length) return;
          applyTagPrefillToRow(gtEl, r.gt_crop_id || r.id || "", (r.prefill_tags || []).join(","));
        });
        refreshLiveScore(gtEl, view, "T");
      };
    }
    const saveBtn = gtEl.querySelector("#btn-save-table-tags");
    const doSaveTableTags = async (opts) => {
      const silent = !!(opts && opts.silent);
      const autosave = !!(opts && opts.autosave);
      const items = collectTableTagItems(gtEl);
      const fingerprint = JSON.stringify(items);
      if (autosave && fingerprint === _gtAutosave.lastPayload) return "skipped";
      if (saveBtn) saveBtn.disabled = true;
      try {
        await api(`/api/runs/${t.run_id}/drawings/${encodeURIComponent(t.drawing_id)}/table-tags`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ items, recompute_align: !autosave }),
        });
        _gtAutosave.lastPayload = fingerprint;
        const did = t.drawing_id;
        (state.traceDrawingsAll || []).forEach((d) => {
          if (String(d.drawing_id) === String(did)) {
            d.gt = { ...(d.gt || {}), T: { present: true, count: 1 } };
          }
        });
        if (!silent) {
          showToast("打标 GT 已保存", "ok");
          await loadTrace({ preserveView: true });
          fillTraceDrawingSelect();
        } else {
          fillTraceDrawingSelect();
        }
        return "ok";
      } finally {
        if (saveBtn) saveBtn.disabled = false;
      }
    };
    if (saveBtn) {
      saveBtn.onclick = async () => {
        try {
          await doSaveTableTags({ silent: false, autosave: false });
        } catch (e) {
          alert(e.message || String(e));
        }
      };
    }
    startGtAutosave(`table-tags:${t.run_id}:${t.drawing_id}`, doSaveTableTags);
    wireLiveScoreRefresh(gtEl, view, "T");
    return;
  }

  if (isGtGEditor) {
    const predHint = view.pred_hint
      ? `<p class="hint">${esc(view.pred_hint)}</p>`
      : "";
    // 推理结果区：在 fillGroupedPane 已写入；补说明条数口径
    if (predEl && onPred) {
      const tip = predEl.querySelector(".hint");
      if (tip && view.pred_hint) {
        tip.insertAdjacentHTML("afterend", predHint);
      } else if (view.pred_hint) {
        predEl.insertAdjacentHTML("afterbegin", predHint);
      }
    }
    gtEl.innerHTML = `<p class="hint">GT-G ${view.gt_present ? '<span class="badge pass">已存在</span>' : '<span class="badge miss">未标注</span>'}
      · 对照左侧框选细类</p>` + renderVlmGtEditor(view);
    bindRowSelect(predEl);
    bindRowSelect(gtEl);
    gtEl.querySelectorAll(".btn-apply-prefill").forEach((btn) => {
      btn.onclick = (ev) => {
        ev.stopPropagation();
        const gid = btn.getAttribute("data-gid") || "";
        const val = btn.getAttribute("data-val") || "";
        const sel = gtEl.querySelector(`select.gt-g-subtype[data-gid="${CSS.escape(gid)}"]`);
        if (sel && val) sel.value = val;
      };
    });
    const applyAll = gtEl.querySelector("#btn-apply-all-prefill");
    if (applyAll) {
      applyAll.onclick = () => {
        (view.gt_rows || []).forEach((r) => {
          if (!r.needs_subtype || !r.prefill_tolerance_feature) return;
          const gid = r.gt_ann_id || r.id || "";
          const sel = gtEl.querySelector(`select.gt-g-subtype[data-gid="${CSS.escape(gid)}"]`);
          if (sel) sel.value = r.prefill_tolerance_feature;
        });
      };
    }
    const saveBtn = gtEl.querySelector("#btn-save-gt-g");
    if (saveBtn) {
      saveBtn.onclick = async () => {
        const items = [];
        gtEl.querySelectorAll("select.gt-g-subtype").forEach((sel) => {
          items.push({
            gt_ann_id: sel.getAttribute("data-gid") || "",
            tolerance_feature: sel.value || "",
          });
        });
        // 非形位类也写入空项，便于清掉旧值时由后端仅 patch 出现在 items 的 id
        try {
          saveBtn.disabled = true;
          await api(`/api/runs/${t.run_id}/drawings/${encodeURIComponent(t.drawing_id)}/gt-g`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ items, recompute_align: true }),
          });
          showToast("GT-G 已保存，完整性已重算", "ok");
          await loadTrace({ preserveView: true });
        } catch (e) {
          alert(e.message || String(e));
        } finally {
          saveBtn.disabled = false;
        }
      };
    }
    return;
  }

  if (panel === "ocr_lines" || panel === "fields_table") {
    if (isFieldsEditor) {
      // 真值页：表单增删改；无 GT 时默认预填推理
      if (!onPred) {
        gtEl.innerHTML = `<p class="hint">GT-E ${view.gt_present ? '<span class="badge pass">已存在</span>' : '<span class="badge miss">未标注</span>'}</p>`
          + renderFieldsGtEditor(view);
        wireGtEEditor(gtEl, view);
        wireLiveScoreRefresh(gtEl, view, "E");
        const saveE = gtEl.querySelector("#btn-save-gt-e");
        const doSaveGtE = async (opts) => {
          const silent = !!(opts && opts.silent);
          const autosave = !!(opts && opts.autosave);
          const payload = collectGtEPayloadLegacy(gtEl) || collectGtEPayload(gtEl);
          const fingerprint = JSON.stringify(payload);
          if (autosave && fingerprint === _gtAutosave.lastPayload) return "skipped";
          if (saveE) saveE.disabled = true;
          try {
            await api(`/api/runs/${t.run_id}/drawings/${encodeURIComponent(t.drawing_id)}/gt-e`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ payload, recompute_align: !autosave }),
            });
            _gtAutosave.lastPayload = fingerprint;
            const did = t.drawing_id;
            (state.traceDrawingsAll || []).forEach((d) => {
              if (String(d.drawing_id) === String(did)) {
                d.gt = { ...(d.gt || {}), E: { present: true, count: 1 } };
              }
            });
            if (!silent) {
              showToast("GT-E 已保存", "ok");
              await loadTrace({ preserveView: true });
              fillTraceDrawingSelect();
            } else {
              fillTraceDrawingSelect();
            }
            return "ok";
          } finally {
            if (saveE) saveE.disabled = false;
          }
        };
        if (saveE) {
          saveE.onclick = async () => {
            try {
              await doSaveGtE({ silent: false, autosave: false });
            } catch (e) {
              alert(e.message || String(e));
            }
          };
        }
        startGtAutosave(`gt-e:${t.run_id}:${t.drawing_id}`, doSaveGtE);
        return;
      }
    }
    fillGroupedPane(gtEl, gtRows, "尚无真值", !onPred, "gt");
    const head = `<p class="hint">GT-${esc(gk)} ${view.gt_present ? '<span class="badge pass">已存在</span>' : '<span class="badge miss">未标注</span>'}</p>`;
    gtEl.insertAdjacentHTML("afterbegin", head);
    if (gtExtra) gtEl.insertAdjacentHTML("beforeend", gtExtra);
  } else {
    let gtSourceNote = "";
    if (gk === "F" && view.gt_source_hint === "ocr_regions") {
      gtSourceNote = ` · <span class="muted">来自 OCR 区检（ocr_regions，非 annotation_ocr.json）</span>`;
    }
    gtEl.innerHTML = `<p class="hint">GT-${esc(gk)} ${view.gt_present ? '<span class="badge pass">已存在</span>' : '<span class="badge miss">未标注</span>'}
      · 点击行高亮左侧真值框${gtSourceNote}</p>` + renderByPanel(gtRows, "尚无真值") + gtExtra;
  }

  bindRowSelect(predEl);
  bindRowSelect(gtEl);

  const lockBtn = gtEl.querySelector("#btn-lock-gt");
  if (lockBtn) {
    lockBtn.onclick = async () => {
      try {
        await api(`/api/runs/${t.run_id}/drawings/${encodeURIComponent(t.drawing_id)}/gt-structured`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind: gk }),
        });
        alert(`GT-${gk} 已写入`);
        await loadTrace({ preserveView: true });
      } catch (e) { alert(e.message); }
    };
  }
}

$("btn-viz-fit").onclick = () => TraceViz.fit();

/** 触发浏览器下载二进制（zip）；不用 api() 以免把 zip 当 JSON 解析 */
async function downloadRunExport(runId, kind) {
  const path = kind === "annotation"
    ? `/api/runs/${encodeURIComponent(runId)}/export/annotation.zip`
    : `/api/runs/${encodeURIComponent(runId)}/export/text.zip`;
  const res = await fetch(path);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = (j && j.detail) || detail;
    } catch (_) {
      try { detail = (await res.text()) || detail; } catch (__) { /* ignore */ }
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") || "";
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const fname = (m && m[1]) || `${runId}_${kind === "annotation" ? "annotation" : "text"}_export.zip`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

if ($("btn-export-text")) {
  $("btn-export-text").onclick = async () => {
    const runId = ($("trace-run") && $("trace-run").value) || state.selectedRun;
    if (!runId) return alert("请先选择 Run");
    const btn = $("btn-export-text");
    const prev = btn.textContent;
    btn.disabled = true;
    btn.textContent = "导出中…";
    try {
      await downloadRunExport(runId, "text");
    } catch (e) {
      alert(e.message || String(e));
    } finally {
      btn.disabled = false;
      btn.textContent = prev;
    }
  };
}
if ($("btn-export-ann")) {
  $("btn-export-ann").onclick = async () => {
    const runId = ($("trace-run") && $("trace-run").value) || state.selectedRun;
    if (!runId) return alert("请先选择 Run");
    alert("标注信息推理导出即将支持；请先使用「导出文本区」。");
    // 预留：后端 501；前端接口已接 downloadRunExport(runId, "annotation")
  };
}

const focusFillEl = $("viz-focus-fill");
if (focusFillEl) {
  TraceViz.setFocusFill(focusFillEl.value);
  focusFillEl.onchange = () => TraceViz.setFocusFill(focusFillEl.value);
}
const otherOpacityEl = $("viz-other-opacity");
if (otherOpacityEl) {
  TraceViz.setOtherOpacity(otherOpacityEl.value);
  otherOpacityEl.onchange = () => TraceViz.setOtherOpacity(otherOpacityEl.value);
}

/* Reports */
$("btn-rpt-view").onclick = async () => {
  const id = $("rpt-run").value;
  if (!id) return;
  $("btn-rpt-dl").href = `/api/runs/${id}/report/download`;
  const md = await fetch(`/api/runs/${id}/report`).then((r) => r.text());
  $("rpt-preview").textContent = md;
};

$("btn-cmp").onclick = async () => {
  const baseline_run_id = $("cmp-base").value;
  const candidate_run_id = $("cmp-cand").value;
  if (!baseline_run_id || !candidate_run_id) return alert("选择两次 run");
  try {
    const r = await api("/api/runs/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ baseline_run_id, candidate_run_id }),
    });
    const s = r.summary || {};
    $("cmp-summary").innerHTML =
      `<strong>${esc(r.dataset_id)}</strong>：improved=${s.improved} regressed=${s.regressed} same=${s.same} missing=${s.missing_gt_or_pred}`;
    $("cmp-rows").innerHTML = (r.rows || []).slice(0, 80).map((row) =>
      `<div class="item"><div class="t">${esc(row.drawing_id)} / ${esc(row.rule_id)}</div>
        <div class="m">${esc(row.baseline_pred)}→${esc(row.candidate_pred)} · expect ${esc(row.expected)} · <b>${esc(row.delta)}</b></div></div>`
    ).join("") || "<p class='muted'>无行</p>";
  } catch (e) { alert(e.message); }
};

/* D 量化结果（P0：单 Run） */
const METRICS_AREA_ZH = {
  title_block: "标题栏",
  bom: "明细栏",
  revisions: "变更栏",
  additional_block: "附加栏",
  technical_requirements: "技术要求",
};

/** 语义标签真值可选值（与打标页 TABLE_TAG_OPTIONS 对齐；注记固定技术要求） */
const METRICS_TAG_LABELS_ZH = [
  "标题栏",
  "明细栏",
  "明细续列",
  "变更栏",
  "附加栏",
  "杂质/其它",
];

function metricsTagRulesHtml() {
  return `<ul class="metrics-hint-list">
    <li><b>可标标签：</b>${esc(METRICS_TAG_LABELS_ZH.join("、"))}；注记区域固定为「技术要求」（不可改）。</li>
    <li><b>可同时选：</b>不同大类可以一起选，例如「标题栏 + 明细栏」「标题栏 + 变更栏」。</li>
    <li><b>组内互斥（不能同时选）：</b>
      明细组「明细栏 / 明细续列」二选一；变更一律「变更栏」（空表头也算）。</li>
    <li><b>与「杂质/其它」互斥：</b>选了杂质/其它后，不能再选其它业务标签；选了业务标签则自动取消杂质/其它。</li>
  </ul>`;
}

function metricsPct(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `${Math.round(Number(v) * 1000) / 10}%`;
}

/** 语义「标错」展示：不完全正确（含漏标），避免非研发再区分漏标/错标 */
function metricsTagWrongRate(tMicro) {
  const scored = Number(tMicro.scored_n) || 0;
  const exact = Number(tMicro.exact_n) || 0;
  if (!scored) return null;
  return (scored - exact) / scored;
}

function metricsTagWrongN(tMicro) {
  const scored = Number(tMicro.scored_n) || 0;
  const exact = Number(tMicro.exact_n) || 0;
  return Math.max(0, scored - exact);
}

function metricsMatchBlock(block) {
  if (!block || block.total == null) return "—";
  const n = Number(block.total) || 0;
  if (!n) return "—";
  return `${metricsPct(block.rate)}（${block.match}/${block.total}）`;
}

/** KPI 大字只显示百分比，条数放到副文案，避免卡片越界 */
function metricsMatchPct(block) {
  if (!block || !Number(block.total)) return "—";
  return metricsPct(block.rate);
}

function metricsMatchCounts(block) {
  if (!block || !Number(block.total)) return "";
  return `${block.match}/${block.total}`;
}

/** 文本规则：图×规则 审核判断槽位 KPI（标注轨不返回 audit_slots） */
function metricsAuditSlotsHtml(slots) {
  if (!slots || !slots.slots_n) return "";
  return `
      <div class="metrics-kpi audit-kpi" title="完成图数 × 文本规则数 = 审核判断槽位；每条为送审或跳过">
        <div class="k">审核判断 · 总次数</div>
        <div class="v">${esc(String(slots.slots_n))}</div>
        <div class="s">${esc(String(slots.drawings_n ?? 0))} 张 × ${esc(String(slots.rules_n ?? 0))} 条规则</div>
        <div class="s">送审 ${esc(String(slots.audited_n ?? 0))} · 跳过 ${esc(String(slots.skip_n ?? 0))}${(slots.no_result_n) ? ` · 无结论 ${esc(String(slots.no_result_n))}` : ""}</div>
      </div>
      <div class="metrics-kpi audit-kpi" title="真正给出通过/不通过的次数占总判断次数的比例">
        <div class="k">审核判断 · 实际送审</div>
        <div class="v">${esc(metricsPct(slots.audited_rate))}</div>
        <div class="s">送审 ${esc(String(slots.audited_n ?? 0))}（通过 ${esc(String(slots.pass_n ?? 0))} · 不通过 ${esc(String(slots.fail_n ?? 0))}）</div>
        <div class="s">跳过 ${esc(metricsPct(slots.skip_rate))}（${esc(String(slots.skip_n ?? 0))}）</div>
      </div>`;
}

/** 抽对 / 多抽 / 漏抽 计数的白话展示 */
function metricsCountTriple(tp, fp, fn) {
  return `抽对 ${tp ?? 0} · 多抽 ${fp ?? 0} · 漏抽 ${fn ?? 0}`;
}

async function loadMetricsSummary(opts) {
  const force = !!(opts && opts.force);
  const sel = $("metrics-run");
  const runId = (sel && sel.value) || "";
  const hint = $("metrics-hint");
  if (!runId) {
    if (hint) hint.textContent = "请先选择实验任务";
    return;
  }
  if (!force && state.metricsByRun[runId]) {
    renderMetricsSummary(state.metricsByRun[runId]);
    if (hint) hint.textContent = `已汇总 ${(((state.metricsByRun[runId].coverage) || {}).drawings_total) || 0} 张图`;
    return;
  }
  const seq = (state.metricsLoadSeq = (state.metricsLoadSeq || 0) + 1);
  state.metricsLoading = true;
  if (hint) hint.textContent = "正在汇总…";
  const btn = $("btn-metrics-load");
  if (btn) { btn.disabled = true; btn.textContent = "汇总中…"; }
  const k = $("metrics-kpis");
  const s = $("metrics-sections");
  const d = $("metrics-drawings");
  if (!state.metricsByRun[runId]) {
    if (k) k.innerHTML = "";
    if (s) s.innerHTML = "";
    if (d) d.innerHTML = `<p class="muted">正在汇总本实验结果…</p>`;
  }
  try {
    const data = await api(`/api/runs/${encodeURIComponent(runId)}/metrics/summary`);
    state.metricsByRun[runId] = data;
    if (seq !== state.metricsLoadSeq) return;
    if ((sel && sel.value) !== runId) return;
    renderMetricsSummary(data);
    if (hint) hint.textContent = `已汇总 ${((data.coverage || {}).drawings_total) || 0} 张图`;
  } catch (e) {
    if (seq !== state.metricsLoadSeq) return;
    if (hint) hint.textContent = "汇总失败";
    alert(e.message || String(e));
  } finally {
    if (seq === state.metricsLoadSeq) {
      state.metricsLoading = false;
      if (btn) { btn.disabled = false; btn.textContent = "刷新结果"; }
    }
  }
}

/** 按实验类型切换 D 页顶部流程说明（文本全链路 / 文本真值送审 / 标注真值送审） */
function updateMetricsProcessBanner(auditSource) {
  const processRoot = $("metrics-process");
  const titleEl = processRoot && processRoot.querySelector(".metrics-process-title");
  const flowEl = $("metrics-flow");
  const calloutEl = $("metrics-callout");
  if (!titleEl || !flowEl || !calloutEl) return;
  const src = String(auditSource || "");
  if (src === "gt_ann") {
    titleEl.textContent = "本实验在评什么（只看「审核对不对」）";
    flowEl.innerHTML = `
      <div class="metrics-flow-step">
        <div class="metrics-flow-num">1</div>
        <div class="metrics-flow-body">
          <div class="metrics-flow-name">用人工标注信息送审</div>
          <div class="metrics-flow-desc">把数据集里已标好的标注框、文字识别结果直接交给审核，不跑整图自动解析。</div>
        </div>
      </div>
      <div class="metrics-flow-arrow" aria-hidden="true">→</div>
      <div class="metrics-flow-step">
        <div class="metrics-flow-num">2</div>
        <div class="metrics-flow-body">
          <div class="metrics-flow-name">按标注规则逐条审核</div>
          <div class="metrics-flow-desc">自然语言规则用切图判断；结构化规则用识别结果判断。再和人工写的业务期望比。</div>
        </div>
      </div>
      <div class="metrics-flow-arrow" aria-hidden="true">→</div>
      <div class="metrics-flow-step">
        <div class="metrics-flow-num">3</div>
        <div class="metrics-flow-body">
          <div class="metrics-flow-name">汇总四类结果</div>
          <div class="metrics-flow-desc">缺 / 多 / 该跳过 / 错。只统计已经写过业务期望真值的条目。</div>
        </div>
      </div>`;
    calloutEl.innerHTML = `<strong>请先记住：</strong>本实验<strong>不评</strong>标注信息提取准不准（检测框、文字识别、结构化识别等）；`
      + `只评「审核这一步」稳不稳。没写业务期望真值的条目，不算进下面的比例。`;
    renderMetricsExampleGuide("gt_ann");
    return;
  }
  if (src === "gt_e") {
    titleEl.textContent = "本实验在评什么（只看「审核对不对」）";
    flowEl.innerHTML = `
      <div class="metrics-flow-step">
        <div class="metrics-flow-num">1</div>
        <div class="metrics-flow-body">
          <div class="metrics-flow-name">用字段真值送审</div>
          <div class="metrics-flow-desc">把数据集里已标好的标题栏/明细等字段内容直接交给审核，不跑整图自动解析。</div>
        </div>
      </div>
      <div class="metrics-flow-arrow" aria-hidden="true">→</div>
      <div class="metrics-flow-step">
        <div class="metrics-flow-num">2</div>
        <div class="metrics-flow-body">
          <div class="metrics-flow-name">按文本规则审核</div>
          <div class="metrics-flow-desc">只跑文本区域相关规则，再和人工写的业务期望比。</div>
        </div>
      </div>
      <div class="metrics-flow-arrow" aria-hidden="true">→</div>
      <div class="metrics-flow-step">
        <div class="metrics-flow-num">3</div>
        <div class="metrics-flow-body">
          <div class="metrics-flow-name">汇总四类结果</div>
          <div class="metrics-flow-desc">缺 / 多 / 该跳过 / 错。只统计已经写过业务期望真值的规则。</div>
        </div>
      </div>`;
    calloutEl.innerHTML = `<strong>请先记住：</strong>本实验<strong>不评</strong>版面、标签、字段抽取；只评「审核这一步」稳不稳。`
      + `没写业务期望真值的规则，不算进下面的比例。`;
    renderMetricsExampleGuide("gt_e");
    return;
  }
  titleEl.textContent = "文本信息链路在评什么（先看流程，数字在下面）";
  flowEl.innerHTML = `
    <div class="metrics-flow-step">
      <div class="metrics-flow-num">1</div>
      <div class="metrics-flow-body">
        <div class="metrics-flow-name">版面检测</div>
        <div class="metrics-flow-desc">在图纸上框出表格、注记、绘图区等<strong>粗框</strong>。对照的是「版面真值」。</div>
      </div>
    </div>
    <div class="metrics-flow-arrow" aria-hidden="true">→</div>
    <div class="metrics-flow-step">
      <div class="metrics-flow-num">2</div>
      <div class="metrics-flow-body">
        <div class="metrics-flow-name">语义标签确认</div>
        <div class="metrics-flow-desc">给已框出的文本区域打上业务标签，如标题栏 / 明细栏 / 变更栏 / 附加栏 / 技术要求。对照的是「打标真值」。</div>
      </div>
    </div>
    <div class="metrics-flow-arrow" aria-hidden="true">→</div>
    <div class="metrics-flow-step">
      <div class="metrics-flow-num">3</div>
      <div class="metrics-flow-body">
        <div class="metrics-flow-name">字段结构化</div>
        <div class="metrics-flow-desc">从各文本区域抽出键值、行列内容。对照的是「字段真值」。</div>
      </div>
    </div>
    <div class="metrics-flow-arrow" aria-hidden="true">→</div>
    <div class="metrics-flow-step">
      <div class="metrics-flow-num">4</div>
      <div class="metrics-flow-body">
        <div class="metrics-flow-name">审核对错</div>
        <div class="metrics-flow-desc">规则给出的通过 / 不通过，是否和人工期望一致。对照的是「审核真值」。</div>
      </div>
    </div>`;
  calloutEl.innerHTML = `<strong>容易混淆的一点：</strong>
    「版面检测」和「语义标签确认」<em>不是一回事</em>，也<strong>不是同一套真值</strong>。
    前者看「框有没有框到」（版面真值）；后者看「框上的业务标签对不对」（打标真值）。
    所以「表格漏检率=0」只说明 table 粗框都被检测到了，
    <strong>仍可能</strong>在语义标签里出现「标错」（标签没标对，含漏标）。
    「表格漏检」与「语义标错」不要混着看。`;
  renderMetricsExampleGuide("pipeline");
}

/** 量化页「举例子」说明书：固定假想数；只渲染当前任务相关步骤并默认展开。 */
function renderMetricsExampleGuide(mode) {
  const body = $("metrics-glossary-body");
  if (!body) return;
  const m = String(mode || "pipeline");
  const step = (id, title, html, open) => `
    <details class="metrics-ex-step" data-ex-step="${esc(id)}"${open ? " open" : ""}>
      <summary>${title}</summary>
      <div class="metrics-ex-body">${html}</div>
    </details>`;

  if (m === "gt_ann" || m === "gt_e") {
    const kindZh = m === "gt_ann" ? "标注真值送审" : "字段真值送审";
    body.innerHTML = `
      <p class="metrics-ex-lead">
        先说清楚：下面是一份<strong>假想小实验</strong>，用来讲「这些百分比怎么来的」，
        <strong>不是</strong>你当前选中任务的真实数字。
        设定很简单：数据集 <b>10 张图纸</b>，规则包 <b>10 条规则</b>；
        本实验是「${esc(kindZh)}」，只看审核稳不稳，所以下面只展开审核相关两步。
      </p>
      ${step("oracle", "审核节点四类结果（缺 / 多 / 该跳过 / 错）", `
        <p>10 张图 × 10 条规则 = <b>100</b> 个空位。其中已经写了业务期望真值、能拿来打分的，假设有 <b>40</b> 条
        （没写真值的不算进下面的比例）。</p>
        <p>这 40 条里，系统相对真值的结果假设是：</p>
        <div class="formula">缺 <b>4</b> · 多 <b>3</b> · 该跳过 <b>8</b> · 内容对 <b>20</b> · 内容错 <b>5</b>（加起来 = 40）</div>
        <p><b>分母怎么取：</b>漏审/多审/该跳过用已评全部 <b>40</b>；内容错只用「双方都送审」= 内容对+内容错 = <b>25</b>。</p>
        <div class="formula">缺的比例 = 4 ÷ 40 = <b>10%</b>　·　多的比例 = 3 ÷ 40 = <b>7.5%</b>　·　该跳过 = 8 ÷ 40 = <b>20%</b></div>
        <div class="formula">错的比例 = 5 ÷ (20+5) = 5 ÷ 25 = <b>20%</b></div>
        <p class="muted">40−8=32 仍含漏审/多审；内容错跟它们无关，所以用 25 更贴切。</p>
        <p class="map-to">↓ 请对照下方粉色卡片标题：
          <b>审核节点 · 缺</b>、<b>审核节点 · 多</b>、<b>审核节点 · 该跳过</b>、<b>审核节点 · 错</b></p>
      `, true)}
      ${step("slots", "判断总次数、送审与跳过", `
        <p>判断总次数 = 完成图数 × 规则数。本例 10×10 = <b>100</b>。</p>
        <p>其中真正给出「通过/不通过」的假设 <b>30</b> 次，跳过 <b>70</b> 次。</p>
        <div class="formula">送审率 = 30 ÷ 100 = <b>30%</b>　·　跳过率 = 70 ÷ 100 = <b>70%</b></div>
        <p>跳过很多，不等于审核差——很多规则对某张图本来就不该用。</p>
        <p class="map-to">↓ 请对照：<b>审核判断 · 总次数</b>、<b>审核判断 · 实际送审</b></p>
      `, true)}
    `;
    return;
  }

  body.innerHTML = `
    <p class="metrics-ex-lead">
      先说清楚：下面是一份<strong>假想小实验</strong>，专门讲「下面那些百分比怎么算出来的」，
      <strong>不是</strong>当前任务的真实结果。
      设定：数据集 <b>10 张图纸</b>；规则包 <b>10 条</b>文本规则；
      版面真值粗框一共 <b>50</b> 个；其中表格（table）一共 <b>20</b> 处；
      另外假设有 <b>5</b> 张图写了字段真值（剩下 5 张不参与字段打分）。
      当前是全链路实验，所以 ①～④′ 都会展开；每一步末尾会写清对应哪张卡片。
    </p>
    ${step("layout", "① 版面检测 · 查全率 / 查准率 / 表格漏检率", `
      <p><b>在评什么：</b>粗框有没有框到（对照「版面真值」），
      不管业务标签（标题/明细/变更/附加）叫什么。</p>
      <p>把 50 个真值粗框想成「该找到的东西」：系统找对了 <b>48</b> 个，漏了 <b>2</b> 个；
      另外还多框了 <b>3</b> 个不该有的框。</p>
      <div class="formula">查全率 = 找对的 ÷ (找对的 + 漏掉的) = 48 ÷ (48+2) = <b>96%</b></div>
      <div class="formula">查准率 = 找对的 ÷ (找对的 + 多框的) = 48 ÷ (48+3) ≈ <b>94.1%</b></div>
      <p>再单独看「表格」粗框：真值 table 共 <b>20</b> 处，假设漏了 <b>1</b> 处：</p>
      <div class="formula">表格漏检率 = 1 ÷ 20 = <b>5%</b></div>
      <p>表格漏检 = 0，只说明 table <em>框都框到了</em>，不代表上面的业务标签标对了。</p>
      <p class="map-to">↓ 请对照绿色卡片：
        <b>版面检测 · 查全率</b>、<b>版面检测 · 查准率</b>、<b>版面检测 · 表格漏检率</b></p>
    `, true)}
    ${step("tags", "② 语义标签确认 · 完全正确 / 完全没选对 / 少选或多选", `
      <p><b>在评什么：</b>框上的业务标签选对没有（对照「打标真值」）。</p>
      <p>假设拿上面这 <b>20</b> 个 table 裁片来评语义：完全正确 <b>16</b>、完全没选对 <b>2</b>、少选或多选 <b>2</b>。</p>
      <div class="formula">完全正确 = 16 ÷ 20 = <b>80%</b></div>
      <div class="formula">完全没选对 = 2 ÷ 20 = <b>10%</b>　·　少选或多选 = 2 ÷ 20 = <b>10%</b></div>
      <p>例子：真值是「变更栏 + 标题栏」，推理标了「变更栏 + 标题栏 + 明细栏」
      → 多标了明细栏，算「少选或多选」。</p>
      <p class="map-to">↓ 请对照黄色卡片：
        <b>语义标签确认 · 完全正确</b>、<b>语义标签 · 完全没选对</b>、<b>语义标签 · 少选或多选</b></p>
    `, true)}
    ${step("fields", "③ 字段结构化 · 行 F1 / Precision / Recall（附格·表头）", `
      <p><b>在评什么：</b>抽出来的字段内容和「字段真值」比一比。没写字段真值的图<strong>不参与打分</strong>。</p>
      <p><b>怎样才算「抽对」一条（和系统真实口径一致）：</b></p>
      <ul>
        <li><b>标题栏 / 附加栏</b>：按<strong>键值对</strong>比。字段名和取值都对上 → 算抽对；
          对不上的分别记成多抽或漏抽。若能配对但名字/取值有差，会记成「错检」，
          在 P/R 里相当于多记 1 次多抽 + 1 次漏抽。</li>
        <li><b>明细栏 / 变更栏</b>：按<strong>整行</strong>比。整行内容与真值完全相同 → 算抽对；
          另有<strong>格子级</strong>与<strong>表头列名</strong>指标（与正文行分离，不计入行 F1）。</li>
        <li><b>技术要求</b>：按整句文字是否一致来比（无格子级）。</li>
      </ul>
      <p>假设 5 张有真值的图，跨图加总：抽对 <b>80</b>、多抽 <b>10</b>、漏抽 <b>20</b>。</p>
      <div class="formula">Precision（行） = 80 ÷ (80+10) ≈ <b>88.9%</b></div>
      <div class="formula">Recall（行） = 80 ÷ (80+20) = <b>80%</b></div>
      <div class="formula">F1（行） = 2 × P × R ÷ (P + R) ≈ <b>84.2%</b></div>
      <p>指标为<strong>整体合计</strong>（跨图累加 micro），下方还有五区 KPI 卡（标题/明细/变更/附加/技术要求）。</p>
      <p class="map-to">↓ 请对照蓝色卡片：
        <b>结构化 · F1</b>、<b>结构化 · Precision</b>、<b>结构化 · Recall</b>，以及五区小卡</p>
    `, true)}
    ${step("audit", "④ 审核结论对不对 · 文本规则命中与判断总次数", `
      <p><b>在评什么：</b>系统说「通过/不通过」，跟人工期望是否一致。
      这里的命中率分母，一般是<strong>真正送审</strong>的那些条；「跳过」类型不进对错分母。</p>
      <p>判断总次数 = 10 图 × 10 规则 = <b>100</b>。
      假设真正送审 <b>30</b>、跳过 <b>70</b>；送审里跟真值一致 <b>27</b>、不一致 <b>3</b>。</p>
      <div class="formula">文本规则命中率 = 27 ÷ 30 = <b>90%</b>（卡片上常写成 90%（27/30））</div>
      <div class="formula">送审 30 · 跳过 70（跳过很多 ≠ 审核差）</div>
      <p class="map-to">↓ 请对照：
        <b>审核对错 · 文本规则</b>（命中率）、
        <b>审核判断 · 总次数</b>（如 100）、
        <b>审核判断 · 实际送审</b>（送审占比）</p>
    `, true)}
    ${step("oracle", "④′ 链路审核结论细分（漏审 / 多审 / 该跳过 / 内容对错）", `
      <p><b>在评什么：</b>整条链路跑完后的审核结论，对照「审核真值 GT-C」。
      跳过也单独算一类。这里<strong>含上游误差</strong>（版面/标签/字段错了也可能导致漏审或多审），
      不是审核模块单独的分。</p>
      <p>假设已写真值、能参评的有 <b>40</b> 条：漏审 <b>4</b>、多审 <b>3</b>、该跳过 <b>8</b>、内容对 <b>20</b>、内容错 <b>5</b>。</p>
      <p><b>分母怎么取：</b></p>
      <ul>
        <li><b>漏审 / 多审 / 该跳过</b>：分母用「已评全部 <b>40</b> 条」（含该跳过），看各类在整盘里占多少。</li>
        <li><b>内容错</b>：只发生在「双方都给出通过/不通过」时，分母用内容对+内容错 =
          20+5 = <b>25</b>（不含该跳过，也不含漏审/多审）。</li>
      </ul>
      <div class="formula">漏审率 = 4 ÷ 40 = <b>10%</b>　·　多审率 = 3 ÷ 40 = <b>7.5%</b>　·　该跳过 = 8 ÷ 40 = <b>20%</b></div>
      <div class="formula">内容错比例 = 5 ÷ (20+5) = 5 ÷ 25 = <b>20%</b>（内容对 20 条）</div>
      <p class="muted">说明：40−8=<b>32</b> 是「去掉双方都跳过」后的条数，里面还含漏审、多审；
        内容错只跟「双方都送审」有关，所以用 <b>25</b> 比用 32 更贴切。页面粉色卡片已按此口径。</p>
      <p class="map-to">↓ 请对照粉色卡片（有 GT-C 时出现）：
        <b>链路审核 · 漏审</b>、<b>链路审核 · 多审</b>、<b>链路审核 · 该跳过</b>、<b>链路审核 · 内容错</b></p>
    `, true)}
  `;
}

function renderMetricsSummary(data) {
  const cov = data.coverage || {};
  const gtA = data.gt_a || {};
  const gtT = data.gt_t || {};
  const gtE = data.gt_e || {};
  const gtC = data.gt_c || {};
  const aMicro = gtA.micro || {};
  const aTable = gtA.table || {};
  const tMicro = gtT.micro || {};
  const eMicro = gtE.micro || {};
  const eCell = eMicro.cell || {};
  const aWith = (cov.gt_a || {}).with_gt ?? 0;
  const aWithout = (cov.gt_a || {}).without_gt ?? 0;
  const tWith = (cov.gt_t || {}).with_gt ?? 0;
  const tWithout = (cov.gt_t || {}).without_gt ?? 0;
  const eWith = (cov.gt_e || {}).with_gt ?? 0;
  const eWithout = (cov.gt_e || {}).without_gt ?? 0;
  const cWith = (cov.gt_c || {}).with_gt ?? 0;
  const cWithout = (cov.gt_c || {}).without_gt ?? 0;
  const timing = data.timing || {};
  const oracle = data.gt_c_oracle;
  const isOracleRun = String(data.audit_source || "") === "gt_e"
    || String(data.audit_source || "") === "gt_ann";
  const isAnnOracle = String(data.audit_source || "") === "gt_ann";
  updateMetricsProcessBanner(data.audit_source);

  const kpis = $("metrics-kpis");
  if (kpis) {
    const cTextCounts = metricsMatchCounts(gtC.text);
    const cAnnBlock = metricsMatchBlock(gtC.annotation);
    const runSec = timing.run_total_sec;
    const runSecText = runSec == null ? "—" : (
      runSec >= 3600
        ? `${Math.floor(runSec / 3600)} 小时 ${Math.round((runSec % 3600) / 60)} 分`
        : runSec >= 60
          ? `${Math.floor(runSec / 60)} 分 ${Math.round(runSec % 60)} 秒`
          : `${Math.round(runSec * 10) / 10} 秒`
    );
    kpis.innerHTML = `
      <div class="metrics-kpi timing-kpi" title="本实验从开始到结束的墙钟时间">
        <div class="k">全流程耗时</div>
        <div class="v">${esc(runSecText)}</div>
        <div class="s">${esc(timing.mode_zh || "耗时条件未知")}</div>
        <div class="s">${runSec != null ? `墙钟 ${esc(String(runSec))} 秒` : "跑完后才有总耗时"}</div>
      </div>`
      + (isOracleRun && oracle ? `
      <div class="metrics-kpi oracle-kpi" title="该有 PASS/FAIL，输出却没有或变成 SKIP">
        <div class="k">审核节点 · 缺</div>
        <div class="v">${esc(String(oracle.missing_n ?? 0))}</div>
        <div class="s">${esc(metricsPct(oracle.missing_rate))} · 已评 ${esc(String(oracle.scored_n ?? 0))} 条</div>
        <div class="s">该审却跳过</div>
      </div>
      <div class="metrics-kpi oracle-kpi" title="该 SKIP，却给出了 PASS/FAIL">
        <div class="k">审核节点 · 多</div>
        <div class="v">${esc(String(oracle.extra_n ?? 0))}</div>
        <div class="s">${esc(metricsPct(oracle.extra_rate))}</div>
        <div class="s">该跳却送审</div>
      </div>
      <div class="metrics-kpi oracle-kpi" title="双方都是 SKIP">
        <div class="k">审核节点 · 该跳过</div>
        <div class="v">${esc(String(oracle.skip_ok_n ?? 0))}</div>
        <div class="s">${esc(metricsPct(oracle.skip_ok_rate))}</div>
        <div class="s">双方均为跳过</div>
      </div>
      <div class="metrics-kpi oracle-kpi" title="审核给出了通过/不通过，但与业务期望真值不同；比例分母=双方都送审">
        <div class="k">审核节点 · 错</div>
        <div class="v">${esc(String(oracle.content_wrong_n ?? 0))}</div>
        <div class="s">对了 ${esc(String(oracle.content_ok_n ?? 0))} · ${esc(metricsPct(oracle.content_wrong_rate))}（分母=双方都送审）</div>
        <div class="s">${isAnnOracle || isOracleRun ? "审核结论与业务期望不同" : "双方都送审，结论不一致"}</div>
      </div>` + metricsAuditSlotsHtml(data.audit_slots) : "")
      + (isOracleRun ? "" : `
      <div class="metrics-kpi layout-kpi" title="对照版面真值：该检出的框有多少被检到">
        <div class="k">版面检测 · 查全率</div>
        <div class="v">${esc(metricsPct(aMicro.recall))}</div>
        <div class="s">抽对 ${esc(String(aMicro.tp ?? 0))} · 漏检 ${esc(String(aMicro.fn ?? 0))}</div>
        <div class="s">已有真值：${esc(String(aWith))} 张图</div>
      </div>
      <div class="metrics-kpi layout-kpi" title="查准率 = 抽对 ÷ (抽对 + 多检)，标准口径">
        <div class="k">版面检测 · 查准率</div>
        <div class="v">${esc(metricsPct(aMicro.precision))}</div>
        <div class="s">抽对 ${esc(String(aMicro.tp ?? 0))} · 多检 ${esc(String(aMicro.fp ?? 0))}</div>
        <div class="s">= 抽对 ÷ (抽对+多检) · 已有真值：${esc(String(aWith))} 张图</div>
      </div>
      <div class="metrics-kpi layout-kpi" title="真值里的 table 粗框有多少没被检出（属于版面检测，不是语义标签）">
        <div class="k">版面检测 · 表格漏检率</div>
        <div class="v">${esc(metricsPct(aTable.miss_rate))}</div>
        <div class="s">漏检 ${esc(String(aTable.fn ?? 0))} / 真值 table ${esc(String(aTable.gt_n ?? 0))} 处</div>
        <div class="s">≠ 语义标错（真值不同）</div>
      </div>
      <div class="metrics-kpi tags-kpi" title="文本区域业务标签是否与打标真值完全一致">
        <div class="k">语义标签确认 · 完全正确</div>
        <div class="v">${esc(metricsPct(tMicro.exact_rate))}</div>
        <div class="s">对了 ${esc(String(tMicro.exact_n ?? 0))} / 共评 ${esc(String(tMicro.scored_n ?? 0))} 处</div>
        <div class="s">已有真值：${esc(String(tWith))} 张图</div>
      </div>
      <div class="metrics-kpi tags-kpi" title="细标签与真值完全没有交集（含没标出来）">
        <div class="k">语义标签 · 完全没选对</div>
        <div class="v">${esc(metricsPct(tMicro.none_correct_rate))}</div>
        <div class="s">${esc(String(tMicro.none_correct_n ?? 0))} / 共评 ${esc(String(tMicro.scored_n ?? 0))} 处</div>
        <div class="s">一个真值标签都没对上</div>
      </div>
      <div class="metrics-kpi tags-kpi" title="有对上的标签，但仍少选或多选">
        <div class="k">语义标签 · 少选或多选</div>
        <div class="v">${esc(metricsPct(tMicro.partial_rate))}</div>
        <div class="s">${esc(String(tMicro.partial_n ?? 0))} / 共评 ${esc(String(tMicro.scored_n ?? 0))} 处</div>
        <div class="s">部分对，但漏了或多了</div>
      </div>
      <div class="metrics-kpi fields-kpi" title="字段/行级 micro F1（全链路 pred vs GT-E）；下方为格子级">
        <div class="k">结构化 · F1</div>
        <div class="v">${esc(metricsPct(eMicro.f1))}</div>
        <div class="s">行 P ${esc(metricsPct(eMicro.precision))} · R ${esc(metricsPct(eMicro.recall))} · TP ${esc(String(eMicro.tp ?? 0))}</div>
        ${(() => {
          const c = eMicro.cell || {};
          const has = (Number(c.tp) || 0) + (Number(c.fp) || 0) + (Number(c.fn) || 0) > 0 || c.precision != null;
          return has
            ? `<div class="s nc-cell-line">格 F1 ${esc(metricsPct(c.f1))} · P ${esc(metricsPct(c.precision))} · R ${esc(metricsPct(c.recall))}</div>`
            : `<div class="s nc-cell-line muted">格 —</div>`;
        })()}
        <div class="s">已有真值：${esc(String(eWith))} 张图 · 全链路</div>
      </div>
      <div class="metrics-kpi fields-kpi" title="字段/行级 micro Precision">
        <div class="k">结构化 · Precision</div>
        <div class="v">${esc(metricsPct(eMicro.precision))}</div>
        <div class="s">行 TP ${esc(String(eMicro.tp ?? 0))} / Pred ${esc(String((Number(eMicro.tp) || 0) + (Number(eMicro.fp) || 0)))}</div>
        <div class="s">已有真值：${esc(String(eWith))} 张图</div>
      </div>
      <div class="metrics-kpi fields-kpi" title="字段/行级 micro Recall">
        <div class="k">结构化 · Recall</div>
        <div class="v">${esc(metricsPct(eMicro.recall))}</div>
        <div class="s">行 TP ${esc(String(eMicro.tp ?? 0))} / GT ${esc(String((Number(eMicro.tp) || 0) + (Number(eMicro.fn) || 0)))}</div>
        <div class="s">已有真值：${esc(String(eWith))} 张图</div>
      </div>
      <div class="metrics-kpi audit-kpi" title="双方都送审时 PASS/FAIL 是否与 GT-C 一致（旧口径主指标）">
        <div class="k">审核对错 · 文本规则</div>
        <div class="v">${esc(metricsMatchPct(gtC.text))}</div>
        <div class="s">${cTextCounts ? `对了 ${esc(cTextCounts)}` : "暂无送审条目"} · 标注类 ${esc(cAnnBlock)}</div>
        <div class="s">已有真值：${esc(String(cWith))} 张图</div>
      </div>`
      + metricsAuditSlotsHtml(data.audit_slots)
      + (oracle ? `
      <div class="metrics-kpi audit-kpi" title="GT-C 该审（PASS/FAIL），链路却 SKIP 或无结论；含上游误差">
        <div class="k">链路审核 · 漏审</div>
        <div class="v">${esc(String(oracle.missing_n ?? 0))}</div>
        <div class="s">${esc(metricsPct(oracle.missing_rate))} · 已评 ${esc(String(oracle.scored_n ?? 0))} 条</div>
        <div class="s">该审却跳过</div>
      </div>
      <div class="metrics-kpi audit-kpi" title="GT-C 该跳过，链路却给出 PASS/FAIL；含上游误差">
        <div class="k">链路审核 · 多审</div>
        <div class="v">${esc(String(oracle.extra_n ?? 0))}</div>
        <div class="s">${esc(metricsPct(oracle.extra_rate))}</div>
        <div class="s">该跳却送审</div>
      </div>
      <div class="metrics-kpi audit-kpi" title="双方都是 SKIP">
        <div class="k">链路审核 · 该跳过</div>
        <div class="v">${esc(String(oracle.skip_ok_n ?? 0))}</div>
        <div class="s">${esc(metricsPct(oracle.skip_ok_rate))}</div>
        <div class="s">双方均为跳过</div>
      </div>
      <div class="metrics-kpi audit-kpi" title="双方都送审但 PASS/FAIL 不一致；比例分母=双方都送审条数；含上游误差">
        <div class="k">链路审核 · 内容错</div>
        <div class="v">${esc(String(oracle.content_wrong_n ?? 0))}</div>
        <div class="s">对了 ${esc(String(oracle.content_ok_n ?? 0))} · ${esc(metricsPct(oracle.content_wrong_rate))}（分母=双方都送审）</div>
        <div class="s">双方都送审，结论不一致</div>
      </div>` : "")
      )
      + `
      <div class="metrics-kpi muted-kpi">
        <div class="k">本批图纸</div>
        <div class="v">${esc(String(cov.drawings_total ?? 0))} 张</div>
        <div class="s">跑失败 ${esc(String(cov.drawings_failed ?? 0))} 张`
        + (isOracleRun
          ? (isAnnOracle
            ? ` · 无标注全量包跳过 ${esc(String(cov.drawings_skipped ?? 0))} 张`
            : ` · 无 GT-E 跳过 ${esc(String(cov.drawings_skipped ?? 0))} 张`)
          : "")
        + `</div>
        <div class="s">${isAnnOracle
          ? `还没写业务期望真值：${esc(String(cWithout))} 张（本实验不评标注信息提取）`
          : (isOracleRun
            ? `还没写业务期望真值：${esc(String(cWithout))} 张（本实验不评版面/标签/字段）`
            : `暂无真值（版面/标签/字段/审核）：${esc(String(aWithout))}/${esc(String(tWithout))}/${esc(String(eWithout))}/${esc(String(cWithout))}`)}</div>
      </div>`;
  }

  const sections = $("metrics-sections");
  if (sections) {
    const areaOrder = ["title_block", "bom", "revisions", "additional_block", "technical_requirements"];
    const areaKpis = areaOrder.map((k) => {
      const b = ((gtE.by_area || {})[k]) || {};
      const tp = Number(b.tp != null ? b.tp : (b.micro && b.micro.tp)) || 0;
      const fp = Number(b.fp != null ? b.fp : (b.micro && b.micro.fp)) || 0;
      const fn = Number(b.fn != null ? b.fn : (b.micro && b.micro.fn)) || 0;
      const f1 = b.f1 != null ? b.f1 : (b.micro && b.micro.f1);
      const prec = b.precision != null ? b.precision : (b.micro && b.micro.precision);
      const rec = b.recall != null ? b.recall : (b.micro && b.micro.recall);
      const has = tp + fp + fn > 0 || prec != null || rec != null;
      const cell = b.cell || {};
      const cTp = Number(cell.tp) || 0;
      const cFp = Number(cell.fp) || 0;
      const cFn = Number(cell.fn) || 0;
      const hasCell = k !== "technical_requirements"
        && (cTp + cFp + cFn > 0 || cell.precision != null || cell.recall != null);
      const cellLine = hasCell
        ? `<div class="s nc-cell-line">格 F1 ${esc(metricsPct(cell.f1))} · P ${esc(metricsPct(cell.precision))} · R ${esc(metricsPct(cell.recall))} · TP ${cTp}</div>`
        : (k === "technical_requirements" ? "" : `<div class="s nc-cell-line muted">格 —</div>`);
      let headerLine = "";
      if (k === "bom" || k === "revisions") {
        const hdr = b.header || {};
        const hTp = Number(hdr.tp) || 0;
        const hFp = Number(hdr.fp) || 0;
        const hFn = Number(hdr.fn) || 0;
        const hasHdr = hTp + hFp + hFn > 0 || hdr.precision != null || hdr.recall != null;
        headerLine = hasHdr
          ? `<div class="s nc-header-line">表头 F1 ${esc(metricsPct(hdr.f1))} · P ${esc(metricsPct(hdr.precision))} · R ${esc(metricsPct(hdr.recall))} · TP ${hTp}</div>`
          : `<div class="s nc-header-line muted">表头 —</div>`;
      }
      return `<div class="metrics-kpi fields-kpi nc-area-kpi" title="${esc(METRICS_AREA_ZH[k] || k)} 正文行/字段级；下方格/表头">
          <div class="k">${esc(METRICS_AREA_ZH[k] || k)}</div>
          <div class="v">${has ? `F1 ${esc(metricsPct(f1))}` : "—"}</div>
          <div class="s">${has ? `行 P ${esc(metricsPct(prec))} · R ${esc(metricsPct(rec))} · TP ${tp}` : "本批无该区域"}</div>
          ${cellLine}
          ${headerLine}
        </div>`;
    }).join("");

    if (isOracleRun) {
      sections.innerHTML = `
      <div class="metrics-block oracle-block">
        <h3>${isAnnOracle ? "审核稳不稳（标注真值送审）" : "审核稳不稳（文本真值送审）"}</h3>
        <ul class="metrics-hint-list">
          <li>${isAnnOracle
            ? "本次把<strong>人工标好的标注信息</strong>直接送给审核：自然语言规则用切图，结构化规则用识别结果。"
            : "本次把<strong>人工标好的字段内容</strong>直接送给审核，用来单独看审核稳不稳。"}</li>
          <li>下面比例只算<strong>已经写过业务期望真值</strong>的条目。重跑不会改掉已保存的期望。</li>
          <li><b>缺</b>＝该审却跳过；<b>多</b>＝该跳却去审；<b>该跳过</b>＝两边都跳；<b>错</b>＝审核结论与业务期望真值不同（两边都审了，通过/不通过对不上）。</li>
          <li>${isAnnOracle
            ? "本实验<strong>不跑</strong>标注信息提取（检测、文字识别、结构化识别等），所以也不展示那些分数。"
            : "本实验<strong>不跑</strong>版面框选、语义打标、字段抽取，所以也不展示那些分数。"}</li>
        </ul>
        <div class="metrics-stat-row">
          <span>已评：<b>${esc(String((oracle && oracle.scored_n) || 0))}</b> 条</span>
          <span>缺：<b>${esc(String((oracle && oracle.missing_n) || 0))}</b></span>
          <span>多：<b>${esc(String((oracle && oracle.extra_n) || 0))}</b></span>
          <span>该跳过：<b>${esc(String((oracle && oracle.skip_ok_n) || 0))}</b></span>
          <span>错：<b>${esc(String((oracle && oracle.content_wrong_n) || 0))}</b></span>
        </div>
      </div>
      <div class="metrics-block">
        <h3>审核结论对不对（辅助参考）</h3>
        <ul class="metrics-hint-list">
          <li>看系统「通过 / 不通过」是否和人工期望一致。</li>
          <li>真值送审请以上方「缺 / 多 / 该跳过 / 错」为主；本块只作补充。</li>
        </ul>
        <div class="metrics-stat-row">
          <span>${isAnnOracle ? "标注类规则" : "文本规则"}：<b>${esc(metricsMatchBlock(isAnnOracle ? gtC.annotation : gtC.text))}</b></span>
          ${isAnnOracle ? "" : `<span>标注类规则：<b>${esc(metricsMatchBlock(gtC.annotation))}</b></span>`}
        </div>
      </div>`;
    } else {
    sections.innerHTML = `
      <div class="metrics-block">
        <h3>① 版面检测准不准</h3>
        <ul class="metrics-hint-list">
          <li>对照<strong>版面真值</strong>，看 table / note / 绘图区等粗框有没有框对。</li>
          <li>查准率 = 抽对 ÷ (抽对 + 多检)；查全率 = 抽对 ÷ (抽对 + 漏检)。</li>
          <li>「表格漏检」只统计真值里的 table 框。</li>
          <li>与第②步语义标签<strong>不是同一套真值</strong>。</li>
        </ul>
        <div class="metrics-stat-row">
          <span>查全率：<b>${esc(metricsPct(aMicro.recall))}</b></span>
          <span>查准率：<b>${esc(metricsPct(aMicro.precision))}</b></span>
          <span>表格漏检率：<b>${esc(metricsPct(aTable.miss_rate))}</b>（${esc(String(aTable.fn ?? 0))}/${esc(String(aTable.gt_n ?? 0))}）</span>
        </div>
        <div class="metrics-stat-row muted">
          <span>${esc(metricsCountTriple(aMicro.tp, aMicro.fp, aMicro.fn))}（此处「多抽」=多检、「漏抽」=漏检）</span>
        </div>
      </div>
      <div class="metrics-block">
        <h3>② 语义标签确认准不准</h3>
        <ul class="metrics-hint-list">
          <li>对照<strong>打标真值</strong>，看业务标签有没有标对。</li>
          <li>版面「表格漏检=0」只说明 table <em>粗框被检测到了</em>；语义「标错」是标签不完全一致（含漏标、标成别类）。框在了 ≠ 标签对了。</li>
          <li><b>完全正确</b> / <b>完全没选对</b> / <b>少选或多选</b> 三者互斥，合计为共评处数。</li>
        </ul>
        <div class="metrics-tag-rules">
          <div class="metrics-tag-rules-title">当前语义真值标签</div>
          ${metricsTagRulesHtml()}
        </div>
        <div class="metrics-stat-row">
          <span>完全正确：<b>${esc(metricsPct(tMicro.exact_rate))}</b>（${esc(String(tMicro.exact_n ?? 0))}/${esc(String(tMicro.scored_n ?? 0))}）</span>
          <span>完全没选对：<b>${esc(metricsPct(tMicro.none_correct_rate))}</b>（${esc(String(tMicro.none_correct_n ?? 0))}）</span>
          <span>少选或多选：<b>${esc(metricsPct(tMicro.partial_rate))}</b>（${esc(String(tMicro.partial_n ?? 0))}）</span>
        </div>
        <div class="metrics-stat-row muted">
          <span>参考（粗类口径，可重叠）：漏标 ${esc(metricsPct(tMicro.miss_rate))}（${esc(String(tMicro.miss_n ?? 0))}）· 错标 ${esc(metricsPct(tMicro.wrong_rate))}（${esc(String(tMicro.wrong_n ?? 0))}）</span>
        </div>
      </div>
      <div class="metrics-block">
        <h3>③ 字段结构化准不准</h3>
        <ul class="metrics-hint-list">
          <li>对照<strong>字段真值 GT-E</strong>：行/字段级为主，附格子级与明细·变更表头（与单节点校验同口径）。</li>
          <li>本页为<strong>全链路 pred</strong>（含上游误差）；单节点校验多为 GT-A 切片 oracle，数值勿直接混比。</li>
          <li>没有字段真值的图不参与打分。</li>
        </ul>
        <div class="metrics-stat-row">
          <span>行 F1：<b>${esc(metricsPct(eMicro.f1))}</b></span>
          <span>行 P：<b>${esc(metricsPct(eMicro.precision))}</b></span>
          <span>行 R：<b>${esc(metricsPct(eMicro.recall))}</b></span>
          <span>格 F1：<b>${esc(metricsPct(eCell.f1))}</b></span>
        </div>
        <div class="metrics-stat-row muted">
          <span>${esc(metricsCountTriple(eMicro.tp, eMicro.fp, eMicro.fn))}（行级）</span>
        </div>
        <div class="metrics-kpis nc-area-kpis" style="margin-top:.75rem">${areaKpis}</div>
      </div>
      ${(oracle) ? `<div class="metrics-block audit-pipeline-block">
        <h3>④′ 链路审核结论细分（推理 vs GT-C）</h3>
        <ul class="metrics-hint-list">
          <li>对照<strong>审核真值 GT-C</strong>，看消费推理解析后的审核结论：漏审 / 多审 / 该跳过 / 内容对错。</li>
          <li>与下方「审核对错」不同：这里把 <strong>SKIP</strong> 也纳入分类；未标 GT-C 的规则不计分母。</li>
          <li><strong>含上游误差</strong>（版面/标签/字段错也可能导致漏审或多审），不是审核模块单独的分。评审核节点请看真值送审 Run。</li>
        </ul>
        <div class="metrics-stat-row">
          <span>已评：<b>${esc(String(oracle.scored_n || 0))}</b> 条</span>
          <span>漏审：<b>${esc(String(oracle.missing_n || 0))}</b>（${esc(metricsPct(oracle.missing_rate))}）</span>
          <span>多审：<b>${esc(String(oracle.extra_n || 0))}</b>（${esc(metricsPct(oracle.extra_rate))}）</span>
          <span>该跳过：<b>${esc(String(oracle.skip_ok_n || 0))}</b></span>
          <span>内容对：<b>${esc(String(oracle.content_ok_n || 0))}</b></span>
          <span>内容错：<b>${esc(String(oracle.content_wrong_n || 0))}</b></span>
        </div>
      </div>` : ""}
      <div class="metrics-block">
        <h3>④ 审核结论对不对</h3>
        <ul class="metrics-hint-list">
          <li>对照<strong>审核真值</strong>，看系统「通过 / 不通过」是否和人工标注一致。</li>
          <li>只统计已写审核真值、且实际送审过的条目。含上游解析误差，不是审核模块单独的分。漏审/多审见上方「④′」。</li>
          <li>上方「审核判断 · 总次数」= 完成图数 × 文本规则数；其中多数可能是跳过，未真正送审。</li>
        </ul>
        <div class="metrics-stat-row">
          <span>文本规则：<b>${esc(metricsMatchBlock(gtC.text))}</b></span>
          <span>标注类规则：<b>${esc(metricsMatchBlock(gtC.annotation))}</b></span>
        </div>
        ${data.audit_slots && data.audit_slots.slots_n ? `<div class="metrics-stat-row">
          <span>判断总次数：<b>${esc(String(data.audit_slots.slots_n))}</b>（${esc(String(data.audit_slots.drawings_n))}×${esc(String(data.audit_slots.rules_n))}）</span>
          <span>送审：<b>${esc(String(data.audit_slots.audited_n ?? 0))}</b></span>
          <span>跳过：<b>${esc(String(data.audit_slots.skip_n ?? 0))}</b></span>
        </div>` : ""}
      </div>`;
    }
  }

  const drawEl = $("metrics-drawings");
  if (!drawEl) return;
  const rows = data.drawings || [];
  if (!rows.length) {
    drawEl.innerHTML = `<p class="muted">本任务还没有图纸</p>`;
    return;
  }
  if (isOracleRun) {
    const body = rows.map((d) => {
      const c = d.gt_c || {};
      const cText = (c.text && c.text.total) ? metricsMatchBlock(c.text) : "—";
      const cAnn = (c.annotation && c.annotation.total) ? metricsMatchBlock(c.annotation) : "—";
      const cCell = c.has_gt
        ? (isAnnOracle
          ? `标注 ${esc(cAnn)}`
          : `文本 ${esc(cText)}${(c.annotation && c.annotation.total) ? ` · 标注 ${esc(cAnn)}` : ""}`)
        : `<span class="metrics-excl">还没写业务期望</span>`;
      const err = d.error ? ` <span class="bad">${esc(d.error)}</span>` : "";
      const stZh = ({ DONE: "完成", FAILED: "失败", RUNNING: "进行中", PENDING: "等待中", SKIPPED: "跳过" })[String(d.status || "").toUpperCase()]
        || (d.status || "—");
      return `<tr>
        <td><code>${esc(d.drawing_id)}</code>${err}</td>
        <td>${esc(stZh)}</td>
        <td>${c.has_gt ? "已标" : "未标"}</td>
        <td>${cCell}</td>
        <td><button type="button" class="ghost sm metrics-jump" data-drawing="${esc(d.drawing_id)}">查看详情</button></td>
      </tr>`;
    }).join("");
    drawEl.innerHTML = `<table class="metrics-table metrics-drawings-table">
      <thead><tr>
        <th>图纸</th>
        <th>状态</th>
        <th>业务期望真值</th>
        <th>审核对错（参考）</th>
        <th></th>
      </tr></thead>
      <tbody>${body}</tbody>
    </table>`;
    drawEl.querySelectorAll(".metrics-jump").forEach((btn) => {
      btn.onclick = () => openTraceFromMetrics(data.run_id, btn.getAttribute("data-drawing") || "");
    });
    return;
  }
  const body = rows.map((d) => {
    const a = d.gt_a || {};
    const t = d.gt_t || {};
    const e = d.gt_e || {};
    const c = d.gt_c || {};
    const aCell = a.has_gt
      ? `查全 ${metricsPct(a.recall)} · 表格漏检 ${metricsPct(a.table_miss_rate)}`
      : `<span class="metrics-excl">暂无真值</span>`;
    const tCell = t.has_gt
      ? `${metricsPct(t.exact_rate)} <span class="muted">（对 ${t.exact_n || 0}/${t.scored_n || 0}）</span>`
      : `<span class="metrics-excl">暂无真值</span>`;
    const eCell = e.has_gt
      ? `${metricsPct(e.f1)} <span class="muted">抽对 ${metricsPct(e.precision)} · 抽全 ${metricsPct(e.recall)}</span>`
      : `<span class="metrics-excl">暂无真值</span>`;
    const cText = (c.text && c.text.total) ? metricsMatchBlock(c.text) : "—";
    const cAnn = (c.annotation && c.annotation.total) ? metricsMatchBlock(c.annotation) : "—";
    const cCell = c.has_gt
      ? `文本 ${esc(cText)} · 标注 ${esc(cAnn)}`
      : `<span class="metrics-excl">暂无真值</span>`;
    const err = d.error ? ` <span class="bad">${esc(d.error)}</span>` : "";
    const stZh = ({ DONE: "完成", FAILED: "失败", RUNNING: "进行中", PENDING: "等待中", SKIPPED: "跳过" })[String(d.status || "").toUpperCase()]
      || (d.status || "—");
    return `<tr>
      <td><code>${esc(d.drawing_id)}</code>${err}</td>
      <td>${esc(stZh)}</td>
      <td>${aCell}</td>
      <td>${tCell}</td>
      <td>${eCell}</td>
      <td>${cCell}</td>
      <td><button type="button" class="ghost sm metrics-jump" data-drawing="${esc(d.drawing_id)}">查看详情</button></td>
    </tr>`;
  }).join("");
  drawEl.innerHTML = `<table class="metrics-table metrics-drawings-table">
    <thead><tr>
      <th>图纸</th>
      <th>状态</th>
      <th>版面检测</th>
      <th>语义标签</th>
      <th>字段结构化</th>
      <th>审核对错</th>
      <th></th>
    </tr></thead>
    <tbody>${body}</tbody>
  </table>`;
  drawEl.querySelectorAll(".metrics-jump").forEach((btn) => {
    btn.onclick = () => openTraceFromMetrics(data.run_id, btn.getAttribute("data-drawing") || "");
  });
}

async function openTraceFromMetrics(runId, drawingId) {
  if (!runId) return;
  const runSel = $("trace-run");
  if (runSel) runSel.value = runId;
  state.selectedRun = runId;
  await switchTab("trace");
  try {
    await ensureTraceRunDrawings({ drawingId: drawingId || "" });
    if (drawingId && $("trace-drawing")) {
      const ds = $("trace-drawing");
      if ([...ds.options].some((o) => o.value === drawingId)) {
        ds.value = drawingId;
        await loadTrace();
      }
    }
    requestAnimationFrame(() => {
      try { if (state.trace) TraceViz.fit(); } catch (_) { /* ignore */ }
    });
  } catch (e) {
    alert(e.message || String(e));
  }
}

function metricsFmtCell(v, unit) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  if (unit === "rate") return metricsPct(n);
  if (unit === "sec") {
    if (n >= 60) return `${Math.floor(n / 60)} 分 ${Math.round(n % 60)} 秒`;
    return `${Math.round(n * 10) / 10} 秒`;
  }
  if (Number.isInteger(n)) return String(n);
  return String(Math.round(n * 1000) / 1000);
}

function metricsFmtDelta(delta, unit) {
  if (delta == null || Number.isNaN(Number(delta))) return "—";
  const n = Number(delta);
  const sign = n > 0 ? "+" : "";
  if (unit === "rate") return `${sign}${(n * 100).toFixed(1)}pp`;
  if (unit === "sec") return `${sign}${Math.round(n * 10) / 10}s`;
  if (Math.abs(n - Math.round(n)) < 1e-9) return `${sign}${Math.round(n)}`;
  return `${sign}${Math.round(n * 1000) / 1000}`;
}

async function refreshMetricsSnapshots() {
  const listEl = $("metrics-snap-list");
  if (!listEl) return;
  try {
    const data = await api("/api/metrics/snapshots?limit=60");
    state.metricsSnapshots = data.items || [];
    const items = state.metricsSnapshots;
    if (!items.length) {
      listEl.innerHTML = `<span class="muted">暂无镜像。算完量化后点「打成镜像」即可留档。</span>`;
      return;
    }
    const srcZh = (s) => ({ pred: "推理", gt_e: "文本真值送审", gt_ann: "标注真值送审" })[s] || s || "—";
    listEl.innerHTML = `<table class="metrics-table metrics-snap-table"><thead><tr>
      <th>标签</th><th>时间</th><th>数据集</th><th>模式</th><th>来源 Run</th><th></th>
    </tr></thead><tbody>${items.map((it) => `<tr>
      <td><strong>${esc(it.label || it.snap_id)}</strong>${it.note ? `<div class="muted sm">${esc(it.note)}</div>` : ""}</td>
      <td class="muted">${esc(it.created_at || "—")}</td>
      <td><code>${esc(it.dataset_id || "—")}</code></td>
      <td>${esc(srcZh(it.audit_source))}</td>
      <td class="muted">${esc(it.run_name || it.run_id || "—")}</td>
      <td class="snap-actions">
        <button type="button" class="ghost sm" data-snap-cmp="${esc(it.snap_id)}">对比</button>
        <button type="button" class="ghost sm" data-snap-ren="${esc(it.snap_id)}">改名</button>
        <button type="button" class="ghost sm danger" data-snap-del="${esc(it.snap_id)}">删除</button>
      </td>
    </tr>`).join("")}</tbody></table>`;
    listEl.querySelectorAll("[data-snap-cmp]").forEach((btn) => {
      btn.onclick = () => openMetricsCompareModal(btn.getAttribute("data-snap-cmp")).catch((e) => alert(e.message));
    });
    listEl.querySelectorAll("[data-snap-ren]").forEach((btn) => {
      btn.onclick = () => renameMetricsSnapshot(btn.getAttribute("data-snap-ren")).catch((e) => alert(e.message));
    });
    listEl.querySelectorAll("[data-snap-del]").forEach((btn) => {
      btn.onclick = () => deleteMetricsSnapshot(btn.getAttribute("data-snap-del")).catch((e) => alert(e.message));
    });
  } catch (e) {
    listEl.innerHTML = `<span class="bad">加载镜像失败：${esc(e.message || String(e))}</span>`;
  }
}

async function createMetricsSnapshotFromUi() {
  const runId = ($("metrics-run") && $("metrics-run").value) || "";
  if (!runId) {
    alert("请先选择实验任务");
    return;
  }
  if (!state.metricsByRun[runId]) {
    await loadMetricsSummary({ force: true });
  }
  const run = (state.runs || []).find((r) => r.run_id === runId);
  const stamp = new Date().toISOString().slice(0, 16).replace("T", " ");
  const defaultLabel = `镜像 ${stamp}`;
  const label = prompt("镜像标签（便于以后辨认）", defaultLabel);
  if (label == null) return;
  if (!String(label).trim()) {
    alert("标签不能为空");
    return;
  }
  const note = prompt("备注（可选，例如：改字段召回前）", "") || "";
  const res = await api("/api/metrics/snapshots", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ run_id: runId, label: String(label).trim(), note }),
  });
  showToast(`已打镜像：${(res.snapshot && res.snapshot.label) || label}`, "ok");
  const panel = $("metrics-snap-panel");
  if (panel) panel.open = true;
  await refreshMetricsSnapshots();
}

async function renameMetricsSnapshot(snapId) {
  const it = (state.metricsSnapshots || []).find((x) => x.snap_id === snapId);
  const label = prompt("新标签", (it && it.label) || "");
  if (label == null || !String(label).trim()) return;
  await api(`/api/metrics/snapshots/${encodeURIComponent(snapId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label: String(label).trim() }),
  });
  await refreshMetricsSnapshots();
}

async function deleteMetricsSnapshot(snapId) {
  const it = (state.metricsSnapshots || []).find((x) => x.snap_id === snapId);
  if (!confirm(`确认删除镜像「${(it && it.label) || snapId}」？`)) return;
  await api(`/api/metrics/snapshots/${encodeURIComponent(snapId)}`, { method: "DELETE" });
  await refreshMetricsSnapshots();
}

function renderMetricsCompareDiff(diff) {
  const panel = $("metrics-cmp-panel");
  if (!panel) return;
  const b = diff.baseline || {};
  const c = diff.candidate || {};
  const s = diff.summary || {};
  const warns = (diff.warnings || []).map((w) => `<div class="metrics-cmp-warn">${esc(w)}</div>`).join("");
  const trendZh = { improved: "变好", regressed: "变差", same: "持平", changed: "变化", "n/a": "—" };
  const rows = (diff.rows || []).map((r) => {
    const cls = r.trend === "improved" ? "up" : (r.trend === "regressed" ? "down" : "");
    return `<tr class="${cls}">
      <td class="muted">${esc(r.group || "")}</td>
      <td>${esc(r.title || r.key)}</td>
      <td>${esc(metricsFmtCell(r.baseline, r.unit))}</td>
      <td>${esc(metricsFmtCell(r.candidate, r.unit))}</td>
      <td>${esc(metricsFmtDelta(r.delta, r.unit))}</td>
      <td>${esc(trendZh[r.trend] || r.trend || "—")}</td>
    </tr>`;
  }).join("");
  panel.classList.remove("hidden");
  panel.innerHTML = `
    <div class="metrics-cmp-head">
      <h3>量化对比</h3>
      <button type="button" class="ghost sm" id="btn-metrics-cmp-close">收起</button>
    </div>
    <p class="hint">基线：<strong>${esc(b.label || b.id)}</strong>（${esc(b.kind)}）
      → 本次：<strong>${esc(c.label || c.id)}</strong>（${esc(c.kind)}）</p>
    <div class="metrics-stat-row">
      <span>变好：<b class="good">${esc(String(s.improved ?? 0))}</b></span>
      <span>变差：<b class="bad">${esc(String(s.regressed ?? 0))}</b></span>
      <span>持平：<b>${esc(String(s.same ?? 0))}</b></span>
      <span>未比：<b>${esc(String(s.n_a ?? 0))}</b></span>
    </div>
    ${warns}
    <table class="metrics-table metrics-cmp-table">
      <thead><tr><th>分组</th><th>指标</th><th>基线</th><th>本次</th><th>Δ</th><th>趋势</th></tr></thead>
      <tbody>${rows || `<tr><td colspan="6" class="muted">无可比指标</td></tr>`}</tbody>
    </table>`;
  const closeBtn = $("btn-metrics-cmp-close");
  if (closeBtn) closeBtn.onclick = () => panel.classList.add("hidden");
  panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function openMetricsCompareModal(preferSnapId) {
  const runId = ($("metrics-run") && $("metrics-run").value) || "";
  if (!runId) {
    alert("请先选择当前实验任务（作为「本次」）");
    return;
  }
  await refreshMetricsSnapshots();
  const items = state.metricsSnapshots || [];
  if (!items.length) {
    alert("还没有镜像。请先「打成镜像」再对比。");
    return;
  }
  let overlay = $("metrics-cmp-modal");
  if (overlay) overlay.remove();
  overlay = document.createElement("div");
  overlay.id = "metrics-cmp-modal";
  overlay.className = "modal-overlay";
  overlay.setAttribute("role", "dialog");
  const opts = items.map((it) => {
    const sel = preferSnapId && it.snap_id === preferSnapId ? " selected" : "";
    return `<option value="${esc(it.snap_id)}"${sel}>${esc(it.label || it.snap_id)} · ${esc(it.created_at || "")}</option>`;
  }).join("");
  overlay.innerHTML = `
    <div class="modal-panel rerun-modal-panel metrics-cmp-modal-panel">
      <h3>与镜像对比</h3>
      <p class="hint">基线选历史镜像；本次默认用当前实验任务的量化结果。</p>
      <label class="block-label">基线镜像
        <select id="metrics-cmp-base">${opts}</select>
      </label>
      <p class="muted sm">本次：当前选中的 Run <code>${esc(runId)}</code></p>
      <div class="actions compact">
        <button type="button" class="primary sm" id="metrics-cmp-ok">开始对比</button>
        <button type="button" class="ghost sm" id="metrics-cmp-cancel">取消</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
  const close = () => { overlay.remove(); };
  $("metrics-cmp-cancel").onclick = close;
  overlay.onclick = (e) => { if (e.target === overlay) close(); };
  $("metrics-cmp-ok").onclick = async () => {
    const snapId = $("metrics-cmp-base").value;
    if (!snapId) return;
    try {
      if (!state.metricsByRun[runId]) await loadMetricsSummary({ force: true });
      const diff = await api("/api/metrics/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          baseline: `snap:${snapId}`,
          candidate: `run:${runId}`,
        }),
      });
      close();
      renderMetricsCompareDiff(diff);
    } catch (e) {
      alert(e.message || String(e));
    }
  };
}

if ($("btn-metrics-load")) {
  $("btn-metrics-load").onclick = () => loadMetricsSummary({ force: true }).catch((e) => alert(e.message));
}
if ($("metrics-run")) {
  $("metrics-run").onchange = () => {
    loadMetricsSummary().catch((e) => alert(e.message || String(e)));
  };
}
if ($("btn-metrics-snap")) {
  $("btn-metrics-snap").onclick = () => createMetricsSnapshotFromUi().catch((e) => alert(e.message || String(e)));
}
if ($("btn-metrics-cmp")) {
  $("btn-metrics-cmp").onclick = () => openMetricsCompareModal().catch((e) => alert(e.message || String(e)));
}

(async function init() {
  TraceViz.init($("trace-canvas"), (hit) => {
    if (!state.trace) return;
    const pane = $(`trace-data-${state.traceDataTab}`);
    if (!pane) return;
    const oid = hit && hit.id;
    pane.querySelectorAll("[data-oid]").forEach((n) => {
      n.classList.toggle("active", !!oid && n.getAttribute("data-oid") === oid);
    });
    if (oid) {
      const row = pane.querySelector(`[data-oid="${CSS.escape(oid)}"]`);
      if (row && row.scrollIntoView) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  });
  TraceViz.clear();
  await refreshHealth();
  await loadMeta().catch(() => {});
  await refreshDatasets().catch(() => {});
  await refreshPackages().catch(() => {});
  await refreshRuns().catch(() => {});
  await refreshModelConfig().catch(() => {});
  const bootDs = $("run-dataset") && $("run-dataset").value;
  if (bootDs) {
    refreshParseCache(bootDs).catch(() => {});
    refreshGtCoverage(bootDs).catch(() => {});
  }

  const saved = readUiState();
  if (saved) {
    // 兼容旧会话：filterPred=ok/fail → 对错；旧 filterResult=SKIP 清空（改走「未送审核」页卡）
    if (saved.filterResult != null && $("trace-filter-result")) {
      const fr = String(saved.filterResult || "");
      $("trace-filter-result").value = (fr === "PASS" || fr === "FAIL") ? fr : "";
    } else if (saved.filterPred === "skip" && $("trace-filter-result")) {
      $("trace-filter-result").value = "";
    }
    if (saved.filterVerdict != null && $("trace-filter-verdict")) {
      $("trace-filter-verdict").value = saved.filterVerdict;
    } else if ((saved.filterPred === "ok" || saved.filterPred === "fail") && $("trace-filter-verdict")) {
      $("trace-filter-verdict").value = saved.filterPred;
    }
    if (saved.filterGt != null && $("trace-filter-gt")) $("trace-filter-gt").value = saved.filterGt;
    if (saved.stageId) state.traceStageId = saved.stageId;
    if (saved.dataTab) {
      state.traceDataTab = saved.dataTab;
      document.querySelectorAll(".data-subtab").forEach((b) => {
        b.classList.toggle("active", (b.getAttribute("data-data-tab") || "") === saved.dataTab);
      });
      document.querySelectorAll(".trace-data-body").forEach((p) => {
        p.classList.toggle("active", p.id === `trace-data-${saved.dataTab}`);
      });
    }
    if (saved.runId && $("trace-run") && [...$("trace-run").options].some((o) => o.value === saved.runId)) {
      $("trace-run").value = saved.runId;
    }
    if (saved.selectedRun) state.selectedRun = saved.selectedRun;
    if (saved.selectedDataset) state.selectedDataset = saved.selectedDataset;
  }

  // 页卡已在 bootTabFromStorage 同步恢复；此处只补数据，不再等网络后再切页
  const tab = (saved && BOOT_TABS.includes(saved.tab) && saved.tab)
    || document.documentElement.getAttribute("data-boot-tab")
    || "datasets";
  applyTabClasses(tab);
  if (tab === "trace") {
    await ensureTraceRunDrawings({ drawingId: (saved && saved.drawingId) || "" }).catch(() => {});
    requestAnimationFrame(() => {
      try { if (state.trace) TraceViz.fit(); } catch (_) { /* ignore */ }
    });
  } else if (tab === "runs" && saved && saved.selectedRun) {
    try { await selectRun(saved.selectedRun); } catch (_) { /* ignore */ }
  } else if (tab === "metrics") {
    const msel = $("metrics-run");
    if (msel && saved && saved.runId && [...msel.options].some((o) => o.value === saved.runId)) {
      msel.value = saved.runId;
    }
    if (msel && msel.value && state.metricsByRun[msel.value]) {
      renderMetricsSummary(state.metricsByRun[msel.value]);
    } else if ($("metrics-drawings")) {
      $("metrics-drawings").innerHTML = `<p class="muted">点击「刷新结果」查看本实验汇总</p>`;
    }
  }

  setInterval(refreshHealth, 15000);
})();
