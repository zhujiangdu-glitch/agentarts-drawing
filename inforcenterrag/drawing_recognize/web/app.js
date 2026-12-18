/**
 * 二维图纸识别前端（页面效果与 ShowmeAI 识图页一致）
 * - 绘图区：按页 POST {apiBase}/v1/dimension/extract/upload（pages=当前页）
 *   默认同源 apiBase=/api/dimension
 * - 文本四块：整文件暂存一次，再按页建 text 轨任务→轮询→GET /parse
 *   默认同源 textGatewayBase=/api/text
 * - PDF 坐标空间：按 DPI=150 逻辑尺寸，与服务端检测框对齐
 * - PDF 屏幕预览：降采样全页底图（切页流畅）+ 缩放瓦片层（放大后拖动仍清晰）
 * - 左侧底图 + BBox；右侧列表与框联动高亮
 */

const $ = (id) => document.getElementById(id);

const MIN_ZOOM = 0.1;
const MAX_ZOOM = 8;
const ZOOM_STEP = 1.2;
const PAN_HOLD_MS = 200;
const PAN_MOVE_THRESHOLD = 6;
/** 右侧选中时，bbox 在屏幕上的最大显示尺寸（像素）：较长边 / 较短边 */
const FOCUS_BBOX_MAX_WIDTH = 80;
const FOCUS_BBOX_MAX_HEIGHT = 45;
/** 右侧选中聚焦后，图纸整体缩放比例下限（70%） */
const FOCUS_MIN_SCALE = 0.7;
/** 定位聚焦时，目标框在左侧视口中最长边占比上限 */
const FOCUS_VIEWPORT_MAX_RATIO = 0.8;
/** 右下角位置概览缩略图固定尺寸（像素） */
const LOCATION_OVERVIEW_WIDTH = 180;
const LOCATION_OVERVIEW_HEIGHT = 132;
/** PDF 预览页缓存上限（当前页 + 邻页） */
const PDF_PAGE_CACHE_MAX = 3;
/** 屏幕预览长边上限（逻辑坐标仍按 150DPI；此值只影响清晰度与流畅度） */
const PREVIEW_MAX_EDGE = 2560;
/** 底图像素不足以覆盖设备像素时才启用瓦片 */
const DETAIL_NEED_UPSCALE = 0.98;
/** 相对 150DPI 的最大重绘倍率，防止极端放大打爆 pdf.js */
const DETAIL_MAX_SCALE_VS_DPI = 6;
/** 瓦片在对应缩放档下的边长（设备像素） */
const TILE_SIZE = 512;
/** 相对预览图的缩放档；1× 由底图承担 */
const TILE_LEVELS = [2, 4, 8];
/** 瓦片 LRU 上限（约 512²×4×48 ≈ 50MB） */
const TILE_CACHE_MAX = 48;
/** 视口外再预取一圈，拖动时少空白 */
const TILE_PREFETCH_RING = 1;
/** 同时进行的 pdf.js 瓦片渲染数 */
const TILE_MAX_CONCURRENT = 2;
/** 缩放过程中推迟拉新瓦片，避免档位连跳白做 */
const TILE_FETCH_DEBOUNCE_MS = 80;

/** 识别结果区域 Tab 定义（与版面检测 / VLM 四块区域对应） */
const REGION_TABS = [
  {
    id: "drawing",
    label: "绘图区",
    aliases: ["drawing", "full"],
  },
  {
    id: "title_block",
    label: "标题栏",
    aliases: ["title_block", "titleblock", "title", "titlebar"],
  },
  {
    id: "revisions",
    label: "变更栏",
    aliases: ["revisions", "revision", "change", "rev"],
  },
  {
    id: "bom",
    label: "明细表",
    aliases: ["bom", "detail", "parts_list", "partlist"],
  },
  {
    id: "technical_requirements",
    label: "技术要求",
    aliases: ["technical_requirements", "technical", "tech", "tech_req", "requirements"],
  },
];

const REGION_TAB_BY_ID = Object.fromEntries(REGION_TABS.map((t) => [t.id, t]));

/** 以表格展示的区域（非列表卡片） */
const TABLE_REGIONS = new Set(["title_block", "revisions", "bom", "technical_requirements"]);

/** 文本四块内部字段，不作为表格列展示 */
const VLM_SKIP_KEYS = new Set([
  "is_inferred",
  "is_header_inferred",
  "box_page_norm",
  "ocr_line_indices",
  "_source_crop",
]);

const TEXT_REGION_IDS = ["title_block", "bom", "revisions", "technical_requirements"];

function isTextDisplayKey(key) {
  if (!key || key.startsWith("_")) return false;
  if (VLM_SKIP_KEYS.has(key)) return false;
  if (key.endsWith("_box_page_norm") || key.endsWith("_ocr_line_indices")) return false;
  return true;
}

/** 统一页码为 1-based 整数，避免接口返回 "2" 与本地 2 不一致导致幽灵页/进度卡死 */
function normalizePageIndex(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n < 1) return null;
  return Math.floor(n);
}

function findPageByIndex(pageIndex) {
  const n = normalizePageIndex(pageIndex);
  if (n == null) return null;
  return state.pages.find((p) => normalizePageIndex(p.pageIndex) === n) || null;
}

function getOrCreatePage(pageIndex) {
  const n = normalizePageIndex(pageIndex);
  if (n == null) throw new Error(`无效页码: ${pageIndex}`);
  let page = findPageByIndex(n);
  if (!page) {
    page = createEmptyPage(n);
    state.pages.push(page);
    state.pages.sort(
      (a, b) => (normalizePageIndex(a.pageIndex) || 0) - (normalizePageIndex(b.pageIndex) || 0)
    );
  } else if (page.pageIndex !== n) {
    page.pageIndex = n;
  }
  return page;
}

function createEmptyPage(pageIndex) {
  const n = normalizePageIndex(pageIndex);
  return {
    pageIndex: n ?? pageIndex,
    naturalWidth: 0,
    naturalHeight: 0,
    previewWidth: 0,
    previewHeight: 0,
    rowsByRegion: Object.fromEntries(REGION_TABS.map((t) => [t.id, []])),
    bundlesByRegion: Object.fromEntries(REGION_TABS.map((t) => [t.id, null])),
    textAreaRegions: {},
    rows: [],
    errorsByRegion: Object.fromEntries(REGION_TABS.map((t) => [t.id, ""])),
  };
}

function rebuildPageRows(page) {
  const merged = [];
  let idx = 0;
  for (const tab of REGION_TABS) {
    for (const row of page.rowsByRegion[tab.id] || []) {
      idx += 1;
      merged.push({ ...row, index: idx, region: tab.id });
    }
  }
  page.rows = merged;
}

function setRegionRows(page, regionId, rows) {
  page.rowsByRegion[regionId] = (rows || []).map((row) => {
    const copy = { ...row };
    delete copy.index;
    copy.region = regionId;
    return copy;
  });
  rebuildPageRows(page);
}

function setRegionBundle(page, regionId, bundle) {
  if (!page.bundlesByRegion) {
    page.bundlesByRegion = Object.fromEntries(REGION_TABS.map((t) => [t.id, null]));
  }
  page.bundlesByRegion[regionId] = bundle || null;
}

function clearAllRegionRows() {
  for (const page of state.pages) {
    for (const tab of REGION_TABS) {
      page.rowsByRegion[tab.id] = [];
      if (page.bundlesByRegion) page.bundlesByRegion[tab.id] = null;
    }
    page.textAreaRegions = {};
    page.errorsByRegion = Object.fromEntries(REGION_TABS.map((t) => [t.id, ""]));
    rebuildPageRows(page);
  }
}

function setRegionError(page, regionId, message) {
  if (!page) return;
  if (!page.errorsByRegion) {
    page.errorsByRegion = Object.fromEntries(REGION_TABS.map((t) => [t.id, ""]));
  }
  page.errorsByRegion[regionId] = String(message || "").trim();
}

function clearTextRegionErrors(page) {
  for (const regionId of TEXT_REGION_IDS) setRegionError(page, regionId, "");
}

function setTextRegionErrors(page, message) {
  for (const regionId of TEXT_REGION_IDS) setRegionError(page, regionId, message);
}

function regionFailureText(pageData, regionId) {
  const text = String(pageData?.errorsByRegion?.[regionId] || "").trim();
  if (!text) return "";
  const label = getRegionTabLabel(regionId) || "该区域";
  return `${label}暂时无法识别，请稍后重试`;
}

function renderRegionFailure(pageData, regionId) {
  const text = regionFailureText(pageData, regionId);
  if (!text) return false;
  els.resultList.innerHTML = `<div class="placeholder region-error">${escapeHtml(text)}</div>`;
  refreshResultSearchAfterRender();
  return true;
}

function countRowsByRegion(pageData) {
  const counts = Object.fromEntries(REGION_TABS.map((t) => [t.id, 0]));
  if (!pageData?.rowsByRegion) return counts;
  for (const tab of REGION_TABS) {
    counts[tab.id] = pageData.rowsByRegion[tab.id]?.length || 0;
  }
  return counts;
}

const state = {
  file: null,
  fileUrl: null,
  pdfDoc: null,
  /** @type {Array<{pageIndex:number, naturalWidth:number, naturalHeight:number, rows:object[]}>} */
  pages: [],
  currentPage: 0,
  /** @type {string} 当前选中的区域 Tab id */
  currentRegionTab: "drawing",
  apiResponse: null,
  activeRowIndex: null,
  view: {
    scale: 1,
    panX: 0,
    panY: 0,
  },
  panSession: null,
  /** 识别结果搜索：在当前 Tab 内匹配 */
  resultSearch: {
    query: "",
    matchIndices: [],
    index: -1,
  },
};

const els = {
  apiBase: $("apiBase"),
  textGatewayBase: $("textGatewayBase"),
  pdfDpi: $("pdfDpi"),
  pdfPages: null,
  fileInput: $("fileInput"),
  btnUpload: $("btnUpload"),
  status: $("status"),
  metaBar: $("metaBar"),
  metaFile: $("metaFile"),
  metaType: $("metaType"),
  metaElapsed: $("metaElapsed"),
  metaRows: $("metaRows"),
  pageTabs: $("pageTabs"),
  viewerWrap: $("viewerWrap"),
  viewerStage: $("viewerStage"),
  viewer: $("viewer"),
  previewImg: $("previewImg"),
  previewCanvas: $("previewCanvas"),
  tileLayer: $("tileLayer"),
  bboxLayer: $("bboxLayer"),
  viewerPlaceholder: $("viewerPlaceholder"),
  zoomOut: $("zoomOut"),
  zoomIn: $("zoomIn"),
  zoomFit: $("zoomFit"),
  zoomLabel: $("zoomLabel"),
  resultSearchInput: $("resultSearchInput"),
  resultSearchPrev: $("resultSearchPrev"),
  resultSearchNext: $("resultSearchNext"),
  resultSearchCount: $("resultSearchCount"),
  resultSearchBtn: $("resultSearchBtn"),
  btnExport: $("btnExport"),
  exportMenu: $("exportMenu"),
  locationOverview: $("locationOverview"),
  locationOverviewHint: $("locationOverviewHint"),
  locationOverviewFrame: $("locationOverviewFrame"),
  locationOverviewCanvas: $("locationOverviewCanvas"),
  locationOverviewLayer: $("locationOverviewLayer"),
  regionTabs: $("regionTabs"),
  resultList: $("resultList"),
  fileBtn: document.querySelector(".file-btn"),
  pageLoading: $("pageLoading"),
  pageLoadingText: $("pageLoadingText"),
  pageLoadingProgress: $("pageLoadingProgress"),
  recogProgressHint: $("recogProgressHint"),
};

/** @type {Record<string, "pending"|"running"|"done"|"error">|null} */
let recognitionProgress = null;
let recognitionProgressTitle = "";

/** 多页识别会话：首屏完成后放行切页，工具栏展示页进度 */
const recogSession = {
  active: false,
  multiPage: false,
  firstPageReady: false,
  /** @type {number|null} 当前正在识别的 1-based 页码 */
  currentRecognizingPage: null,
};
/**
 * 各页绘图区 / 文本轨完成态
 * @type {Map<number, {drawing: "pending"|"done"|"error", text: "pending"|"running"|"done"|"error"}>}
 */
let pageRecogTracks = new Map();

const DOTS_INTERVAL_MS = 380;
/** @type {ReturnType<typeof setInterval>|null} */
let dotsAnimTimer = null;
let dotsAnimCount = 1;
/** @type {Set<HTMLElement>} */
const dotsAnimTargets = new Set();
/** 位置概览缩略图缓存键，页码/尺寸变化时重绘 */
let locationOverviewThumbKey = "";
/**
 * PDF 预览缓存（降采样后的小图，不是 150DPI 全页）
 * @type {Map<number, {canvas: HTMLCanvasElement, thumb: HTMLCanvasElement, naturalWidth: number, naturalHeight: number, previewWidth: number, previewHeight: number}>}
 */
const pdfPageCache = new Map();
/** @type {Map<number, Promise<any>>} */
const pdfPageInflight = new Map();
/** 页切换序号，用于丢弃过期的异步渲染结果 */
let pageSwitchSeq = 0;
/**
 * 高清瓦片 LRU
 * @type {Map<string, {key:string, pageIndex:number, level:number, col:number, row:number, x:number, y:number, w:number, h:number, canvas:HTMLCanvasElement}>}
 */
const tileCache = new Map();
/** @type {Map<string, { cancel?: Function }>} */
const tileInflight = new Map();
/** @type {Array<{key:string, pageIndex:number, level:number, col:number, row:number, priority:number}>} */
let tileQueue = [];
let tileWorkers = 0;
let tileGen = 0;
let tileSyncRaf = 0;
/** @type {ReturnType<typeof setTimeout>|0} */
let tileFetchTimer = 0;
/** 视口尺寸缓存，避免缩放/平移时反复 getBoundingClientRect */
let viewerWrapSize = { width: 0, height: 0 };
/** 交互中暂停邻页预取，避免与缩放抢主线程 */
let viewerInteractUntil = 0;
let overviewUpdateRaf = 0;
let overviewNeedsFullRefresh = true;
let zoomWheelRaf = 0;
/** @type {{clientX:number, clientY:number, factor:number}|null} */
let pendingWheelZoom = null;
/** @type {SVGRectElement|null} */
let overviewViewportEl = null;
/** @type {SVGRectElement|null} */
let overviewMarkerEl = null;
/**
 * 位置概览虚线视口拖动会话
 * @type {{startX:number, startY:number, startPanX:number, startPanY:number, moved:boolean}|null}
 */
let overviewPanSession = null;

function setStatus(text, isError = false) {
  els.status.textContent = text;
  els.status.title = text;
  els.status.style.color = isError ? "#b91c1c" : "";
}

function startDotsAnimation() {
  if (dotsAnimTimer) return;
  dotsAnimCount = 1;
  dotsAnimTimer = setInterval(() => {
    dotsAnimCount = dotsAnimCount >= 6 ? 1 : dotsAnimCount + 1;
    const suffix = ".".repeat(dotsAnimCount);
    for (const el of dotsAnimTargets) {
      const dots = el.querySelector(".recog-dots");
      if (dots) dots.textContent = suffix;
    }
  }, DOTS_INTERVAL_MS);
}

function stopDotsAnimation() {
  if (dotsAnimTimer) {
    clearInterval(dotsAnimTimer);
    dotsAnimTimer = null;
  }
  dotsAnimTargets.clear();
  dotsAnimCount = 1;
}

function bindDotsTarget(el, baseText) {
  if (!el) return;
  el.dataset.dotsBase = baseText;
  const label = document.createElement("span");
  label.className = "recog-dots-label";
  label.textContent = baseText;
  const dots = document.createElement("span");
  dots.className = "recog-dots";
  dots.setAttribute("aria-hidden", "true");
  dots.textContent = ".";
  el.replaceChildren(label, dots);
  dotsAnimTargets.add(el);
  startDotsAnimation();
}

function unbindDotsTarget(el) {
  if (!el) return;
  dotsAnimTargets.delete(el);
  delete el.dataset.dotsBase;
  if (!dotsAnimTargets.size) stopDotsAnimation();
}

function initPageRecogTracking() {
  recogSession.active = true;
  recogSession.multiPage = state.pages.length > 1;
  recogSession.firstPageReady = false;
  for (const p of state.pages) {
    const n = normalizePageIndex(p.pageIndex);
    if (n != null) p.pageIndex = n;
  }
  recogSession.currentRecognizingPage = state.pages[0]?.pageIndex ?? 1;
  pageRecogTracks = new Map(
    state.pages
      .map((p) => normalizePageIndex(p.pageIndex))
      .filter((n) => n != null)
      .map((n) => [n, { drawing: "pending", text: "pending" }])
  );
}

function resetPageRecogTracking() {
  recogSession.active = false;
  recogSession.multiPage = false;
  recogSession.firstPageReady = false;
  recogSession.currentRecognizingPage = null;
  pageRecogTracks = new Map();
  hideToolbarRecogProgress();
  clearResultRecogPendingHint();
  // 识别结束后若不再 render，结果区可能残留「正在识别中」
  const viewing = state.pages[state.currentPage];
  if (viewing) {
    renderRegionTabs(viewing);
    renderResultList(viewing);
  }
}

function isPageTrackSettled(track, key) {
  return track?.[key] === "done" || track?.[key] === "error";
}

function isPageFullySettled(pageIndex) {
  const n = normalizePageIndex(pageIndex);
  if (n == null) return !recogSession.active;
  const track = pageRecogTracks.get(n);
  if (!track) return !recogSession.active;
  return isPageTrackSettled(track, "drawing") && isPageTrackSettled(track, "text");
}

function isPageRecognitionPending(pageData) {
  if (!recogSession.active || !pageData) return false;
  return !isPageFullySettled(pageData.pageIndex);
}

function markPageTrack(pageIndex, key, status) {
  const n = normalizePageIndex(pageIndex);
  if (n == null) return;
  let track = pageRecogTracks.get(n);
  if (!track) {
    track = { drawing: "pending", text: "pending" };
    pageRecogTracks.set(n, track);
  }
  track[key] = status;
}

function ensurePageTrack(pageIndex) {
  const n = normalizePageIndex(pageIndex);
  if (n == null) return;
  if (!pageRecogTracks.has(n)) {
    pageRecogTracks.set(n, { drawing: "pending", text: "pending" });
  }
}

/** 单页识别收尾：未回调的轨标记结束，避免一直「正在识别中」 */
function finalizePageTrack(pageIndex) {
  const n = normalizePageIndex(pageIndex);
  if (n == null) return;
  ensurePageTrack(n);
  const track = pageRecogTracks.get(n);
  if (!isPageTrackSettled(track, "drawing")) track.drawing = "error";
  if (!isPageTrackSettled(track, "text")) track.text = "error";
}

function showToolbarRecogProgress(page1based) {
  if (!els.recogProgressHint || !recogSession.multiPage || !recogSession.firstPageReady) return;
  const page = Number(page1based);
  if (!Number.isFinite(page) || page < 1) return;
  const base = `正在识别第${page}页`;
  if (
    !els.recogProgressHint.classList.contains("hidden") &&
    els.recogProgressHint.dataset.dotsBase === base &&
    dotsAnimTargets.has(els.recogProgressHint)
  ) {
    return;
  }
  els.recogProgressHint.classList.remove("hidden");
  bindDotsTarget(els.recogProgressHint, base);
}

function hideToolbarRecogProgress() {
  if (!els.recogProgressHint) return;
  unbindDotsTarget(els.recogProgressHint);
  els.recogProgressHint.classList.add("hidden");
  els.recogProgressHint.textContent = "";
}

function updateToolbarRecogProgress(page1based) {
  if (page1based != null) recogSession.currentRecognizingPage = page1based;
  if (!recogSession.active || !recogSession.multiPage || !recogSession.firstPageReady) {
    hideToolbarRecogProgress();
    return;
  }
  const page = recogSession.currentRecognizingPage;
  if (page == null || isPageFullySettled(page)) {
    // 找下一页未完成的页码
    const next = state.pages.find((p) => !isPageFullySettled(p.pageIndex));
    if (!next) {
      hideToolbarRecogProgress();
      return;
    }
    recogSession.currentRecognizingPage = next.pageIndex;
    showToolbarRecogProgress(next.pageIndex);
    return;
  }
  showToolbarRecogProgress(page);
}

function clearResultRecogPendingHint() {
  const el = document.getElementById("resultRecogPending");
  if (el) unbindDotsTarget(el);
}

function createResultRecogPendingHint() {
  const el = document.createElement("div");
  el.id = "resultRecogPending";
  el.className = "result-recog-pending";
  el.setAttribute("aria-live", "polite");
  bindDotsTarget(el, "正在识别中");
  return el;
}

function prependResultRecogPendingIfNeeded(pageData) {
  if (!isPageRecognitionPending(pageData)) return;
  clearResultRecogPendingHint();
  els.resultList.prepend(createResultRecogPendingHint());
}

function refreshUiForRecognizedPage(pageIndex) {
  renderPageTabs();
  const target = normalizePageIndex(pageIndex);
  const idx = state.pages.findIndex((p) => normalizePageIndex(p.pageIndex) === target);
  if (idx < 0 || idx !== state.currentPage) return;
  const page = state.pages[idx];
  renderRegionTabs(page);
  renderResultList(page);
  drawBboxes(page);
  if (state.resultSearch.query.trim()) {
    runResultSearch(0);
  } else {
    refreshResultSearchAfterRender();
  }
}

/** 多页：第一页绘图区+文本都结束后，关闭全屏遮罩，改由工具栏展示后续进度 */
function maybeRevealAfterFirstPage() {
  if (!recogSession.active || !recogSession.multiPage || recogSession.firstPageReady) return;
  const firstPageIndex = state.pages[0]?.pageIndex;
  if (firstPageIndex == null || !isPageFullySettled(firstPageIndex)) return;

  recogSession.firstPageReady = true;
  hidePageLoading();
  if (state.file) setStatus(`已选择: ${state.file.name}`);
  updateToolbarRecogProgress(recogSession.currentRecognizingPage);
  renderPageTabs();
  const page = state.pages[state.currentPage] || state.pages[0];
  if (page) {
    renderRegionTabs(page);
    renderResultList(page);
    drawBboxes(page);
  }
}

function showPageLoading(text = "识别中，请稍候…") {
  els.pageLoadingText.textContent = text;
  els.pageLoading.classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function hidePageLoading() {
  els.pageLoading.classList.add("hidden");
  document.body.style.overflow = "";
  recognitionProgress = null;
  recognitionProgressTitle = "";
  if (els.pageLoadingProgress) els.pageLoadingProgress.innerHTML = "";
}

function initRecognitionProgress(title = "识别中，请稍候…") {
  recognitionProgressTitle = "识别中，请稍候…";
  recognitionProgress = Object.fromEntries(REGION_TABS.map((t) => [t.id, "pending"]));
  els.pageLoadingText.textContent = recognitionProgressTitle;
  renderRecognitionProgress();
  els.pageLoading.classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function renderRecognitionProgress() {
  if (!els.pageLoadingProgress || !recognitionProgress) return;
  els.pageLoadingText.textContent = recognitionProgressTitle || "识别中，请稍候…";
  els.pageLoadingProgress.innerHTML = "";

  for (const tab of REGION_TABS) {
    const status = recognitionProgress[tab.id] || "pending";
    const row = document.createElement("div");
    row.className = `page-loading-item status-${status}`;

    const label = document.createElement("span");
    label.className = "page-loading-item-label";
    label.textContent = tab.label;

    const mark = document.createElement("span");
    mark.className = "page-loading-item-mark";
    if (status === "done") {
      mark.textContent = "✓";
      mark.setAttribute("aria-label", "已完成");
    } else if (status === "error") {
      mark.textContent = "✗";
      mark.setAttribute("aria-label", "失败");
    } else if (status === "running") {
      mark.textContent = "…";
      mark.setAttribute("aria-label", "识别中");
    } else {
      mark.textContent = "○";
      mark.setAttribute("aria-label", "等待中");
    }

    row.appendChild(label);
    row.appendChild(mark);
    els.pageLoadingProgress.appendChild(row);
  }
}

function setRecognitionProgress(regionId, status) {
  if (!recognitionProgress || !(regionId in recognitionProgress)) return;
  recognitionProgress[regionId] = status;
  renderRecognitionProgress();
}

function isPdfFile(file) {
  return file.type === "application/pdf" || /\.pdf$/i.test(file.name);
}

function parsePagesInput(text) {
  const t = (text || "").trim();
  if (!t) return null;
  return t
    .replace(/，/g, ",")
    .split(",")
    .map((s) => parseInt(s.trim(), 10))
    .filter((n) => !Number.isNaN(n));
}

function parseBox(boxStr) {
  if (!boxStr) return null;
  const parts = boxStr.split(",").map(Number);
  if (parts.length < 4 || parts.some((n) => Number.isNaN(n))) return null;
  return { x1: parts[0], y1: parts[1], x2: parts[2], y2: parts[3] };
}

/** 从 API region 字段解析出区域 Tab id */
function resolveRegionTabId(region) {
  const raw = String(region || "").trim().toLowerCase();
  if (!raw || raw === "区外") {
    return "drawing";
  }
  const kind = raw.split("#")[0].trim();
  for (const tab of REGION_TABS) {
    if (tab.id === kind || tab.aliases.includes(kind)) {
      return tab.id;
    }
  }
  return "drawing";
}

function getRegionTabLabel(tabId) {
  return REGION_TAB_BY_ID[tabId]?.label || tabId;
}

function getRegionLabel(region) {
  return getRegionTabLabel(resolveRegionTabId(region));
}

function getVisibleRows(pageData = state.pages[state.currentPage]) {
  if (!pageData?.rows?.length) return [];
  return pageData.rows.filter((row) => resolveRegionTabId(row.region) === state.currentRegionTab);
}

function rowSearchText(row) {
  const parts = [
    row.index,
    row.content,
    row.detection_box,
    row.summary,
    row.artifact_tag,
    row.dimension_type,
    row.dimension_attributes_zh,
    row.source,
    row.region,
    ...(row.dimension_attribute_ids || []),
    ...parseAttributeLabels(row),
  ];
  return parts
    .filter((p) => p != null && String(p).trim() !== "")
    .join(" ");
}

function buildActiveTabSearchItems(pageData = state.pages[state.currentPage]) {
  if (!pageData) return [];
  const regionId = state.currentRegionTab;
  const rows = getVisibleRows(pageData);

  if (!TABLE_REGIONS.has(regionId)) {
    return rows.map((row) => ({
      type: "row",
      rowIndex: row.index,
      text: rowSearchText(row),
    }));
  }

  return rows.map((row, tableRowIndex) => {
    const item = parseVlmJson(row);
    let text = rowSearchText(row);
    if (regionId === "title_block" && item && typeof item === "object") {
      text = [item.label, item.value, item.is_inferred ? "推断" : ""]
        .filter((p) => p != null && String(p).trim() !== "")
        .join(" ");
    } else if (regionId === "technical_requirements") {
      text =
        typeof item === "string"
          ? item
          : item && typeof item === "object"
            ? String(item.text ?? row.content ?? "")
            : row.content || "";
    } else if (item && typeof item === "object") {
      text = Object.entries(item)
        .filter(([key]) => isTextDisplayKey(key))
        .map(([, value]) => formatTableCell(value))
        .join(" ");
    }
    return { type: "table", tableRowIndex, rowIndex: row.index, text };
  });
}

function computeSearchMatchIndices(query, pageData = state.pages[state.currentPage]) {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  return buildActiveTabSearchItems(pageData)
    .map((item, index) => (item.text.toLowerCase().includes(q) ? index : -1))
    .filter((index) => index >= 0);
}

function clearResultSearchMarks() {
  els.resultList.querySelectorAll(".search-hit, .search-active").forEach((el) => {
    el.classList.remove("search-hit", "search-active");
  });
}

function findSearchResultElement(item) {
  if (!item) return null;
  if (item.type === "row") {
    return findResultRow(item.rowIndex);
  }
  return els.resultList.querySelector(`tr[data-row-index="${item.tableRowIndex}"]`);
}

function updateResultSearchCount() {
  const { matchIndices, index } = state.resultSearch;
  const hasQuery = Boolean(state.resultSearch.query.trim());
  if (!hasQuery) {
    els.resultSearchCount.textContent = "";
    els.resultSearchPrev.disabled = true;
    els.resultSearchNext.disabled = true;
    return;
  }
  if (!matchIndices.length) {
    els.resultSearchCount.textContent = "0/0";
    els.resultSearchPrev.disabled = true;
    els.resultSearchNext.disabled = true;
    return;
  }
  els.resultSearchCount.textContent = `${index + 1}/${matchIndices.length}`;
  els.resultSearchPrev.disabled = false;
  els.resultSearchNext.disabled = false;
}

function applyResultSearchMarks() {
  clearResultSearchMarks();
  const { matchIndices, index } = state.resultSearch;
  if (!matchIndices.length || index < 0) return;

  const items = buildActiveTabSearchItems();
  matchIndices.forEach((itemIdx, matchPos) => {
    const el = findSearchResultElement(items[itemIdx]);
    if (!el) return;
    el.classList.add("search-hit");
    if (matchPos === index) {
      el.classList.add("search-active");
    }
  });
}

function focusSearchMatch(itemIdx) {
  const items = buildActiveTabSearchItems();
  const item = items[itemIdx];
  if (!item) return;

  applyResultSearchMarks();
  const el = findSearchResultElement(item);
  if (el) {
    el.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
  }

  if (item.type === "row") {
    selectRow(item.rowIndex);
    applyResultSearchMarks();
    return;
  }

  const rowIndex =
    item.rowIndex != null
      ? Number(item.rowIndex)
      : el?.dataset?.index != null
        ? Number(el.dataset.index)
        : NaN;
  if (!Number.isNaN(rowIndex)) {
    selectRow(rowIndex);
  } else {
    state.activeRowIndex = null;
    syncHighlight();
  }
  applyResultSearchMarks();
}

function runResultSearch(step = 0) {
  const query = els.resultSearchInput.value.trim();
  const pageData = state.pages[state.currentPage];
  const isNewQuery = query !== state.resultSearch.query;

  state.resultSearch.query = query;

  if (!query) {
    state.resultSearch.matchIndices = [];
    state.resultSearch.index = -1;
    clearResultSearchMarks();
    updateResultSearchCount();
    return;
  }

  const matches = computeSearchMatchIndices(query, pageData);
  state.resultSearch.matchIndices = matches;

  if (!matches.length) {
    state.resultSearch.index = -1;
    clearResultSearchMarks();
    updateResultSearchCount();
    return;
  }

  if (step === 0) {
    state.resultSearch.index = 0;
  } else if (isNewQuery || state.resultSearch.index < 0) {
    state.resultSearch.index = step > 0 ? 0 : matches.length - 1;
  } else {
    let next = state.resultSearch.index + step;
    if (next < 0) next = matches.length - 1;
    if (next >= matches.length) next = 0;
    state.resultSearch.index = next;
  }

  updateResultSearchCount();
  focusSearchMatch(matches[state.resultSearch.index]);
}

function refreshResultSearchAfterRender() {
  const query = state.resultSearch.query.trim();
  if (!query) {
    updateResultSearchCount();
    return;
  }

  const matches = computeSearchMatchIndices(query);
  state.resultSearch.matchIndices = matches;

  if (!matches.length) {
    state.resultSearch.index = -1;
    clearResultSearchMarks();
  } else {
    if (state.resultSearch.index < 0 || state.resultSearch.index >= matches.length) {
      state.resultSearch.index = 0;
    }
    applyResultSearchMarks();
  }
  updateResultSearchCount();
}

function resetResultSearch() {
  state.resultSearch.query = "";
  state.resultSearch.matchIndices = [];
  state.resultSearch.index = -1;
  if (els.resultSearchInput) els.resultSearchInput.value = "";
  clearResultSearchMarks();
  updateResultSearchCount();
}

function initResultSearchControls() {
  els.resultSearchBtn.addEventListener("click", () => runResultSearch(0));
  els.resultSearchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runResultSearch(0);
    }
  });
  els.resultSearchPrev.addEventListener("click", () => runResultSearch(-1));
  els.resultSearchNext.addEventListener("click", () => runResultSearch(1));
  initExportMenu();
  updateResultSearchCount();
}

function revokeFileUrl() {
  if (state.fileUrl) {
    URL.revokeObjectURL(state.fileUrl);
    state.fileUrl = null;
  }
}

function clearPdfPageCache() {
  pdfPageCache.clear();
  pdfPageInflight.clear();
  clearTileCache();
}

function rememberPdfPageCache(pageIndex, entry) {
  if (pdfPageCache.has(pageIndex)) pdfPageCache.delete(pageIndex);
  pdfPageCache.set(pageIndex, entry);
  while (pdfPageCache.size > PDF_PAGE_CACHE_MAX) {
    const oldest = pdfPageCache.keys().next().value;
    pdfPageCache.delete(oldest);
  }
}

function buildOverviewThumbFromSource(source, nw, nh) {
  const cw = LOCATION_OVERVIEW_WIDTH;
  const ch = LOCATION_OVERVIEW_HEIGHT;
  const thumb = document.createElement("canvas");
  thumb.width = cw;
  thumb.height = ch;
  const ctx = thumb.getContext("2d", { alpha: false });
  ctx.fillStyle = "#f3f4f6";
  ctx.fillRect(0, 0, cw, ch);
  const { ox, oy, dw, dh } = getOverviewContentRect(nw, nh, cw, ch);
  ctx.fillStyle = "#fff";
  ctx.fillRect(ox, oy, dw, dh);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "low";
  ctx.drawImage(source, ox, oy, dw, dh);
  return thumb;
}

/**
 * 栅格化 PDF 预览页并缓存（降采样，不改动预览 canvas）。
 * 逻辑尺寸仍为 150DPI，用于 bbox 对齐；屏幕像素受 PREVIEW_MAX_EDGE 限制。
 */
async function ensurePdfPageCached(pageIndex) {
  if (pdfPageCache.has(pageIndex)) {
    const hit = pdfPageCache.get(pageIndex);
    rememberPdfPageCache(pageIndex, hit);
    return hit;
  }
  if (pdfPageInflight.has(pageIndex)) {
    return pdfPageInflight.get(pageIndex);
  }

  const task = (async () => {
    const canvas = document.createElement("canvas");
    const dim = await renderPdfPageToCanvas(pageIndex, canvas, { forPreview: true });
    const thumb = buildOverviewThumbFromSource(
      canvas,
      dim.naturalWidth,
      dim.naturalHeight
    );
    const entry = {
      canvas,
      thumb,
      naturalWidth: dim.naturalWidth,
      naturalHeight: dim.naturalHeight,
      previewWidth: dim.previewWidth,
      previewHeight: dim.previewHeight,
    };
    rememberPdfPageCache(pageIndex, entry);
    return entry;
  })().finally(() => {
    pdfPageInflight.delete(pageIndex);
  });

  pdfPageInflight.set(pageIndex, task);
  return task;
}

/** 将缓存的降采样页绘制到预览 canvas */
async function presentPdfPage(pageIndex) {
  const entry = await ensurePdfPageCached(pageIndex);
  const canvas = els.previewCanvas;
  if (canvas.width !== entry.previewWidth || canvas.height !== entry.previewHeight) {
    canvas.width = entry.previewWidth;
    canvas.height = entry.previewHeight;
  }
  const ctx = canvas.getContext("2d", { alpha: false });
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.drawImage(entry.canvas, 0, 0);
  return {
    naturalWidth: entry.naturalWidth,
    naturalHeight: entry.naturalHeight,
    previewWidth: entry.previewWidth,
    previewHeight: entry.previewHeight,
  };
}

/** 写入页的逻辑尺寸与预览尺寸 */
function applyPageDimensions(page, dim) {
  if (!page || !dim) return;
  page.naturalWidth = dim.naturalWidth;
  page.naturalHeight = dim.naturalHeight;
  if (dim.previewWidth && dim.previewHeight) {
    page.previewWidth = dim.previewWidth;
    page.previewHeight = dim.previewHeight;
  } else {
    page.previewWidth = dim.naturalWidth;
    page.previewHeight = dim.naturalHeight;
  }
}

function markViewerInteracting(ms = 500) {
  viewerInteractUntil = performance.now() + ms;
}

function isViewerInteracting() {
  return performance.now() < viewerInteractUntil;
}

/** 预取当前页相邻页；交互中延后，避免缩放卡顿 */
function prefetchNeighborPdfPages(pageArrayIndex) {
  const targets = [pageArrayIndex - 1, pageArrayIndex + 1]
    .filter((i) => i >= 0 && i < state.pages.length)
    .map((i) => state.pages[i].pageIndex)
    .filter((pageIndex) => !pdfPageCache.has(pageIndex) && !pdfPageInflight.has(pageIndex));

  if (!targets.length) return;

  const run = () => {
    if (isViewerInteracting()) {
      window.setTimeout(run, 300);
      return;
    }
    for (const pageIndex of targets) {
      if (pdfPageCache.has(pageIndex) || pdfPageInflight.has(pageIndex)) continue;
      void ensurePdfPageCached(pageIndex).catch(() => {});
    }
  };

  if (typeof requestIdleCallback === "function") {
    requestIdleCallback(run, { timeout: 2000 });
  } else {
    window.setTimeout(run, 200);
  }
}

function refreshViewerWrapSize() {
  const wrap = els.viewerWrap.getBoundingClientRect();
  viewerWrapSize = { width: wrap.width, height: wrap.height };
  return viewerWrapSize;
}

function getViewerWrapSize() {
  if (viewerWrapSize.width > 0 && viewerWrapSize.height > 0) {
    return viewerWrapSize;
  }
  return refreshViewerWrapSize();
}

async function loadPdfDocument(file) {
  const data = await file.arrayBuffer();
  return pdfjsLib.getDocument({ data }).promise;
}

function getPdfDpi() {
  const dpi = Number(els.pdfDpi.value);
  return Number.isFinite(dpi) && dpi > 0 ? dpi : 150;
}

function resolvePdfPageIndices(pdfDoc) {
  const requested = parsePagesInput("");
  const total = pdfDoc.numPages;
  if (!requested) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  const invalid = requested.filter((p) => p < 1 || p > total);
  if (invalid.length) {
    throw new Error(`页码 ${invalid.join(",")} 超出范围（PDF 共 ${total} 页）`);
  }
  return [...new Set(requested)].sort((a, b) => a - b);
}

/**
 * 将 PDF 页渲染到 canvas。
 * - forPreview=true：按 PREVIEW_MAX_EDGE 降采样，intent=display（快）
 * - forPreview=false：按配置 DPI 全尺寸，intent=print（导出/对齐用）
 * 返回的 naturalWidth/Height 始终是 150DPI 逻辑尺寸，供 bbox 对齐。
 */
async function renderPdfPageToCanvas(pageIndex, canvas, { forPreview = false } = {}) {
  if (!state.pdfDoc) {
    throw new Error("PDF 未加载");
  }

  const dpi = getPdfDpi();
  const page = await state.pdfDoc.getPage(pageIndex);
  const fullViewport = page.getViewport({ scale: dpi / 72 });
  const naturalWidth = Math.round(fullViewport.width);
  const naturalHeight = Math.round(fullViewport.height);

  let viewport = fullViewport;
  if (forPreview) {
    const edge = Math.max(naturalWidth, naturalHeight);
    if (edge > PREVIEW_MAX_EDGE) {
      const s = PREVIEW_MAX_EDGE / edge;
      viewport = page.getViewport({ scale: (dpi / 72) * s });
    }
  }

  const previewWidth = Math.round(viewport.width);
  const previewHeight = Math.round(viewport.height);
  canvas.width = previewWidth;
  canvas.height = previewHeight;

  const ctx = canvas.getContext("2d", { alpha: false });
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = "#FFFFFF";
  ctx.fillRect(0, 0, previewWidth, previewHeight);
  ctx.imageSmoothingEnabled = forPreview;

  await page.render({
    canvasContext: ctx,
    viewport,
    intent: forPreview ? "display" : "print",
    background: "#FFFFFF",
  }).promise;

  return { naturalWidth, naturalHeight, previewWidth, previewHeight };
}

function isPdfPreviewActive() {
  return Boolean(
    state.pdfDoc &&
      els.previewCanvas &&
      !els.previewCanvas.classList.contains("hidden") &&
      els.viewerPlaceholder?.classList.contains("hidden")
  );
}

function isPdfRenderCancelled(err) {
  if (!err) return false;
  const name = String(err.name || "");
  const msg = String(err.message || "").toLowerCase();
  return name === "RenderingCancelledException" || msg.includes("cancel");
}

function tileKey(pageIndex, level, col, row) {
  return `${pageIndex}:${level}:${col}:${row}`;
}

function pickTileLevel(viewScale) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const need = viewScale * dpr;
  if (need < 1 / DETAIL_NEED_UPSCALE) return 0;
  for (const level of TILE_LEVELS) {
    if (level + 0.01 >= need) return level;
  }
  return TILE_LEVELS[TILE_LEVELS.length - 1];
}

function getTileLayoutRect(level, col, row, layoutW, layoutH) {
  const step = TILE_SIZE / level;
  const x1 = col * step;
  const y1 = row * step;
  const x2 = Math.min(layoutW, x1 + step);
  const y2 = Math.min(layoutH, y1 + step);
  return { x1, y1, x2, y2, w: x2 - x1, h: y2 - y1 };
}

function getVisibleLayoutRect() {
  const layout = getLayoutSize();
  if (!layout) return null;
  const wrap = getViewerWrapSize();
  const { scale, panX, panY } = state.view;
  if (scale <= 0 || wrap.width < 8 || wrap.height < 8) return null;
  return {
    x1: -panX / scale,
    y1: -panY / scale,
    x2: (wrap.width - panX) / scale,
    y2: (wrap.height - panY) / scale,
    layoutW: layout.naturalWidth,
    layoutH: layout.naturalHeight,
  };
}

function layoutRectsIntersect(a, b, pad = 0) {
  return (
    a.x1 < b.x2 + pad &&
    a.x2 > b.x1 - pad &&
    a.y1 < b.y2 + pad &&
    a.y2 > b.y1 - pad
  );
}

function getTileIndexRange(level, vis, ring = 0) {
  const step = TILE_SIZE / level;
  const cols = Math.max(1, Math.ceil((vis.layoutW * level) / TILE_SIZE));
  const rows = Math.max(1, Math.ceil((vis.layoutH * level) / TILE_SIZE));
  const c0 = Math.max(0, Math.floor(vis.x1 / step) - ring);
  const r0 = Math.max(0, Math.floor(vis.y1 / step) - ring);
  const c1 = Math.min(cols - 1, Math.floor((vis.x2 - 1e-6) / step) + ring);
  const r1 = Math.min(rows - 1, Math.floor((vis.y2 - 1e-6) / step) + ring);
  return { c0, r0, c1, r1, cols, rows };
}

function rememberTileCache(key, entry) {
  if (tileCache.has(key)) tileCache.delete(key);
  tileCache.set(key, entry);
  while (tileCache.size > TILE_CACHE_MAX) {
    const oldestKey = tileCache.keys().next().value;
    const oldest = tileCache.get(oldestKey);
    tileCache.delete(oldestKey);
    oldest?.canvas?.remove();
  }
}

function detachTileLayerDom() {
  els.tileLayer?.replaceChildren();
}

function hideTileLayer() {
  els.tileLayer?.classList.add("hidden");
  els.tileLayer?.setAttribute("aria-hidden", "true");
}

function showTileLayer() {
  els.tileLayer?.classList.remove("hidden");
  els.tileLayer?.setAttribute("aria-hidden", "false");
}

function cancelTileTask(task) {
  if (!task) return;
  try {
    task.cancel();
  } catch (_) {
    /* ignore */
  }
}

function clearTileJobs() {
  if (tileFetchTimer) {
    clearTimeout(tileFetchTimer);
    tileFetchTimer = 0;
  }
  tileQueue = [];
  for (const task of tileInflight.values()) cancelTileTask(task);
  tileInflight.clear();
  tileWorkers = 0;
}

function clearTileCache() {
  tileGen += 1;
  clearTileJobs();
  for (const entry of tileCache.values()) {
    entry.canvas?.remove();
  }
  tileCache.clear();
  detachTileLayerDom();
  hideTileLayer();
}

function attachTileCanvas(entry) {
  const layer = els.tileLayer;
  if (!layer || !entry?.canvas) return;
  const canvas = entry.canvas;
  canvas.style.left = `${entry.x}px`;
  canvas.style.top = `${entry.y}px`;
  canvas.style.width = `${entry.w}px`;
  canvas.style.height = `${entry.h}px`;
  canvas.style.zIndex = String(entry.level);
  canvas.dataset.tile = entry.key;
  canvas.dataset.page = String(entry.pageIndex);
  canvas.dataset.level = String(entry.level);
  if (canvas.parentNode !== layer) layer.appendChild(canvas);
}

function collectTileKeys(pageIndex, level, range) {
  const keys = [];
  if (range.c1 < range.c0 || range.r1 < range.r0) return keys;
  for (let row = range.r0; row <= range.r1; row += 1) {
    for (let col = range.c0; col <= range.c1; col += 1) {
      keys.push({
        key: tileKey(pageIndex, level, col, row),
        pageIndex,
        level,
        col,
        row,
      });
    }
  }
  return keys;
}

function syncTileLayerDom(pageIndex, level, vis) {
  const layer = els.tileLayer;
  if (!layer) return;
  if (level <= 0) {
    detachTileLayerDom();
    hideTileLayer();
    return;
  }
  showTileLayer();
  const pad = TILE_SIZE / Math.max(level, 1);
  const keep = new Set();
  for (const entry of tileCache.values()) {
    if (entry.pageIndex !== pageIndex) continue;
    if (entry.level > level) continue;
    const rect = { x1: entry.x, y1: entry.y, x2: entry.x + entry.w, y2: entry.y + entry.h };
    if (!layoutRectsIntersect(rect, vis, pad)) continue;
    attachTileCanvas(entry);
    keep.add(entry.key);
  }
  for (const node of [...layer.children]) {
    const key = node.dataset?.tile;
    if (!key || !keep.has(key)) node.remove();
  }
  for (const key of keep) {
    const entry = tileCache.get(key);
    if (!entry) continue;
    tileCache.delete(key);
    tileCache.set(key, entry);
  }
}

function enqueueTileJob(job, priority) {
  if (tileCache.has(job.key) || tileInflight.has(job.key)) return;
  const existing = tileQueue.find((item) => item.key === job.key);
  if (existing) {
    existing.priority = Math.min(existing.priority, priority);
    return;
  }
  tileQueue.push({ ...job, priority });
}

function isTileJobWanted(job, pageIndex, level, prefetchKeys) {
  if (job.pageIndex !== pageIndex || job.level !== level) return false;
  return prefetchKeys.has(job.key);
}

function cancelUnwantedTileJobs(pageIndex, level, prefetchKeys) {
  tileQueue = tileQueue.filter((job) => isTileJobWanted(job, pageIndex, level, prefetchKeys));
  for (const [key, task] of [...tileInflight.entries()]) {
    const parts = key.split(":");
    const jobPage = Number(parts[0]);
    const jobLevel = Number(parts[1]);
    if (jobPage !== pageIndex || jobLevel !== level || !prefetchKeys.has(key)) {
      cancelTileTask(task);
      tileInflight.delete(key);
    }
  }
}

function scheduleTileSync() {
  if (tileSyncRaf) return;
  tileSyncRaf = requestAnimationFrame(() => {
    tileSyncRaf = 0;
    syncTileLayer();
  });
}

function syncTileLayer() {
  if (!isPdfPreviewActive()) {
    detachTileLayerDom();
    hideTileLayer();
    clearTileJobs();
    return;
  }
  const pageIndex = state.pages[state.currentPage]?.pageIndex;
  const vis = getVisibleLayoutRect();
  if (!pageIndex || !vis) {
    detachTileLayerDom();
    hideTileLayer();
    return;
  }
  const level = pickTileLevel(state.view.scale);
  syncTileLayerDom(pageIndex, level, vis);
  if (tileFetchTimer) clearTimeout(tileFetchTimer);
  tileFetchTimer = window.setTimeout(() => {
    tileFetchTimer = 0;
    fetchVisibleTiles(pageIndex, level, vis);
  }, TILE_FETCH_DEBOUNCE_MS);
}

function fetchVisibleTiles(pageIndex, level, vis) {
  if (!isPdfPreviewActive() || level <= 0) {
    cancelUnwantedTileJobs(-1, -1, new Set());
    return;
  }
  if (state.pages[state.currentPage]?.pageIndex !== pageIndex) return;
  if (pickTileLevel(state.view.scale) !== level) return;

  const visibleKeys = collectTileKeys(pageIndex, level, getTileIndexRange(level, vis, 0));
  const prefetchList = collectTileKeys(
    pageIndex,
    level,
    getTileIndexRange(level, vis, TILE_PREFETCH_RING)
  );
  const prefetchKeys = new Set(prefetchList.map((item) => item.key));
  cancelUnwantedTileJobs(pageIndex, level, prefetchKeys);

  const visibleSet = new Set(visibleKeys.map((item) => item.key));
  for (const job of visibleKeys) enqueueTileJob(job, 0);
  for (const job of prefetchList) {
    if (!visibleSet.has(job.key)) enqueueTileJob(job, 1);
  }
  pumpTileQueue();
}

function pumpTileQueue() {
  tileQueue.sort((a, b) => a.priority - b.priority);
  while (tileWorkers < TILE_MAX_CONCURRENT && tileQueue.length) {
    const job = tileQueue.shift();
    if (!job || tileCache.has(job.key) || tileInflight.has(job.key)) continue;
    const pageIndex = state.pages[state.currentPage]?.pageIndex;
    const level = pickTileLevel(state.view.scale);
    if (job.pageIndex !== pageIndex || job.level !== level) continue;
    tileWorkers += 1;
    void renderTileJob(job).finally(() => {
      tileWorkers = Math.max(0, tileWorkers - 1);
      pumpTileQueue();
    });
  }
}

async function renderTileJob(job) {
  const gen = tileGen;
  const layout = getLayoutSize();
  const logical = getLogicalSize();
  if (!layout || !logical || !state.pdfDoc) return;

  const rect = getTileLayoutRect(job.level, job.col, job.row, layout.naturalWidth, layout.naturalHeight);
  if (rect.w < 1 || rect.h < 1) return;

  const layoutToLogicalX = logical.naturalWidth / layout.naturalWidth;
  const layoutToLogicalY = logical.naturalHeight / layout.naturalHeight;
  const visLogX = rect.x1 * layoutToLogicalX;
  const visLogY = rect.y1 * layoutToLogicalY;
  const visLogW = rect.w * layoutToLogicalX;
  const visLogH = rect.h * layoutToLogicalY;

  let pixelW = Math.max(1, Math.round(rect.w * job.level));
  let pixelH = Math.max(1, Math.round(rect.h * job.level));
  const dpi = getPdfDpi();
  let pdfScale = (pixelW * dpi) / (visLogW * 72);
  const maxPdfScale = (dpi / 72) * DETAIL_MAX_SCALE_VS_DPI;
  if (pdfScale > maxPdfScale) {
    pdfScale = maxPdfScale;
    pixelW = Math.max(1, Math.round((visLogW * pdfScale * 72) / dpi));
    pixelH = Math.max(1, Math.round((visLogH * pdfScale * 72) / dpi));
  }

  let page;
  try {
    page = await state.pdfDoc.getPage(job.pageIndex);
  } catch (err) {
    console.warn("[pdf tile] getPage", err);
    return;
  }
  if (gen !== tileGen || !isPdfPreviewActive()) return;

  const viewport = page.getViewport({ scale: pdfScale });
  const srcX = (visLogX / logical.naturalWidth) * viewport.width;
  const srcY = (visLogY / logical.naturalHeight) * viewport.height;
  const srcW = (visLogW / logical.naturalWidth) * viewport.width;
  const srcH = (visLogH / logical.naturalHeight) * viewport.height;
  if (srcW < 1 || srcH < 1) return;

  const canvas = document.createElement("canvas");
  canvas.className = "pdf-tile";
  canvas.width = pixelW;
  canvas.height = pixelH;
  const ctx = canvas.getContext("2d", { alpha: false });
  ctx.imageSmoothingEnabled = false;
  ctx.fillStyle = "#FFFFFF";
  ctx.fillRect(0, 0, pixelW, pixelH);

  const task = page.render({
    canvasContext: ctx,
    viewport,
    transform: [
      pixelW / srcW,
      0,
      0,
      pixelH / srcH,
      -srcX * (pixelW / srcW),
      -srcY * (pixelH / srcH),
    ],
    intent: "display",
    background: "#FFFFFF",
  });
  tileInflight.set(job.key, task);

  try {
    await task.promise;
  } catch (err) {
    if (isPdfRenderCancelled(err)) return;
    console.warn("[pdf tile] render", err);
    return;
  } finally {
    tileInflight.delete(job.key);
  }

  if (gen !== tileGen) return;
  const entry = {
    key: job.key,
    pageIndex: job.pageIndex,
    level: job.level,
    col: job.col,
    row: job.row,
    x: rect.x1,
    y: rect.y1,
    w: rect.w,
    h: rect.h,
    canvas,
  };
  rememberTileCache(job.key, entry);
  if (
    isPdfPreviewActive() &&
    state.pages[state.currentPage]?.pageIndex === job.pageIndex &&
    pickTileLevel(state.view.scale) >= job.level
  ) {
    const vis = getVisibleLayoutRect();
    if (vis && layoutRectsIntersect({ x1: entry.x, y1: entry.y, x2: entry.x + entry.w, y2: entry.y + entry.h }, vis, 1)) {
      showTileLayer();
      attachTileCanvas(entry);
    }
  }
}

function canvasToPngBlob(canvas) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (blob) resolve(blob);
        else reject(new Error("PNG 导出失败"));
      },
      "image/png"
    );
  });
}

async function pdfPageToPngFile(pageIndex, filenameStem) {
  const exportCanvas = document.createElement("canvas");
  const dim = await renderPdfPageToCanvas(pageIndex, exportCanvas, { forPreview: false });
  const blob = await canvasToPngBlob(exportCanvas);
  const name = `${filenameStem}_page_${String(pageIndex).padStart(3, "0")}.png`;
  return {
    file: new File([blob], name, { type: "image/png", lastModified: Date.now() }),
    naturalWidth: dim.naturalWidth,
    naturalHeight: dim.naturalHeight,
  };
}

async function renderPdfPage(pageIndex) {
  return presentPdfPage(pageIndex);
}

async function renderImagePreview(file) {
  revokeFileUrl();
  state.fileUrl = URL.createObjectURL(file);
  const img = els.previewImg;
  img.src = state.fileUrl;
  await new Promise((resolve, reject) => {
    img.onload = resolve;
    img.onerror = reject;
  });
  return {
    naturalWidth: img.naturalWidth,
    naturalHeight: img.naturalHeight,
  };
}

function renderRegionTabs(pageData) {
  const counts = countRowsByRegion(pageData);

  els.regionTabs.innerHTML = "";
  REGION_TABS.forEach((tab) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "region-tab" + (state.currentRegionTab === tab.id ? " active" : "");
    btn.dataset.region = tab.id;
    btn.innerHTML = `${tab.label}<span class="region-tab-count">(${counts[tab.id] || 0})</span>`;
    btn.addEventListener("click", () => switchRegionTab(tab.id));
    els.regionTabs.appendChild(btn);
  });
}

function switchRegionTab(tabId) {
  if (!REGION_TAB_BY_ID[tabId] || state.currentRegionTab === tabId) return;
  state.currentRegionTab = tabId;
  state.activeRowIndex = null;

  const page = state.pages[state.currentPage];
  if (!page) return;

  renderRegionTabs(page);
  renderResultList(page);
  drawBboxes(page);
  if (state.resultSearch.query.trim()) {
    runResultSearch(0);
  } else {
    refreshResultSearchAfterRender();
  }
}

async function previewSelectedFile(file) {
  pageSwitchSeq += 1;
  clearPdfPageCache();
  state.pages = [];
  state.currentPage = 0;
  state.currentRegionTab = "drawing";
  state.pdfDoc = null;
  state.activeRowIndex = null;
  els.bboxLayer.innerHTML = "";
  els.pageTabs.classList.add("hidden");

  if (isPdfFile(file)) {
    state.pdfDoc = await loadPdfDocument(file);
    const pageIndices = resolvePdfPageIndices(state.pdfDoc);
    state.pages = pageIndices.map((pageIndex) => createEmptyPage(pageIndex));

    showMedia("pdf");
    const first = state.pages[0];
    const dim = await renderPdfPage(first.pageIndex);
    applyPageDimensions(first, dim);
    renderPageTabs();
    renderRegionTabs(first);
    renderResultList(first);
    prefetchNeighborPdfPages(0);
  } else {
    showMedia("image");
    const dim = await renderImagePreview(file);
    state.pages = [createEmptyPage(1)];
    applyPageDimensions(state.pages[0], dim);
    renderRegionTabs(state.pages[0]);
    renderResultList(state.pages[0]);
  }

  overviewNeedsFullRefresh = true;
  requestAnimationFrame(() => {
    refreshViewerWrapSize();
    fitViewToWrap();
  });
}

/** 逻辑尺寸（150DPI / 原图像素），用于 bbox、概览坐标 */
function getLogicalSize() {
  const page = state.pages[state.currentPage];
  if (page?.naturalWidth && page?.naturalHeight) {
    return { naturalWidth: page.naturalWidth, naturalHeight: page.naturalHeight };
  }
  const img = els.previewImg;
  if (!img.classList.contains("hidden") && img.naturalWidth) {
    return { naturalWidth: img.naturalWidth, naturalHeight: img.naturalHeight };
  }
  const canvas = els.previewCanvas;
  if (!canvas.classList.contains("hidden") && canvas.width) {
    return { naturalWidth: canvas.width, naturalHeight: canvas.height };
  }
  return null;
}

/**
 * 布局尺寸（屏幕预览像素）。PDF 降采样后远小于逻辑尺寸，
 * 用它做 viewer 宽高可避免超大合成层导致缩放卡顿。
 */
function getLayoutSize() {
  const page = state.pages[state.currentPage];
  if (page?.previewWidth && page?.previewHeight) {
    return { naturalWidth: page.previewWidth, naturalHeight: page.previewHeight };
  }
  return getLogicalSize();
}

/** @deprecated 兼容旧调用：默认返回逻辑尺寸 */
function getNaturalSize() {
  return getLogicalSize();
}

function syncViewerDimensions() {
  const size = getLayoutSize();
  if (!size) return;
  els.viewer.style.width = `${size.naturalWidth}px`;
  els.viewer.style.height = `${size.naturalHeight}px`;
}

function logicalToLayoutScale() {
  const logical = getLogicalSize();
  const layout = getLayoutSize();
  if (!logical || !layout) return { sx: 1, sy: 1 };
  return {
    sx: layout.naturalWidth / logical.naturalWidth,
    sy: layout.naturalHeight / logical.naturalHeight,
  };
}

function clampZoom(scale) {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, scale));
}

function applyViewTransform({ syncOverview = false } = {}) {
  const { scale, panX, panY } = state.view;
  els.viewerStage.style.transform = `translate3d(${panX}px, ${panY}px, 0) scale(${scale})`;
  els.zoomLabel.textContent = `${Math.round(scale * 100)}%`;
  if (syncOverview) {
    updateLocationOverview({ full: overviewNeedsFullRefresh });
  } else {
    scheduleLocationOverviewUpdate();
  }
  if (isPdfPreviewActive()) {
    scheduleTileSync();
  } else {
    detachTileLayerDom();
    hideTileLayer();
    clearTileJobs();
  }
}

function scheduleLocationOverviewUpdate() {
  if (overviewUpdateRaf) return;
  overviewUpdateRaf = requestAnimationFrame(() => {
    overviewUpdateRaf = 0;
    updateLocationOverview({ full: overviewNeedsFullRefresh });
  });
}

function resetViewState() {
  state.view.scale = 1;
  state.view.panX = 0;
  state.view.panY = 0;
  overviewNeedsFullRefresh = true;
  applyViewTransform({ syncOverview: true });
}

function fitViewToWrap() {
  const size = getLayoutSize();
  if (!size) return;
  syncViewerDimensions();

  const wrap = refreshViewerWrapSize();
  const padding = 32;
  const scaleX = (wrap.width - padding) / size.naturalWidth;
  const scaleY = (wrap.height - padding) / size.naturalHeight;
  const scale = clampZoom(Math.min(scaleX, scaleY, 1));

  state.view.scale = scale;
  state.view.panX = (wrap.width - size.naturalWidth * scale) / 2;
  state.view.panY = (wrap.height - size.naturalHeight * scale) / 2;
  applyViewTransform({ syncOverview: true });
}

function zoomAt(newScale, mx, my) {
  const { scale, panX, panY } = state.view;
  const contentX = (mx - panX) / scale;
  const contentY = (my - panY) / scale;
  state.view.scale = clampZoom(newScale);
  state.view.panX = mx - contentX * state.view.scale;
  state.view.panY = my - contentY * state.view.scale;
  markViewerInteracting();
  applyViewTransform();
}

function zoomByStep(factor) {
  const wrap = getViewerWrapSize();
  zoomAt(state.view.scale * factor, wrap.width / 2, wrap.height / 2);
}

function initViewerControls() {
  els.zoomIn.addEventListener("click", () => zoomByStep(ZOOM_STEP));
  els.zoomOut.addEventListener("click", () => zoomByStep(1 / ZOOM_STEP));
  els.zoomFit.addEventListener("click", () => fitViewToWrap());

  els.viewerWrap.addEventListener(
    "wheel",
    (e) => {
      if (!getNaturalSize()) return;
      e.preventDefault();
      markViewerInteracting();
      const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
      if (!pendingWheelZoom) {
        pendingWheelZoom = { clientX: e.clientX, clientY: e.clientY, factor: 1 };
      } else {
        pendingWheelZoom.clientX = e.clientX;
        pendingWheelZoom.clientY = e.clientY;
      }
      pendingWheelZoom.factor *= factor;
      // 限制单帧累积，避免滚轮过快导致跳跃过大
      pendingWheelZoom.factor = Math.min(4, Math.max(0.25, pendingWheelZoom.factor));
      if (zoomWheelRaf) return;
      zoomWheelRaf = requestAnimationFrame(() => {
        zoomWheelRaf = 0;
        const pending = pendingWheelZoom;
        pendingWheelZoom = null;
        if (!pending) return;
        const rect = els.viewerWrap.getBoundingClientRect();
        viewerWrapSize = { width: rect.width, height: rect.height };
        zoomAt(
          state.view.scale * pending.factor,
          pending.clientX - rect.left,
          pending.clientY - rect.top
        );
      });
    },
    { passive: false }
  );

  els.bboxLayer.addEventListener("mousedown", (e) => {
    if (e.target.closest("g[data-index], .bbox")) {
      e.stopPropagation();
    }
  });
  els.bboxLayer.addEventListener("click", (e) => {
    const g = e.target.closest("g[data-index]");
    if (!g) return;
    e.preventDefault();
    e.stopPropagation();
    const index = Number(g.getAttribute("data-index"));
    if (!Number.isNaN(index)) {
      selectRow(index, { fromBbox: true });
    }
  });

  els.previewImg.addEventListener("dragstart", (e) => {
    e.preventDefault();
  });

  els.viewerWrap.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || !getNaturalSize()) return;
    if (e.target.closest("#bboxLayer g[data-index], #bboxLayer .bbox")) return;
    // 位置概览有独立点击/拖动逻辑，勿抢成主视图平移
    if (e.target.closest("#locationOverview")) return;
    // 阻止图片原生拖拽（否则会出现禁止图标且无法平移）
    e.preventDefault();
    state.panSession = {
      startX: e.clientX,
      startY: e.clientY,
      startPanX: state.view.panX,
      startPanY: state.view.panY,
      active: false,
      moved: false,
      timer: window.setTimeout(() => {
        if (state.panSession && !state.panSession.moved) {
          state.panSession.active = true;
          els.viewerWrap.classList.add("is-panning");
        }
      }, PAN_HOLD_MS),
    };
    els.viewerWrap.classList.add("is-pan-ready");
  });

  window.addEventListener("mousemove", (e) => {
    const session = state.panSession;
    if (!session || e.buttons !== 1) return;

    const dx = e.clientX - session.startX;
    const dy = e.clientY - session.startY;

    if (!session.active && (Math.abs(dx) > PAN_MOVE_THRESHOLD || Math.abs(dy) > PAN_MOVE_THRESHOLD)) {
      session.moved = true;
      window.clearTimeout(session.timer);
      session.active = true;
      els.viewerWrap.classList.add("is-panning");
      els.viewerWrap.classList.remove("is-pan-ready");
    }

    if (session.active) {
      state.view.panX = session.startPanX + dx;
      state.view.panY = session.startPanY + dy;
      markViewerInteracting();
      applyViewTransform();
    }
  });

  window.addEventListener("mouseup", () => {
    if (!state.panSession) return;
    window.clearTimeout(state.panSession.timer);
    state.panSession = null;
    els.viewerWrap.classList.remove("is-panning", "is-pan-ready");
    // 松手后同步一次概览，保证位置准确
    updateLocationOverview({ full: false });
  });
}

function showMedia(type) {
  els.previewImg.classList.toggle("hidden", type !== "image");
  els.previewCanvas.classList.toggle("hidden", type !== "pdf");
  els.viewerPlaceholder.classList.add("hidden");
  if (type !== "pdf") {
    detachTileLayerDom();
    hideTileLayer();
    clearTileJobs();
  }
}

function clearViewer() {
  detachTileLayerDom();
  hideTileLayer();
  clearTileJobs();
  els.bboxLayer.innerHTML = "";
  els.previewImg.classList.add("hidden");
  els.previewCanvas.classList.add("hidden");
  els.viewer.style.width = "";
  els.viewer.style.height = "";
  els.viewerPlaceholder.classList.remove("hidden");
  locationOverviewThumbKey = "";
  overviewNeedsFullRefresh = true;
  overviewViewportEl = null;
  overviewMarkerEl = null;
  overviewPanSession = null;
  els.locationOverviewFrame?.classList.remove("is-dragging-viewport");
  resetViewState();
}

function drawBboxes(pageData) {
  const svg = els.bboxLayer;
  const logical = getLogicalSize();
  if (!logical || !pageData) {
    svg.replaceChildren();
    overviewNeedsFullRefresh = true;
    updateLocationOverview({ full: true });
    return;
  }

  syncViewerDimensions();
  const nw = logical.naturalWidth;
  const nh = logical.naturalHeight;

  // viewBox 用逻辑坐标，SVG 拉伸到预览布局尺寸，框与底图对齐
  svg.setAttribute("viewBox", `0 0 ${nw} ${nh}`);
  svg.setAttribute("preserveAspectRatio", "none");

  const frag = document.createDocumentFragment();
  if (state.currentRegionTab !== "drawing") {
    drawTextAreaRegionOutlines(frag, pageData, state.currentRegionTab, nw, nh);
  }

  getVisibleRows(pageData).forEach((row) => {
    if (!row.detection_box) return;
    appendBboxGroup(frag, row.detection_box, {
      dataKey: String(row.index),
      label: String(row.index),
      extraClass: state.currentRegionTab === "drawing" ? "source-ocr" : "source-text",
      filtered: Boolean(row.artifact_tag),
      active: state.activeRowIndex === row.index,
      onEnter: () => highlightRow(row.index, true),
      onLeave: () => highlightRow(row.index, false),
    });
  });
  svg.replaceChildren(frag);
  overviewNeedsFullRefresh = true;
  updateLocationOverview({ full: true });
}

function drawTextAreaRegionOutlines(parent, pageData, regionId, imgW, imgH) {
  const raw = pageData?.textAreaRegions?.[regionId];
  if (!raw) return;
  const boxes = Array.isArray(raw?.[0]) ? raw : [raw];
  boxes.forEach((box, i) => {
    if (!Array.isArray(box) || box.length < 4) return;
    const px = normBoxToPixelBox(box, imgW, imgH);
    appendBboxGroup(parent, formatPixelBox(px), {
      dataKey: `region-${regionId}-${i}`,
      label: "",
      extraClass: "region-outline",
    });
  });
}

function appendBboxGroup(parent, boxStr, options = {}) {
  const box = parseBox(boxStr);
  if (!box) return;

  const x = box.x1;
  const y = box.y1;
  const w = box.x2 - box.x1;
  const h = box.y2 - box.y1;

  const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
  g.setAttribute("data-index", options.dataKey);

  const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  rect.setAttribute("x", x);
  rect.setAttribute("y", y);
  rect.setAttribute("width", w);
  rect.setAttribute("height", h);
  rect.classList.add("bbox");
  if (options.extraClass) rect.classList.add(options.extraClass);
  if (options.filtered) rect.classList.add("filtered");
  if (options.active) rect.classList.add("active");

  const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
  label.setAttribute("x", x + 2);
  label.setAttribute("y", Math.max(12, y - 4));
  label.classList.add("bbox-label");
  label.textContent = options.label || "";

  if (options.onEnter) rect.addEventListener("mouseenter", options.onEnter);
  if (options.onLeave) rect.addEventListener("mouseleave", options.onLeave);

  g.appendChild(rect);
  g.appendChild(label);
  parent.appendChild(g);
}

function renderResultList(pageData) {
  clearResultRecogPendingHint();
  const regionId = state.currentRegionTab;
  const regionLabel = getRegionTabLabel(regionId);
  const pending = isPageRecognitionPending(pageData);

  if (!pageData) {
    if (recogSession.active) {
      els.resultList.replaceChildren(createResultRecogPendingHint());
    } else {
      els.resultList.innerHTML = '<div class="placeholder">当前页无识别结果</div>';
    }
    refreshResultSearchAfterRender();
    return;
  }

  if (TABLE_REGIONS.has(regionId)) {
    els.resultList.replaceChildren();
    renderRegionTable(pageData, regionId, regionLabel);
    return;
  }

  const rows = getVisibleRows(pageData);

  if (!rows.length) {
    if (pending) {
      els.resultList.replaceChildren(createResultRecogPendingHint());
      refreshResultSearchAfterRender();
      return;
    }
    if (renderRegionFailure(pageData, regionId)) return;
    const total = pageData.rows?.length || 0;
    const hint =
      total > 0
        ? `「${regionLabel}」暂无识别结果（可切换其它区域 Tab 查看）`
        : "当前页无识别结果";
    els.resultList.innerHTML = `<div class="placeholder">${hint}</div>`;
    refreshResultSearchAfterRender();
    return;
  }

  const frag = document.createDocumentFragment();
  rows.forEach((row) => {
    const div = document.createElement("div");
    div.className = "result-row";
    div.dataset.index = String(row.index);
    if (state.activeRowIndex === row.index) div.classList.add("active");

    const isVlm = row.source === "VLM";
    const metaHtml = isVlm
      ? `<span class="badge badge-vlm">VLM 结构化</span>${
          row.summary ? ` · ${escapeHtml(row.summary)}` : ""
        }`
      : `置信度 ${(row.confidence ?? 0).toFixed(4)}${
          row.summary ? ` · ${escapeHtml(row.summary)}` : ""
        }<br />框: ${row.detection_box || "-"}${
          row.dimension_attribute_ids?.length
            ? `<br />属性ID: ${escapeHtml(row.dimension_attribute_ids.join(", "))}`
            : ""
        }`;

    div.innerHTML = `
      <div class="row-head">
        <span class="row-index">#${row.index}</span>
        ${isVlm ? '<span class="badge badge-vlm">VLM</span>' : ""}
        ${row.artifact_tag ? `<span class="badge" style="background:#f3f4f6">${row.artifact_tag}</span>` : ""}
        ${isVlm ? "" : renderAttributeBadges(row)}
      </div>
      <div class="row-content">${escapeHtml(row.content || "(空)")}</div>
      <div class="row-meta">${metaHtml}</div>
    `;

    div.addEventListener("mouseenter", () => highlightRow(row.index, true));
    div.addEventListener("mouseleave", () => highlightRow(row.index, false));
    div.addEventListener("click", () => selectRow(row.index));
    frag.appendChild(div);
  });
  els.resultList.replaceChildren(frag);
  prependResultRecogPendingIfNeeded(pageData);
  refreshResultSearchAfterRender();
}

function parseVlmJson(row) {
  if (!row?.vlm_json) return null;
  try {
    return JSON.parse(row.vlm_json);
  } catch {
    return null;
  }
}

function formatTableCell(value) {
  if (value === null || value === undefined || String(value).trim() === "") return "(空)";
  return String(value);
}

function formatTechnicalRequirementHtml(text) {
  const raw = formatTableCell(text);
  if (!raw || raw === "(空)") return escapeHtml(raw);
  // 换行位置由 VLM 返回字符串内的 \n 决定；展示用 pre-line 保留换行
  return escapeHtml(raw);
}

function collectGridColumns(items) {
  const cols = [];
  const seen = new Set();
  for (const item of items) {
    if (!item || typeof item !== "object") continue;
    for (const key of Object.keys(item)) {
      if (!isTextDisplayKey(key)) continue;
      if (!seen.has(key)) {
        seen.add(key);
        cols.push(key);
      }
    }
  }
  return cols;
}

function getRegionTableItems(pageData, regionId) {
  const bundle = pageData?.bundlesByRegion?.[regionId];
  const regionKey =
    regionId === "title_block"
      ? "title_block"
      : regionId === "revisions"
        ? "revisions"
        : regionId === "bom"
          ? "bom"
          : regionId === "technical_requirements"
            ? "technical_requirements"
            : null;

  if (regionKey && bundle) {
    const items = bundle[regionKey];
    if (regionId === "technical_requirements") {
      if (Array.isArray(items) && items.length) {
        return items.map((line) => (line == null ? "" : String(line)));
      }
      return [];
    }
    if (Array.isArray(items) && items.length) {
      return items;
    }
  }

  if (regionId === "technical_requirements") {
    return getVisibleRows(pageData)
      .map((row) => {
        const parsed = parseVlmJson(row);
        if (typeof parsed === "string") return parsed;
        return row.content || "";
      })
      .filter((line) => String(line).trim() !== "");
  }

  return getVisibleRows(pageData).map(parseVlmJson).filter(Boolean);
}

function renderRegionTable(pageData, regionId, regionLabel) {
  /** 以 rows 为准，保证表格行与 detection_box / 左侧定位框一一对应 */
  const rows = getVisibleRows(pageData);
  const pending = isPageRecognitionPending(pageData);

  if (!rows.length) {
    if (pending) {
      els.resultList.replaceChildren(createResultRecogPendingHint());
      refreshResultSearchAfterRender();
      return;
    }
    if (renderRegionFailure(pageData, regionId)) return;
    const total = pageData.rows?.length || 0;
    const hint =
      total > 0
        ? `「${regionLabel}」暂无识别结果（可切换其它区域 Tab 查看）`
        : "当前页无识别结果";
    els.resultList.innerHTML = `<div class="placeholder">${hint}</div>`;
    refreshResultSearchAfterRender();
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "result-table-wrap";

  const table = document.createElement("table");
  table.className = "result-table";

  const bindLocate = (tr, row) => {
    tr.dataset.index = String(row.index);
    if (state.activeRowIndex === row.index) tr.classList.add("active");
    if (!row.detection_box) {
      tr.classList.add("no-locate");
      tr.title = "该项无坐标，无法定位";
      return;
    }
    tr.classList.add("is-locatable");
    tr.title = "点击定位到图纸位置";
    tr.addEventListener("mouseenter", () => highlightRow(row.index, true));
    tr.addEventListener("mouseleave", () => highlightRow(row.index, false));
    tr.addEventListener("click", () => selectRow(row.index));
  };

  if (regionId === "title_block") {
    const thead = document.createElement("thead");
    thead.innerHTML = "<tr><th>属性</th><th>取值</th></tr>";
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    rows.forEach((row, index) => {
      const item = parseVlmJson(row) || {};
      const tr = document.createElement("tr");
      tr.dataset.rowIndex = String(index);
      const label = formatTableCell(item.label ?? "");
      const value = formatTableCell(item.value);
      const inferred = item.is_inferred ? '<span class="badge badge-inferred">推断</span>' : "";
      tr.innerHTML = `<td class="col-kv-label">${escapeHtml(label)}</td><td>${escapeHtml(value)}${inferred}</td>`;
      bindLocate(tr, row);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
  } else if (regionId === "technical_requirements") {
    const thead = document.createElement("thead");
    thead.innerHTML = '<tr><th class="col-seq">序号</th><th>内容</th></tr>';
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    rows.forEach((row, index) => {
      const parsed = parseVlmJson(row);
      const line =
        typeof parsed === "string"
          ? parsed
          : parsed && typeof parsed === "object"
            ? String(parsed.text ?? row.content ?? "")
            : row.content || "";
      const tr = document.createElement("tr");
      tr.dataset.rowIndex = String(index);
      tr.innerHTML = `<td class="col-seq">${index + 1}</td><td class="col-tech-content">${formatTechnicalRequirementHtml(line)}</td>`;
      bindLocate(tr, row);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
  } else {
    const items = rows.map((row) => parseVlmJson(row)).filter((it) => it && typeof it === "object");
    const columns = collectGridColumns(items.length ? items : rows.map(parseVlmJson).filter(Boolean));
    if (!columns.length) {
      // 仍按 rows 展示，避免丢定位
      const thead = document.createElement("thead");
      thead.innerHTML = "<tr><th>内容</th></tr>";
      table.appendChild(thead);
      const tbody = document.createElement("tbody");
      rows.forEach((row, index) => {
        const tr = document.createElement("tr");
        tr.dataset.rowIndex = String(index);
        tr.innerHTML = `<td>${escapeHtml(row.content || "(空)")}</td>`;
        bindLocate(tr, row);
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
    } else {
      const thead = document.createElement("thead");
      const headTr = document.createElement("tr");
      columns.forEach((col) => {
        const th = document.createElement("th");
        th.textContent = col;
        headTr.appendChild(th);
      });
      thead.appendChild(headTr);
      table.appendChild(thead);

      const tbody = document.createElement("tbody");
      rows.forEach((row, index) => {
        const item = parseVlmJson(row);
        if (!item || typeof item !== "object") {
          const tr = document.createElement("tr");
          tr.dataset.rowIndex = String(index);
          tr.innerHTML = `<td colspan="${columns.length}">${escapeHtml(row.content || "(空)")}</td>`;
          bindLocate(tr, row);
          tbody.appendChild(tr);
          return;
        }
        const tr = document.createElement("tr");
        tr.dataset.rowIndex = String(index);
        columns.forEach((col) => {
          const td = document.createElement("td");
          td.textContent = formatTableCell(item[col]);
          tr.appendChild(td);
        });
        bindLocate(tr, row);
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
    }
  }

  wrap.appendChild(table);
  els.resultList.appendChild(wrap);
  prependResultRecogPendingIfNeeded(pageData);
  refreshResultSearchAfterRender();
}

/** 按 bbox 尺寸计算聚焦缩放：小标注可放大，但框在左侧视口中不超过 80% */
function computeFocusScaleForBox(bboxW, bboxH, wrapW, wrapH) {
  const w = Math.max(bboxW, 1);
  const h = Math.max(bboxH, 1);
  const longSide = Math.max(w, h);
  const shortSide = Math.min(w, h);
  let scale = Math.min(FOCUS_BBOX_MAX_WIDTH / longSide, FOCUS_BBOX_MAX_HEIGHT / shortSide);
  scale = Math.max(scale, FOCUS_MIN_SCALE);

  const maxByViewport = Math.min(
    (wrapW * FOCUS_VIEWPORT_MAX_RATIO) / w,
    (wrapH * FOCUS_VIEWPORT_MAX_RATIO) / h
  );
  if (Number.isFinite(maxByViewport) && maxByViewport > 0) {
    scale = Math.min(scale, maxByViewport);
  }
  return scale;
}

function focusBox(box) {
  if (!box || !getLogicalSize() || !getLayoutSize()) return;
  const { sx, sy } = logicalToLayoutScale();
  const bboxW = Math.max(box.x2 - box.x1, 1) * sx;
  const bboxH = Math.max(box.y2 - box.y1, 1) * sy;
  const cx = ((box.x1 + box.x2) / 2) * sx;
  const cy = ((box.y1 + box.y2) / 2) * sy;
  const wrap = refreshViewerWrapSize();
  const scale = clampZoom(computeFocusScaleForBox(bboxW, bboxH, wrap.width, wrap.height));
  state.view.scale = scale;
  state.view.panX = wrap.width / 2 - cx * scale;
  state.view.panY = wrap.height / 2 - cy * scale;
  applyViewTransform({ syncOverview: true });
}

function getViewportRectInNaturalCoords() {
  const logical = getLogicalSize();
  const layout = getLayoutSize();
  if (!logical || !layout) return null;
  const wrap = getViewerWrapSize();
  const { scale, panX, panY } = state.view;
  if (scale <= 0) return null;
  const x1l = Math.max(0, -panX / scale);
  const y1l = Math.max(0, -panY / scale);
  const x2l = Math.min(layout.naturalWidth, (wrap.width - panX) / scale);
  const y2l = Math.min(layout.naturalHeight, (wrap.height - panY) / scale);
  if (x2l <= x1l || y2l <= y1l) return null;
  const sx = logical.naturalWidth / layout.naturalWidth;
  const sy = logical.naturalHeight / layout.naturalHeight;
  return { x1: x1l * sx, y1: y1l * sy, x2: x2l * sx, y2: y2l * sy };
}

/** 固定框内按 contain 居中的内容区（与 SVG preserveAspectRatio=meet 一致） */
function getOverviewContentRect(nw, nh, fw, fh) {
  const scale = Math.min(fw / nw, fh / nh);
  const dw = Math.max(1, nw * scale);
  const dh = Math.max(1, nh * scale);
  return {
    ox: (fw - dw) / 2,
    oy: (fh - dh) / 2,
    dw,
    dh,
  };
}

function drawLocationOverviewThumbnail(ctx, cw, ch) {
  const size = getNaturalSize();
  ctx.fillStyle = "#f3f4f6";
  ctx.fillRect(0, 0, cw, ch);
  if (!size) return;

  // PDF：优先用缓存里的小缩略图，避免每帧/切页从超大 canvas 缩放
  if (state.pdfDoc) {
    const page = state.pages[state.currentPage];
    const cached = page ? pdfPageCache.get(page.pageIndex) : null;
    if (cached?.thumb) {
      ctx.drawImage(cached.thumb, 0, 0, cw, ch);
      return;
    }
  }

  const img = els.previewImg;
  const canvas = els.previewCanvas;
  const { ox, oy, dw, dh } = getOverviewContentRect(
    size.naturalWidth,
    size.naturalHeight,
    cw,
    ch
  );
  try {
    if (!img.classList.contains("hidden") && img.naturalWidth) {
      ctx.fillStyle = "#fff";
      ctx.fillRect(ox, oy, dw, dh);
      ctx.drawImage(img, ox, oy, dw, dh);
      return;
    }
    if (!canvas.classList.contains("hidden") && canvas.width) {
      ctx.fillStyle = "#fff";
      ctx.fillRect(ox, oy, dw, dh);
      ctx.drawImage(canvas, ox, oy, dw, dh);
    }
  } catch (err) {
    console.warn("位置概览缩略图绘制失败", err);
  }
}

function ensureOverviewSvgScaffold(nw, nh, cw, ch) {
  const svg = els.locationOverviewLayer;
  const viewBox = `0 0 ${nw} ${nh}`;
  if (
    svg.getAttribute("viewBox") !== viewBox ||
    svg.getAttribute("width") !== String(cw) ||
    svg.getAttribute("height") !== String(ch) ||
    !overviewViewportEl ||
    !overviewMarkerEl
  ) {
    svg.setAttribute("viewBox", viewBox);
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    svg.setAttribute("width", String(cw));
    svg.setAttribute("height", String(ch));
    svg.replaceChildren();
    overviewViewportEl = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    overviewViewportEl.setAttribute("class", "overview-viewport");
    overviewViewportEl.style.display = "none";
    overviewMarkerEl = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    overviewMarkerEl.setAttribute("class", "overview-marker");
    overviewMarkerEl.style.display = "none";
    svg.appendChild(overviewViewportEl);
    svg.appendChild(overviewMarkerEl);
  }
  return svg;
}

function setOverviewRectEl(el, box) {
  if (!el) return;
  if (!box) {
    el.style.display = "none";
    return;
  }
  el.style.display = "";
  el.setAttribute("x", String(box.x1));
  el.setAttribute("y", String(box.y1));
  el.setAttribute("width", String(Math.max(box.x2 - box.x1, 1)));
  el.setAttribute("height", String(Math.max(box.y2 - box.y1, 1)));
}

/** 保持当前缩放，将图纸逻辑坐标点移到左侧视口中心 */
function centerViewOnNaturalPoint(nx, ny) {
  if (!getLogicalSize() || !getLayoutSize()) return;
  const { sx, sy } = logicalToLayoutScale();
  const wrap = refreshViewerWrapSize();
  const scale = state.view.scale > 0 ? state.view.scale : 1;
  state.view.panX = wrap.width / 2 - nx * sx * scale;
  state.view.panY = wrap.height / 2 - ny * sy * scale;
  applyViewTransform({ syncOverview: true });
}

/** 限制平移，使视口落在图纸内容范围内（缩放超出整页时居中） */
function clampViewPanToContent() {
  const layout = getLayoutSize();
  if (!layout) return;
  const wrap = getViewerWrapSize();
  const scale = state.view.scale > 0 ? state.view.scale : 1;
  const contentW = layout.naturalWidth;
  const contentH = layout.naturalHeight;
  const viewW = wrap.width / scale;
  const viewH = wrap.height / scale;

  if (viewW >= contentW) {
    state.view.panX = (wrap.width - contentW * scale) / 2;
  } else {
    const x1 = Math.max(0, Math.min(contentW - viewW, -state.view.panX / scale));
    state.view.panX = -x1 * scale;
  }

  if (viewH >= contentH) {
    state.view.panY = (wrap.height - contentH * scale) / 2;
  } else {
    const y1 = Math.max(0, Math.min(contentH - viewH, -state.view.panY / scale));
    state.view.panY = -y1 * scale;
  }
}

function isNaturalPointInViewport(pt, vp) {
  if (!pt || !vp) return false;
  return pt.nx >= vp.x1 && pt.nx <= vp.x2 && pt.ny >= vp.y1 && pt.ny <= vp.y2;
}

/** 位置概览屏幕坐标 → 图纸逻辑像素坐标（固定框 + contain 留白） */
function naturalPointFromOverviewEvent(e) {
  const size = getLogicalSize();
  if (!size) return null;
  const frame = els.locationOverviewFrame;
  if (!frame) return null;
  const rect = frame.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  const { naturalWidth: nw, naturalHeight: nh } = size;
  const { ox, oy, dw, dh } = getOverviewContentRect(nw, nh, rect.width, rect.height);
  if (dw <= 0 || dh <= 0) return null;
  const mx = e.clientX - rect.left - ox;
  const my = e.clientY - rect.top - oy;
  if (mx < 0 || my < 0 || mx > dw || my > dh) return null;
  return {
    nx: Math.min(nw, Math.max(0, (mx / dw) * nw)),
    ny: Math.min(nh, Math.max(0, (my / dh) * nh)),
  };
}

/** 概览拖动像素位移 → 图纸逻辑坐标位移 */
function naturalDeltaFromOverviewDrag(session, clientX, clientY) {
  const size = getLogicalSize();
  const frame = els.locationOverviewFrame;
  if (!size || !frame || !session) return null;
  const rect = frame.getBoundingClientRect();
  const { dw, dh } = getOverviewContentRect(
    size.naturalWidth,
    size.naturalHeight,
    rect.width,
    rect.height
  );
  if (dw <= 0 || dh <= 0) return null;
  return {
    dnx: ((clientX - session.startX) / dw) * size.naturalWidth,
    dny: ((clientY - session.startY) / dh) * size.naturalHeight,
  };
}

function endOverviewPanSession() {
  if (!overviewPanSession) return false;
  const moved = overviewPanSession.moved;
  overviewPanSession = null;
  els.locationOverviewFrame?.classList.remove("is-dragging-viewport");
  return moved;
}

function initLocationOverviewControls() {
  const frame = els.locationOverviewFrame;
  if (!frame || frame.dataset.boundClick === "1") return;
  frame.dataset.boundClick = "1";
  frame.title = "拖动虚线框平移 · 点击其它位置跳转";

  frame.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || !getLogicalSize()) return;
    // 整框拦截，避免冒泡到主视图平移
    e.preventDefault();
    e.stopPropagation();

    const pt = naturalPointFromOverviewEvent(e);
    if (!pt) return;
    if (!isNaturalPointInViewport(pt, getViewportRectInNaturalCoords())) return;

    overviewPanSession = {
      startX: e.clientX,
      startY: e.clientY,
      startPanX: state.view.panX,
      startPanY: state.view.panY,
      moved: false,
    };
    frame.classList.add("is-dragging-viewport");
  });

  window.addEventListener("mousemove", (e) => {
    const session = overviewPanSession;
    if (!session || e.buttons !== 1) return;

    const delta = naturalDeltaFromOverviewDrag(session, e.clientX, e.clientY);
    if (!delta) return;

    if (
      !session.moved &&
      (Math.abs(e.clientX - session.startX) > 2 || Math.abs(e.clientY - session.startY) > 2)
    ) {
      session.moved = true;
    }

    const { sx, sy } = logicalToLayoutScale();
    const scale = state.view.scale > 0 ? state.view.scale : 1;
    state.view.panX = session.startPanX - delta.dnx * sx * scale;
    state.view.panY = session.startPanY - delta.dny * sy * scale;
    clampViewPanToContent();
    markViewerInteracting();
    applyViewTransform();
  });

  window.addEventListener("mouseup", () => {
    if (!overviewPanSession) return;
    const moved = endOverviewPanSession();
    if (moved) {
      frame.dataset.suppressClick = "1";
      updateLocationOverview({ full: false });
    }
  });

  frame.addEventListener("click", (e) => {
    if (frame.dataset.suppressClick === "1") {
      delete frame.dataset.suppressClick;
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    const pt = naturalPointFromOverviewEvent(e);
    if (!pt) return;
    // 点在虚线内框上且未拖动：不跳转，避免与拖动抢手势
    if (isNaturalPointInViewport(pt, getViewportRectInNaturalCoords())) return;

    e.preventDefault();
    e.stopPropagation();
    centerViewOnNaturalPoint(pt.nx, pt.ny);
    if (els.locationOverviewHint) {
      els.locationOverviewHint.textContent = `跳转 · (${Math.round(pt.nx)}, ${Math.round(pt.ny)})`;
    }
  });
}

/**
 * 更新位置概览。
 * - full=false（缩放/平移）：只改视口框属性，避免 DOM 重建与大图缩放
 * - full=true（切页/选中变化）：刷新缩略图与选中标记
 */
function updateLocationOverview({ full = false } = {}) {
  const size = getLogicalSize();
  const hasDrawing = size && els.viewerPlaceholder.classList.contains("hidden");
  if (!hasDrawing) {
    els.locationOverview.classList.add("hidden");
    els.locationOverview.setAttribute("aria-hidden", "true");
    return;
  }

  if (els.locationOverview.classList.contains("hidden")) {
    els.locationOverview.classList.remove("hidden");
    els.locationOverview.setAttribute("aria-hidden", "false");
  }

  const { naturalWidth: nw, naturalHeight: nh } = size;
  const cw = LOCATION_OVERVIEW_WIDTH;
  const ch = LOCATION_OVERVIEW_HEIGHT;
  const doFull = full || overviewNeedsFullRefresh;

  if (doFull) {
    const thumbKey = `${state.currentPage}:${nw}x${nh}:${cw}x${ch}`;
    const canvas = els.locationOverviewCanvas;
    if (thumbKey !== locationOverviewThumbKey || canvas.width !== cw || canvas.height !== ch) {
      locationOverviewThumbKey = thumbKey;
      canvas.width = cw;
      canvas.height = ch;
      drawLocationOverviewThumbnail(canvas.getContext("2d", { alpha: false }), cw, ch);
    }
    if (
      els.locationOverviewFrame.style.width !== `${cw}px` ||
      els.locationOverviewFrame.style.height !== `${ch}px`
    ) {
      els.locationOverviewFrame.style.width = `${cw}px`;
      els.locationOverviewFrame.style.height = `${ch}px`;
    }
    ensureOverviewSvgScaffold(nw, nh, cw, ch);
    overviewNeedsFullRefresh = false;
  } else if (!overviewViewportEl || !overviewMarkerEl) {
    ensureOverviewSvgScaffold(nw, nh, cw, ch);
  }

  setOverviewRectEl(overviewViewportEl, getViewportRectInNaturalCoords());

  // 选中标记很轻量，缩放时也可同步，避免 hover/选中后标记滞后
  const row = findPageRow(state.activeRowIndex);
  if (row) {
    const box = parseBox(row.detection_box);
    if (box) {
      setOverviewRectEl(overviewMarkerEl, box);
      const left = Math.round(box.x1);
      const top = Math.round(box.y1);
      const hint = `#${row.index} · (${left}, ${top})`;
      if (els.locationOverviewHint.textContent !== hint) {
        els.locationOverviewHint.textContent = hint;
      }
      return;
    }
  }
  setOverviewRectEl(overviewMarkerEl, null);
  if (els.locationOverviewHint.textContent !== "未选中") {
    els.locationOverviewHint.textContent = "未选中";
  }
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function parseAttributeLabels(row) {
  const zh = String(row.dimension_attributes_zh || "").trim();
  if (zh) {
    return zh
      .split(";")
      .map((s) => s.trim())
      .filter(Boolean);
  }
  const fallback = String(row.dimension_type || "").trim();
  return fallback ? [fallback] : [];
}

function renderAttributeBadges(row) {
  const labels = parseAttributeLabels(row);
  if (!labels.length) {
    return '<span class="badge badge-attr-empty">未标注属性</span>';
  }
  return labels
    .map((label) => `<span class="badge badge-attr" title="${escapeHtml(label)}">${escapeHtml(label)}</span>`)
    .join("");
}

function highlightRow(index, on) {
  const rowIndex = Number(index);
  if (on) {
    state.activeRowIndex = rowIndex;
  } else if (state.activeRowIndex === rowIndex) {
    state.activeRowIndex = null;
  } else {
    return;
  }
  syncHighlight();
}

function findResultRow(index) {
  const key = String(index);
  return (
    els.resultList.querySelector(`.result-row[data-index="${key}"]`) ||
    els.resultList.querySelector(`tr[data-index="${key}"]`)
  );
}

function scrollResultRowIntoView(index) {
  const rowEl = findResultRow(index);
  if (!rowEl) return;
  rowEl.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
}

function findPageRow(index) {
  const page = state.pages[state.currentPage];
  if (!page?.rows?.length) return null;
  const rowIndex = Number(index);
  return page.rows.find((row) => Number(row.index) === rowIndex) || null;
}

function isRowVisibleInCurrentRegion(index) {
  const row = findPageRow(index);
  if (!row) return false;
  return resolveRegionTabId(row.region) === state.currentRegionTab;
}

function focusBboxInViewer(index) {
  const row = findPageRow(index);
  if (!row) return;
  const box = parseBox(row.detection_box);
  if (!box) return;
  focusBox(box);
}

function selectRow(index, options = {}) {
  const { fromBbox = false } = options;
  const rowIndex = Number(index);
  if (!isRowVisibleInCurrentRegion(rowIndex)) return;

  state.activeRowIndex = rowIndex;
  syncHighlight();

  requestAnimationFrame(() => {
    if (fromBbox) {
      scrollResultRowIntoView(rowIndex);
    } else {
      focusBboxInViewer(rowIndex);
    }
  });
}

function syncHighlight() {
  const active = state.activeRowIndex;
  els.resultList.querySelectorAll(".result-row").forEach((el) => {
    el.classList.toggle("active", Number(el.dataset.index) === active);
  });
  els.resultList.querySelectorAll("tr[data-index]").forEach((el) => {
    el.classList.toggle("active", Number(el.dataset.index) === active);
  });
  els.bboxLayer.querySelectorAll("g[data-index] .bbox").forEach((rect) => {
    const g = rect.closest("g[data-index]");
    const idx = g?.getAttribute("data-index");
    if (idx != null && String(idx).startsWith("region-")) {
      rect.classList.remove("active");
      return;
    }
    const rowActive = idx !== null && Number(idx) === active;
    rect.classList.toggle("active", rowActive);
  });
  updateLocationOverview({ full: false });
  if (state.resultSearch.matchIndices.length) {
    applyResultSearchMarks();
  }
}

function renderPageTabs() {
  if (state.pages.length <= 1) {
    els.pageTabs.classList.add("hidden");
    els.pageTabs.replaceChildren();
    return;
  }

  els.pageTabs.classList.remove("hidden");
  const frag = document.createDocumentFragment();
  state.pages.forEach((p, i) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "page-tab" + (i === state.currentPage ? " active" : "");
    btn.dataset.pageIndex = String(i);
    btn.textContent = p.rows.length
      ? `第 ${p.pageIndex} 页 (${p.rows.length} 条)`
      : `第 ${p.pageIndex} 页`;
    btn.addEventListener("click", () => switchPage(i));
    frag.appendChild(btn);
  });
  els.pageTabs.replaceChildren(frag);
}

/** 仅更新页签激活态，避免切页时整表重建 */
function updatePageTabsActive(activeIndex) {
  const buttons = els.pageTabs.querySelectorAll(".page-tab");
  if (!buttons.length) {
    renderPageTabs();
    return;
  }
  buttons.forEach((btn, i) => {
    btn.classList.toggle("active", i === activeIndex);
  });
}

async function switchPage(index) {
  if (!state.pages[index]) return;

  const seq = ++pageSwitchSeq;
  detachTileLayerDom();
  hideTileLayer();
  clearTileJobs();
  state.currentPage = index;
  state.activeRowIndex = null;
  overviewNeedsFullRefresh = true;
  locationOverviewThumbKey = "";
  const page = state.pages[index];

  updatePageTabsActive(index);
  // 先刷新右侧，让切页立刻有反馈
  renderRegionTabs(page);
  renderResultList(page);
  if (state.resultSearch.query.trim()) {
    runResultSearch(0);
  } else {
    refreshResultSearchAfterRender();
  }

  if (state.pdfDoc) {
    showMedia("pdf");
    try {
      const dim = await presentPdfPage(page.pageIndex);
      if (seq !== pageSwitchSeq) return;
      applyPageDimensions(page, dim);
    } catch (err) {
      if (seq !== pageSwitchSeq) return;
      console.error(err);
      setStatus(`页面渲染失败: ${err.message}`, true);
      return;
    }
  }

  if (seq !== pageSwitchSeq) return;

  requestAnimationFrame(() => {
    if (seq !== pageSwitchSeq) return;
    drawBboxes(page);
    fitViewToWrap();
    // 切页后稍晚再预取邻页，避免与立即缩放/平移抢主线程
    if (state.pdfDoc) {
      window.setTimeout(() => {
        if (seq !== pageSwitchSeq) return;
        prefetchNeighborPdfPages(index);
      }, 700);
    }
  });
}

function updateMeta(file, data) {
  els.metaBar.classList.remove("hidden");
  els.metaFile.textContent = `文件: ${file.name}`;
  els.metaType.textContent = `类型: ${data.source_type || (isPdfFile(file) ? "pdf" : "image")} · ${data.page_count ?? state.pages.length} 页`;
  const elapsed = Number(data.elapsed_sec);
  els.metaElapsed.textContent = Number.isFinite(elapsed) ? `耗时: ${elapsed.toFixed(2)}s` : "";
  const apiRows = (data.pages || []).reduce((n, p) => n + (p.rows?.length || 0), 0);
  const localRows = state.pages.reduce((n, p) => n + (p.rows?.length || 0), 0);
  els.metaRows.textContent = `合计: ${localRows || apiRows} 条`;
}

function updateMetaFromState(file, elapsedSec) {
  els.metaBar.classList.remove("hidden");
  els.metaFile.textContent = `文件: ${file.name}`;
  els.metaType.textContent = `类型: ${isPdfFile(file) ? "pdf" : "image"} · ${state.pages.length} 页`;
  const totalRows = state.pages.reduce((n, p) => n + (p.rows?.length || 0), 0);
  els.metaRows.textContent = `合计: ${totalRows} 条`;
  els.metaElapsed.textContent =
    Number.isFinite(elapsedSec) ? `耗时: ${elapsedSec.toFixed(2)}s` : "";
}

function hasExportableResults() {
  return state.pages.some((page) => (page.rows?.length || 0) > 0);
}

function parseBoxToCoords(boxStr) {
  const box = parseBox(boxStr);
  if (!box) return null;
  return {
    x1: box.x1,
    y1: box.y1,
    x2: box.x2,
    y2: box.y2,
    width: box.x2 - box.x1,
    height: box.y2 - box.y1,
  };
}

function exportRegionOutlines(page) {
  const imgW = page.naturalWidth || 0;
  const imgH = page.naturalHeight || 0;
  const out = {};
  for (const regionId of TEXT_REGION_IDS) {
    const raw = page.textAreaRegions?.[regionId];
    if (!raw) {
      out[regionId] = [];
      continue;
    }
    const boxes = Array.isArray(raw?.[0]) ? raw : [raw];
    out[regionId] = boxes
      .filter((box) => Array.isArray(box) && box.length >= 4)
      .map((box) => {
        const pixel = imgW && imgH ? normBoxToPixelBox(box, imgW, imgH) : null;
        return {
          box_page_norm: box.map(Number),
          coordinates: pixel
            ? {
                x1: pixel.x1,
                y1: pixel.y1,
                x2: pixel.x2,
                y2: pixel.y2,
                width: pixel.x2 - pixel.x1,
                height: pixel.y2 - pixel.y1,
              }
            : null,
          detection_box: pixel ? formatPixelBox(pixel) : "",
        };
      });
  }
  return out;
}

function exportRowItem(row, regionId) {
  const vlm = parseVlmJson(row);
  const fields =
    vlm && typeof vlm === "object" && !Array.isArray(vlm)
      ? Object.fromEntries(Object.entries(vlm).filter(([key]) => isTextDisplayKey(key)))
      : null;

  return {
    region: regionId,
    region_label: getRegionTabLabel(regionId),
    text: row.content || "",
    summary: row.summary || "",
    artifact_tag: row.artifact_tag || "",
    confidence: row.confidence ?? null,
    detection_box: row.detection_box || "",
    coordinates: parseBoxToCoords(row.detection_box),
    dimension_type: row.dimension_type || "",
    dimension_attributes_zh: row.dimension_attributes_zh || "",
    dimension_attributes_en: row.dimension_attributes_en || "",
    dimension_attribute_ids: row.dimension_attribute_ids || [],
    attribute_labels: parseAttributeLabels(row),
    fields,
    vlm_json: vlm,
    box_page_norm: Array.isArray(vlm?.box_page_norm) ? vlm.box_page_norm : null,
  };
}

function buildExportPayload() {
  const dpi = Number(els.pdfDpi?.value) || null;
  const pages = state.pages.map((page) => {
    const regions = {};
    const allItems = [];

    for (const tab of REGION_TABS) {
      const items = (page.rowsByRegion?.[tab.id] || []).map((row) => {
        const item = exportRowItem(row, tab.id);
        allItems.push(item);
        return item;
      });
      regions[tab.id] = {
        label: tab.label,
        count: items.length,
        items,
      };
    }

    return {
      page_index: page.pageIndex,
      size: {
        width: page.naturalWidth || 0,
        height: page.naturalHeight || 0,
      },
      region_outlines: exportRegionOutlines(page),
      regions,
      annotations: regions.drawing?.items || [],
      texts: Object.fromEntries(
        TEXT_REGION_IDS.map((id) => [id, regions[id]?.items || []])
      ),
      all_items: allItems,
    };
  });

  const totalItems = pages.reduce((n, p) => n + (p.all_items?.length || 0), 0);

  return {
    exported_at: new Date().toISOString(),
    file_name: state.file?.name || "",
    file_type: state.file ? (isPdfFile(state.file) ? "pdf" : "image") : "",
    dpi,
    page_count: pages.length,
    item_count: totalItems,
    pages,
  };
}

function downloadBlobFile(filename, blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function downloadJsonFile(filename, data) {
  const blob = new Blob([JSON.stringify(data, null, 2)], {
    type: "application/json;charset=utf-8",
  });
  downloadBlobFile(filename, blob);
}

function escapeXml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

function flattenExportRows(payload) {
  const rows = [];
  for (const page of payload.pages || []) {
    for (const item of page.all_items || []) {
      const coords = item.coordinates || {};
      rows.push({
        页码: (page.page_index ?? 0) + 1,
        区域: item.region_label || item.region || "",
        文本: item.text || "",
        摘要: item.summary || "",
        置信度: item.confidence ?? "",
        检测框: item.detection_box || "",
        X1: coords.x1 ?? "",
        Y1: coords.y1 ?? "",
        X2: coords.x2 ?? "",
        Y2: coords.y2 ?? "",
        宽度: coords.width ?? "",
        高度: coords.height ?? "",
        标注类型: item.artifact_tag || "",
        尺寸类型: item.dimension_type || "",
        尺寸属性中文: item.dimension_attributes_zh || "",
        尺寸属性英文: item.dimension_attributes_en || "",
        属性标签: Array.isArray(item.attribute_labels)
          ? item.attribute_labels.join("；")
          : "",
      });
    }
  }
  return rows;
}

function buildExcelXml(rows) {
  const headers =
    rows.length > 0
      ? Object.keys(rows[0])
      : [
          "页码",
          "区域",
          "文本",
          "摘要",
          "置信度",
          "检测框",
          "X1",
          "Y1",
          "X2",
          "Y2",
          "宽度",
          "高度",
          "标注类型",
          "尺寸类型",
          "尺寸属性中文",
          "尺寸属性英文",
          "属性标签",
        ];

  const headerCells = headers
    .map((h) => `<Cell><Data ss:Type="String">${escapeXml(h)}</Data></Cell>`)
    .join("");

  const bodyRows = rows
    .map((row) => {
      const cells = headers
        .map((key) => {
          const raw = row[key];
          const isNumber =
            typeof raw === "number" ||
            (raw !== "" && raw != null && Number.isFinite(Number(raw)) && String(raw).trim() !== "");
          if (isNumber && typeof raw !== "string") {
            return `<Cell><Data ss:Type="Number">${Number(raw)}</Data></Cell>`;
          }
          if (isNumber && typeof raw === "string" && /^-?\d+(\.\d+)?$/.test(raw.trim())) {
            return `<Cell><Data ss:Type="Number">${raw.trim()}</Data></Cell>`;
          }
          return `<Cell><Data ss:Type="String">${escapeXml(raw)}</Data></Cell>`;
        })
        .join("");
      return `<Row>${cells}</Row>`;
    })
    .join("");

  return `<?xml version="1.0" encoding="UTF-8"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"
 xmlns:o="urn:schemas-microsoft-com:office:office"
 xmlns:x="urn:schemas-microsoft-com:office:excel"
 xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"
 xmlns:html="http://www.w3.org/TR/REC-html40">
 <Worksheet ss:Name="识别结果">
  <Table>
   <Row>${headerCells}</Row>
   ${bodyRows}
  </Table>
 </Worksheet>
</Workbook>`;
}

function downloadExcelFile(filename, rows) {
  const xml = buildExcelXml(rows);
  const blob = new Blob([xml], {
    type: "application/vnd.ms-excel;charset=utf-8",
  });
  downloadBlobFile(filename, blob);
}

function getExportFilename(ext) {
  const base = (state.file?.name || "drawing-recognize").replace(/\.[^.]+$/, "");
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  return `${base}-识别结果-${stamp}.${ext}`;
}

function setExportMenuOpen(open) {
  if (!els.exportMenu || !els.btnExport) return;
  els.exportMenu.classList.toggle("hidden", !open);
  els.btnExport.setAttribute("aria-expanded", open ? "true" : "false");
}

function initExportMenu() {
  if (!els.btnExport || !els.exportMenu) return;

  els.btnExport.addEventListener("click", (e) => {
    e.stopPropagation();
    const willOpen = els.exportMenu.classList.contains("hidden");
    setExportMenuOpen(willOpen);
  });

  els.exportMenu.addEventListener("click", (e) => {
    const item = e.target.closest("[data-format]");
    if (!item) return;
    e.stopPropagation();
    setExportMenuOpen(false);
    exportRecognitionResults(item.dataset.format);
  });

  document.addEventListener("click", () => setExportMenuOpen(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") setExportMenuOpen(false);
  });
}

function exportRecognitionResults(format = "json") {
  if (!hasExportableResults()) {
    setStatus("暂无可导出的识别结果", true);
    return;
  }

  const payload = buildExportPayload();
  if (format === "excel") {
    const rows = flattenExportRows(payload);
    downloadExcelFile(getExportFilename("xls"), rows);
    setStatus(`已导出 Excel：${payload.item_count} 条标注/文本结果`);
    return;
  }

  downloadJsonFile(getExportFilename("json"), payload);
  setStatus(`已导出 JSON：${payload.item_count} 条标注/文本结果`);
}

/**
 * 绘图区 API Base。
 * 优先 #apiBase；留空则用同源 /proxy/dimension（需 Vite 代理）。
 */
function getApiBase() {
  const raw = (els.apiBase?.value || "").trim();
  if (raw) return raw.replace(/\/$/, "");
  return "/proxy/dimension";
}

/**
 * 单页识别时的 pages 参数。
 * - 图片：省略（服务按单页处理）
 * - PDF：显式传 "1" / "2" / …（勿传 "all"）
 */
function getSinglePageParamForApi(file, pageIndex) {
  if (!isPdfFile(file)) return null;
  const page = normalizePageIndex(pageIndex);
  if (page == null) {
    throw new Error(`无效页码: ${pageIndex}`);
  }
  return String(page);
}

/** 合并按页绘图区响应，供 meta 汇总 */
function mergeDimensionResponses(responses) {
  const pages = [];
  let elapsed = 0;
  let source_type = "";
  for (const data of responses) {
    if (!data) continue;
    if (data.source_type) source_type = data.source_type;
    const sec = Number(data.elapsed_sec);
    if (Number.isFinite(sec)) elapsed += sec;
    for (const p of data.pages || []) pages.push(p);
  }
  return {
    source_type: source_type || (isPdfFile(state.file) ? "pdf" : "image"),
    page_count: pages.length || responses.length,
    elapsed_sec: elapsed,
    pages,
  };
}

/** 是否属于绘图区 region（服务默认已聚焦 drawing ROI；此为可选二次收紧） */
function isDrawingRegionRow(row) {
  const region = row?.region;
  if (region == null || region === "") return true;
  const r = String(region).trim();
  if (r === "full" || r === "区外") return true;
  return r === "drawing" || r.startsWith("drawing");
}

/** 从整份响应取出绘图区 rows，并带上 page_index */
function getDrawingRows(data) {
  return (data.pages || []).flatMap((p) =>
    (p.rows || [])
      .filter(isDrawingRegionRow)
      .map((r) => ({ ...r, page_index: p.page_index }))
  );
}

function getDrawingRowsForPage(apiPage) {
  return (apiPage?.rows || []).filter(isDrawingRegionRow).map((r) => ({ ...r }));
}

/**
 * 浏览器上传 → 绘图区尺寸识别。
 * POST /v1/dimension/extract/upload（multipart）
 */
async function extractDrawingArea(filePath, pages) {
  const res = await fetch(`${getApiBase()}/v1/dimension/extract`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      file_path: filePath,
      save_artifacts: true,
      pages: pages ? String(pages) : null,
    }),
  });

  const data = await parseApiResponse(res, "绘图区识别");
  if (!res.ok) {
    throw new Error(formatApiDetail(data.detail) || `HTTP ${res.status}`);
  }
  return data;
}

/**
 * 将绘图区 API 响应写入 state.pages[].rowsByRegion.drawing
 * @param {object} data
 * @param {number|null} [forcePageIndex] 按页调用时强制写入请求页，避免 page_index 类型不一致产生幽灵页
 */
function applyDrawingExtractResponse(data, forcePageIndex = null) {
  const forced = normalizePageIndex(forcePageIndex);
  const apiPages = data?.pages || [];

  if (forced != null) {
    const rows = apiPages.flatMap((p) => getDrawingRowsForPage(p));
    const page = getOrCreatePage(forced);
    setRegionRows(page, "drawing", rows);
    return;
  }

  for (const apiPage of apiPages) {
    const pageIndex = normalizePageIndex(apiPage.page_index);
    if (pageIndex == null) continue;
    const page = getOrCreatePage(pageIndex);
    setRegionRows(page, "drawing", getDrawingRowsForPage(apiPage));
  }
}

function getTextGatewayBase() {
  const raw = (els.textGatewayBase?.value || "").trim();
  if (raw) return raw.replace(/\/$/, "");
  return "/proxy/text-gateway";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** 千分比框 → 像素框（相对整页预览图） */
function normBoxToPixelBox(box, imgW, imgH) {
  const [x1, y1, x2, y2] = box;
  return {
    x1: (Number(x1) / 1000) * imgW,
    y1: (Number(y1) / 1000) * imgH,
    x2: (Number(x2) / 1000) * imgW,
    y2: (Number(y2) / 1000) * imgH,
  };
}

function formatPixelBox(box) {
  return [box.x1, box.y1, box.x2, box.y2].map((n) => Math.round(n)).join(",");
}

function normBoxToDetectionBox(box, imgW, imgH) {
  if (!Array.isArray(box) || box.length < 4 || !imgW || !imgH) return "";
  return formatPixelBox(normBoxToPixelBox(box, imgW, imgH));
}

/**
 * 兼容两种 text_areas：
 * - 8070 扁平：{ title_block: [ {...} ] }
 * - 网关包装：{ title_block: { label, count, items: [...] } }
 */
function normalizeTextAreaItems(textAreas) {
  const out = {};
  for (const key of TEXT_REGION_IDS) {
    const block = textAreas?.[key];
    if (Array.isArray(block)) {
      out[key] = block;
    } else if (Array.isArray(block?.items)) {
      out[key] = block.items;
    } else {
      out[key] = [];
    }
  }
  return out;
}

function buildTextRegionBundle(regionId, items) {
  if (regionId === "technical_requirements") {
    return {
      technical_requirements: items
        .map((it) => (typeof it === "string" ? it : String(it?.text ?? "")))
        .filter((s) => String(s).trim() !== ""),
    };
  }
  if (regionId === "title_block") {
    return {
      title_block: items.map((it) => ({
        label: it?.label ?? "",
        value: it?.value ?? "",
        is_inferred: Boolean(it?.is_inferred),
      })),
    };
  }
  return { [regionId]: items.filter((it) => it && typeof it === "object") };
}

function textItemToRow(regionId, item, imgW, imgH) {
  const detection_box = normBoxToDetectionBox(item?.box_page_norm, imgW, imgH);
  let content = "";
  if (regionId === "title_block") {
    const label = String(item?.label ?? "").trim();
    const value = item?.value;
    const valStr =
      value == null || (typeof value === "string" && !value.trim()) ? "(空)" : String(value).trim();
    content = label ? `${label}: ${valStr}` : valStr;
  } else if (regionId === "technical_requirements") {
    content = typeof item === "string" ? item : String(item?.text ?? "");
  } else if (item && typeof item === "object") {
    content = Object.entries(item)
      .filter(([key]) => isTextDisplayKey(key))
      .map(([key, value]) => `${key}: ${value == null || value === "" ? "(空)" : value}`)
      .join(" · ");
  }

  return {
    region: regionId,
    source: "VLM",
    content,
    vlm_json: JSON.stringify(item ?? null),
    summary: item?.is_inferred ? "字段推断" : item?.is_header_inferred ? "表头推断" : "",
    confidence: 1,
    artifact_tag: item?.is_inferred ? "推断" : item?.is_header_inferred ? "表头推断" : "",
    detection_box,
    dimension_attribute_ids: [],
    dimension_attributes_zh: "",
    dimension_attributes_en: "",
    dimension_type: "",
  };
}

function textItemsToRows(regionId, items, imgW, imgH) {
  return (items || []).map((item) => textItemToRow(regionId, item, imgW, imgH));
}

function applyTextParseToPage(page, parseData) {
  const imgW = page.naturalWidth || Number(parseData?.page_size?.width) || 0;
  const imgH = page.naturalHeight || Number(parseData?.page_size?.height) || 0;
  const areas = normalizeTextAreaItems(parseData?.text_areas || {});
  page.textAreaRegions = parseData?.text_area_regions || {};

  for (const regionId of TEXT_REGION_IDS) {
    const items = areas[regionId] || [];
    setRegionBundle(page, regionId, buildTextRegionBundle(regionId, items));
    setRegionRows(page, regionId, textItemsToRows(regionId, items, imgW, imgH));
  }
}

/** 网关：multipart 暂存上传 */
async function stageDrawingUpload(file) {
  const form = new FormData();
  form.append("files", file, file.name);
  const res = await fetch(`${getTextGatewayBase()}/api/upload/inspect-batch`, {
    method: "POST",
    body: form,
  });
  const data = await parseApiResponse(res, "文本区上传");
  if (!res.ok) {
    throw new Error(formatApiDetail(data.detail) || `上传暂存失败 HTTP ${res.status}`);
  }
  const f0 = data.files?.[0];
  if (!f0?.staged_path) {
    throw new Error("网关未返回 staged_path");
  }
  return f0;
}

/**
 * 创建仅文本轨任务（不审规则）：
 * POST /api/jobs { image_path, rule_ids: [], parse_tracks: ["text"], pages? }
 */
async function createTextExtractJobs(stagedPath, pages) {
  const body = {
    image_path: stagedPath,
    rule_ids: [],
    parse_tracks: ["text"],
  };
  if (pages) body.pages = String(pages);

  const res = await fetch(`${getTextGatewayBase()}/api/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await parseApiResponse(res, "创建文本任务");
  if (!res.ok) {
    throw new Error(formatApiDetail(data.detail) || `创建文本任务失败 HTTP ${res.status}`);
  }
  const jobs = data.jobs?.length ? data.jobs : data.job_id ? [data] : [];
  if (!jobs.length) {
    throw new Error("网关未返回任务");
  }
  return jobs;
}

async function pollGatewayJob(jobId, { intervalMs = 2000, timeoutMs = 900000 } = {}) {
  const t0 = Date.now();
  for (;;) {
    const res = await fetch(`${getTextGatewayBase()}/api/jobs/${encodeURIComponent(jobId)}`);
    const data = await parseApiResponse(res, "轮询文本任务");
    if (!res.ok) {
      throw new Error(formatApiDetail(data.detail) || `轮询失败 HTTP ${res.status}`);
    }
    const status = String(data.status || "").toUpperCase();
    if (status === "DONE" || status === "FAILED") {
      return data;
    }
    if (Date.now() - t0 > timeoutMs) {
      throw new Error(`文本提取超时（>${Math.round(timeoutMs / 1000)}s）`);
    }
    await sleep(intervalMs);
  }
}

async function fetchJobParse(jobId) {
  const res = await fetch(`${getTextGatewayBase()}/api/jobs/${encodeURIComponent(jobId)}/parse`);
  const data = await parseApiResponse(res, "获取解析结果");
  if (!res.ok) {
    throw new Error(formatApiDetail(data.detail) || `获取解析结果失败 HTTP ${res.status}`);
  }
  return data;
}

/** 解析 JSON；413 / HTML 错误页时给出可读提示 */
async function parseApiResponse(res, label) {
  const text = await res.text();
  if (res.status === 413) {
    throw new Error(
      `${label}失败：文件过大（HTTP 413）。请确认 Nginx 已设置 client_max_body_size（建议 ≥200m）并已 reload。`
    );
  }
  if (!text) {
    if (!res.ok) throw new Error(`${label}失败 HTTP ${res.status}`);
    return {};
  }
  try {
    return JSON.parse(text);
  } catch {
    const snippet = text.replace(/\s+/g, " ").slice(0, 120);
    throw new Error(
      `${label}失败 HTTP ${res.status}：服务返回非 JSON（${snippet}${text.length > 120 ? "…" : ""}）`
    );
  }
}

/**
 * 将用户图纸归档到本站 data/uploads/YYYY/MM/（生产由 ShowmeAI-upload 落盘）。
 * 失败不阻断识别流程。
 */
async function archiveDrawingLocally(file) {
  if (!file) return null;
  try {
    const form = new FormData();
    form.append("file", file, file.name);
    const res = await fetch("/api/drawing-upload", { method: "POST", body: form });
    const data = await parseApiResponse(res, "本地归档");
    if (!res.ok) {
      console.warn("[local-archive]", data.detail || `HTTP ${res.status}`);
      return null;
    }
    console.info("[local-archive]", data.path);
    return data;
  } catch (err) {
    console.warn("[local-archive]", err?.message || err);
    return null;
  }
}

function formatApiDetail(detail) {
  if (detail == null) return "";
  if (typeof detail === "string") return detail;
  try {
    return JSON.stringify(detail);
  } catch {
    return String(detail);
  }
}

const TEXT_REGION_TABS = REGION_TABS.filter((t) => t.id !== "drawing");

/** 单页绘图区：POST upload，pages 仅传当前页 */
async function recognizeDrawingPage(filePath, pageIndex, file) {
  const target = normalizePageIndex(pageIndex);
  if (target == null) throw new Error(`无效页码: ${pageIndex}`);
  const pagesParam = getSinglePageParamForApi(file, target);
  const data = await extractDrawingArea(filePath, pagesParam);
  applyDrawingExtractResponse(data, target);
  return data;
}

/**
 * 单页文本四块：已暂存路径 → 建 text 轨任务（仅当前页）→ 轮询 → GET parse
 * 结果始终写入请求页，避免 page_1based 类型/错页导致进度卡死
 */
async function recognizeTextPageViaGateway(stagedPath, pageIndex, file) {
  const target = normalizePageIndex(pageIndex);
  if (target == null) throw new Error(`无效页码: ${pageIndex}`);
  const pagesParam = getSinglePageParamForApi(file, target);
  const jobs = await createTextExtractJobs(stagedPath, pagesParam);
  const failures = [];

  for (const job of jobs) {
    const jobId = job.job_id;
    try {
      const polled = await pollGatewayJob(jobId);
      if (String(polled.status || "").toUpperCase() === "FAILED") {
        throw new Error(polled.error_message || "文本提取失败");
      }
      const parseData = await fetchJobParse(jobId);
      const reported = normalizePageIndex(parseData.page_1based || job.page_1based);
      if (reported != null && reported !== target) {
        console.warn(`[text page] 请求第 ${target} 页，服务返回 page_1based=${reported}，仍写入第 ${target} 页`);
      }
      const page = getOrCreatePage(target);
      ensurePageTrack(target);
      if (state.pdfDoc) {
        const dim = await ensurePdfPageCached(page.pageIndex);
        applyPageDimensions(page, dim);
      } else if (!page.naturalWidth && state.file && !isPdfFile(state.file)) {
        const dim = await renderImagePreview(state.file);
        applyPageDimensions(page, dim);
      }
      applyTextParseToPage(page, parseData);

      const warn = (parseData.parse_warnings || []).filter(Boolean);
      if (warn.length) {
        console.warn(`[text page ${target}]`, warn);
      }
    } catch (err) {
      console.error(`[text job ${jobId}] page ${target}`, err);
      failures.push({
        page: target,
        region: "text",
        error: err.message,
      });
    }
  }

  return failures;
}

async function ensurePagesReady(file) {
  if (state.pages.length && (!isPdfFile(file) || state.pdfDoc)) return;
  await previewSelectedFile(file);
}

/**
 * 识别流程（按页）：
 * - 每一页：绘图区 POST :8068（pages=当前页）与文本轨 :8080（pages=当前页）并行
 * - 文本文件只暂存一次；多页时第 1 页完成后放行切页，后续页在后台继续
 */
async function recognizeAllRegions() {
  const file = state.file;
  if (!file) return { page_count: 0, elapsed_sec: 0, failures: [], dimensionResponse: null };

  const t0 = performance.now();
  const failures = [];
  const drawingResponses = [];

  await ensurePagesReady(file);
  clearAllRegionRows();
  initPageRecogTracking();
  initRecognitionProgress();
  setStatus("识别中，请稍候…");

  const pageIndices = [
    ...new Set(
      state.pages.map((p) => normalizePageIndex(p.pageIndex)).filter((n) => n != null)
    ),
  ].sort((a, b) => a - b);
  const totalPages = pageIndices.length;
  if (!totalPages) {
    return { page_count: 0, elapsed_sec: 0, failures: [], dimensionResponse: null };
  }

  let stagedPath = null;
  let stageError = null;
  try {
    const staged = await stageDrawingUpload(file);
    stagedPath = staged.staged_path;
  } catch (err) {
    console.error("[text gateway stage]", err);
    stageError = err.message || String(err);
  }

  for (const rawPageIndex of pageIndices) {
    const pageIndex = normalizePageIndex(rawPageIndex);
    if (pageIndex == null) continue;

    ensurePageTrack(pageIndex);
    recogSession.currentRecognizingPage = pageIndex;
    markPageTrack(pageIndex, "drawing", "running");
    markPageTrack(pageIndex, "text", "running");

    if (!recogSession.firstPageReady) {
      recognitionProgressTitle =
        totalPages > 1
          ? `正在识别第${pageIndex}页（共${totalPages}页），请稍候…`
          : "识别中，请稍候…";
      setRecognitionProgress("drawing", "running");
      for (const tab of TEXT_REGION_TABS) {
        setRecognitionProgress(tab.id, "running");
      }
    } else {
      updateToolbarRecogProgress(pageIndex);
      refreshUiForRecognizedPage(pageIndex);
      const viewing = state.pages[state.currentPage];
      if (
        viewing &&
        normalizePageIndex(viewing.pageIndex) !== pageIndex &&
        isPageRecognitionPending(viewing)
      ) {
        refreshUiForRecognizedPage(viewing.pageIndex);
      }
    }

    const drawingTask = (async () => {
      if (stageError || !stagedPath) {
        markPageTrack(pageIndex, "drawing", "error");
        setRegionError(getOrCreatePage(pageIndex), "drawing", stageError || "图纸尚未保存到数据目录");
        if (!recogSession.firstPageReady) setRecognitionProgress("drawing", "error");
        maybeRevealAfterFirstPage();
        refreshUiForRecognizedPage(pageIndex);
        return { ok: false, error: stageError || "图纸尚未保存到数据目录" };
      }
      try {
        const data = await recognizeDrawingPage(stagedPath, pageIndex, file);
        markPageTrack(pageIndex, "drawing", "done");
        setRegionError(getOrCreatePage(pageIndex), "drawing", "");
        if (!recogSession.firstPageReady) setRecognitionProgress("drawing", "done");
        maybeRevealAfterFirstPage();
        refreshUiForRecognizedPage(pageIndex);
        return { ok: true, data };
      } catch (err) {
        console.error(`[drawing page ${pageIndex}]`, err);
        markPageTrack(pageIndex, "drawing", "error");
        setRegionError(getOrCreatePage(pageIndex), "drawing", err.message || String(err));
        if (!recogSession.firstPageReady) setRecognitionProgress("drawing", "error");
        maybeRevealAfterFirstPage();
        refreshUiForRecognizedPage(pageIndex);
        return { ok: false, error: err.message };
      }
    })();

    const textTask = (async () => {
      if (stageError || !stagedPath) {
        markPageTrack(pageIndex, "text", "error");
        setTextRegionErrors(getOrCreatePage(pageIndex), stageError || "文本上传失败");
        if (!recogSession.firstPageReady) {
          for (const tab of TEXT_REGION_TABS) setRecognitionProgress(tab.id, "error");
        }
        maybeRevealAfterFirstPage();
        refreshUiForRecognizedPage(pageIndex);
        return [{ page: pageIndex, region: "text", error: stageError || "文本上传失败" }];
      }
      try {
        const pageFailures = await recognizeTextPageViaGateway(stagedPath, pageIndex, file);
        const textError = pageFailures.map((item) => item.error).filter(Boolean).join("\n");
        if (textError) setTextRegionErrors(getOrCreatePage(pageIndex), textError);
        else clearTextRegionErrors(getOrCreatePage(pageIndex));
        markPageTrack(pageIndex, "text", pageFailures.length ? "error" : "done");
        if (!recogSession.firstPageReady) {
          for (const tab of TEXT_REGION_TABS) {
            setRecognitionProgress(tab.id, pageFailures.length ? "error" : "done");
          }
        }
        maybeRevealAfterFirstPage();
        refreshUiForRecognizedPage(pageIndex);
        return pageFailures;
      } catch (err) {
        console.error(`[text page ${pageIndex}]`, err);
        markPageTrack(pageIndex, "text", "error");
        setTextRegionErrors(getOrCreatePage(pageIndex), err.message || String(err));
        if (!recogSession.firstPageReady) {
          for (const tab of TEXT_REGION_TABS) setRecognitionProgress(tab.id, "error");
        }
        maybeRevealAfterFirstPage();
        refreshUiForRecognizedPage(pageIndex);
        return [{ page: pageIndex, region: "text", error: err.message }];
      }
    })();

    const [drawingResult, textFailures] = await Promise.all([drawingTask, textTask]);

    if (drawingResult.ok) {
      drawingResponses.push(drawingResult.data);
    } else {
      failures.push({ page: pageIndex, region: "drawing", error: drawingResult.error });
    }
    failures.push(...textFailures);

    // 兜底收尾，防止某一轨未回调导致该页永久 pending
    finalizePageTrack(pageIndex);
    maybeRevealAfterFirstPage();
    const nextPending = pageIndices.find((p) => !isPageFullySettled(p));
    updateToolbarRecogProgress(nextPending ?? pageIndex);
    refreshUiForRecognizedPage(pageIndex);
    const viewingAfter = state.pages[state.currentPage];
    if (viewingAfter) refreshUiForRecognizedPage(viewingAfter.pageIndex);
  }

  const dimensionResponse = drawingResponses.length
    ? mergeDimensionResponses(drawingResponses)
    : null;

  if (!recogSession.firstPageReady) {
    state.currentPage = 0;
  }
  const focus = state.pages[state.currentPage] || state.pages[0];
  if (focus && state.pdfDoc) {
    const dim = await renderPdfPage(focus.pageIndex);
    applyPageDimensions(focus, dim);
  }

  return {
    page_count: state.pages.length,
    elapsed_sec: (performance.now() - t0) / 1000,
    failures,
    dimensionResponse,
  };
}

async function handleUpload() {
  const file = state.file;
  if (!file) return;

  els.btnUpload.disabled = true;
  initRecognitionProgress();
  setStatus("识别中，请稍候…");

  try {
    const summary = await recognizeAllRegions();
    state.apiResponse = summary;

    if (summary.dimensionResponse) {
      updateMeta(file, summary.dimensionResponse);
      if (!Number.isFinite(Number(summary.dimensionResponse.elapsed_sec))) {
        els.metaElapsed.textContent = `耗时: ${summary.elapsed_sec.toFixed(2)}s`;
      }
    } else {
      updateMetaFromState(file, summary.elapsed_sec);
    }

    renderPageTabs();
    await switchPage(state.currentPage);
    if (summary.failures.length) {
      const hint = summary.failures
        .slice(0, 3)
        .map((f) => (f.region === "text" ? "文本区域" : getRegionTabLabel(f.region)))
        .join("、");
      setStatus(
        `识别完成（${hint}${summary.failures.length > 3 ? " 等" : ""} 部分失败，已成功区域可正常查看）`
      );
    } else {
      setStatus(`识别完成：${summary.page_count} 页`);
    }
  } catch (err) {
    console.error(err);
    setStatus("识别未完成，请稍后重试", true);
  } finally {
    hidePageLoading();
    resetPageRecogTracking();
    els.btnUpload.disabled = false;
  }
}

function notifyParentUploadedFiles(file) {
  try {
    if (!window.parent || window.parent === window) return;
    const files = file?.name ? [file.name] : [];
    window.parent.postMessage(
      { type: "showmeai:tool-upload", files, tool: "image-detect" },
      "*"
    );
  } catch (_) {
    /* ignore */
  }
}

window.addEventListener("message", (e) => {
  const data = e.data;
  if (!data || e.source !== window.parent) return;

  if (data.type === "showmeai:query-upload") {
    try {
      window.parent.postMessage(
        {
          type: "showmeai:tool-upload-state",
          reqId: data.reqId,
          files: state.file?.name ? [state.file.name] : [],
          tool: "image-detect",
        },
        "*"
      );
    } catch (_) {
      /* ignore */
    }
    return;
  }

  if (data.type === "showmeai:capture-lock") {
    document.documentElement.classList.add("feedback-capture-lock");
    try {
      window.parent.postMessage(
        { type: "showmeai:capture-lock-done", reqId: data.reqId },
        "*"
      );
    } catch (_) {
      /* ignore */
    }
    return;
  }

  if (data.type === "showmeai:capture-unlock") {
    document.documentElement.classList.remove("feedback-capture-lock");
  }
});

els.fileInput.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  pageSwitchSeq += 1;
  revokeFileUrl();
  clearPdfPageCache();
  hidePageLoading();
  resetPageRecogTracking();
  state.file = file || null;
  state.pages = [];
  state.apiResponse = null;
  state.currentRegionTab = "drawing";
  state.activeRowIndex = null;
  resetResultSearch();
  clearViewer();
  els.resultList.innerHTML = '<div class="placeholder">开始识别后显示结果</div>';
  els.regionTabs.innerHTML = "";
  els.metaBar.classList.add("hidden");
  els.pageTabs.classList.add("hidden");
  els.fileBtn?.classList.toggle("has-file", Boolean(file));
  notifyParentUploadedFiles(file || null);

  if (file) {
    els.btnUpload.disabled = true;
    setStatus(`正在加载: ${file.name}…`);
    try {
      await previewSelectedFile(file);
      // 选文件后异步归档到本站 uploads/年/月；不阻塞预览与识别
      void archiveDrawingLocally(file);
      els.btnUpload.disabled = false;
      setStatus(`已选择: ${file.name}`);
    } catch (err) {
      console.error(err);
      els.btnUpload.disabled = false;
      setStatus(`预览失败: ${err.message}`, true);
    }
  } else {
    els.btnUpload.disabled = true;
    setStatus("请选择文件");
  }
});

els.btnUpload.addEventListener("click", handleUpload);

window.addEventListener("resize", () => {
  if (!state.pages.length) return;
  refreshViewerWrapSize();
  overviewNeedsFullRefresh = true;
  drawBboxes(state.pages[state.currentPage]);
  if (isPdfPreviewActive()) scheduleTileSync();
});

initViewerControls();
initResultSearchControls();
initLocationOverviewControls();
renderRegionTabs(createEmptyPage(1));
