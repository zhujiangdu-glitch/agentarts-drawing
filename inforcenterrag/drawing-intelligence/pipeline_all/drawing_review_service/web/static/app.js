const state = {
  meta: {
    text_areas: [],
    annotation_classes: [],
    annotation_attributes: [],
    annotation_targets: [],
    legacy_detection_aliases: [],
    rule_types: [],
  },
  rules: [],
  jobs: [],
  jobsListRenderSignature: "",
  selectedJobIds: new Set(),
  currentJob: null,
  currentParseJobId: null,
  currentReportJobId: null,
  /** 审核报告筛选：结论 / 严重度 / 规则包 / 审核区域 */
  reportResultFilter: { status: "", severity: "", packageId: "", area: "" },
  reportCollapsed: { status: {}, nest: {} },
  parsePollTimer: null,
  auditPollTimer: null,
  inProgressJobsPollTimer: null,
  jobProgressSnapshots: {},
  reportLoadSeq: 0,
  parseData: null,
  parseLayoutRegions: [],
  parseLayoutLoadedKey: "",
  bubbleNumberSignature: "",
  bubbleListSignature: "",
  bubbleOrderedItems: null,
  parseCalloutPlanKey: "",
  parseCalloutPlan: null,
  parseCalloutGeoms: null,
  stagedUpload: null,
  prtGroups: [],
  prtModelPool: [],
  prtExcludedIndices: new Set(),
  prtAppendGroupId: null,
  ruleFilter: "all",
  selectedRuleIds: new Set(),
  jobSelectedRuleIds: new Set(),
  jobSearchQuery: "",
  jobFilterResult: "all",
  jobFilterPackage: "all",
  collapsedBatchGroups: new Set(),
  panZoom: null,
  pngPanZoom: null,
  previewPanZoom: null,
  pngPreviewPanZoom: null,
  parseViewerMode: "png",
  previewViewerMode: "png",
  parsePdfViewer: null,
  previewPdfViewer: null,
  previewJob: null,
  previewParseData: null,
  selectedAnnotationId: null,
  selectedReportAnnotationId: null,
  selectedTextItem: null,
  selectedReportTextItem: null,
  // 点击识别结果定位时，相对「框铺满视口」的缩放系数。0.5 约为原先一半。
  focusZoomMultiplier: 0.5,
  standards: [],
  currentStandardId: null,
  currentStandard: null,
  selectedDraftIds: new Set(),
  stdPollTimer: null,
  stdSliceCollapsed: {},
  stdSliceManifest: null,
  stdSelectedSliceId: null,
  stdSourcePageIdx: 0,
  rerunRuleFilter: "all",
  rerunSelectedRuleIds: new Set(),
  rulePackages: [],
  selectedPackageId: "all_rules",
  ruleAreaFilter: "all",
  ruleTargetFilter: "",
  ruleFormatFilter: "all",
  ruleEnabledFilter: "all",
  ruleSourceFilter: "all",
  ruleListSort: "default",
  ruleOrders: {},
  templateConfig: null,
  styleConfig: null,
  configPollTimer: null,
  ruleConditions: [],
  ruleEditorSchema: null,
  ruleEditorSchemaStatus: "idle",
  ruleEntryMode: "natural_language",
  ruleCategoryFilter: "all",
  parseSearchQuery: "",
  parseSearchMatches: [],
  parseSearchIndex: -1,
  jobsLoadPromise: null,
};

const PACKAGE_ICONS = {
  folder: "📁",
  fire: "🔥",
  building: "🏗️",
};

const REVIEW_AREA_OPTIONS = [
  { value: "title_block", label: "标题栏", ruleType: "TEXT_AREA" },
  { value: "bom", label: "明细栏", ruleType: "TEXT_AREA" },
  { value: "revisions", label: "变更栏", ruleType: "TEXT_AREA" },
  { value: "additional_block", label: "附加栏", ruleType: "TEXT_AREA" },
  { value: "technical_requirements", label: "技术要求", ruleType: "TEXT_AREA" },
  { value: "drawing_area", label: "绘图区", ruleType: "KNOWN_ANNOTATION" },
];

const RULE_SOURCE_OPTIONS = [
  { value: "national_standard", label: "国家标准" },
  { value: "industry_standard", label: "行业标准" },
  { value: "enterprise_standard", label: "企业标准" },
  { value: "personal_experience", label: "个人经验" },
  { value: "standard_management", label: "标准管理" },
];

const RULE_SOURCE_LABELS = Object.fromEntries(RULE_SOURCE_OPTIONS.map((x) => [x.value, x.label]));

const REVIEW_AREA_LABELS = Object.fromEntries(REVIEW_AREA_OPTIONS.map((x) => [x.value, x.label]));

const TEXT_AREA_SECTION_COLORS = {
  title_block: "#ef4444",
  bom: "#a855f7",
  revisions: "#f97316",
  additional_block: "#0ea5e9",
  technical_requirements: "#22c55e",
};

const TEXT_AREA_TABS = new Set(["title_block", "bom", "revisions", "additional_block", "technical_requirements"]);

function isHeaderOnlyRow(row) {
  return Boolean(row && typeof row === "object" && row._header_only);
}

function textAreaContentItems(items) {
  return (items || []).filter((row) => !isHeaderOnlyRow(row));
}

function textAreaDisplayCount(block) {
  return textAreaContentItems(block?.items).length;
}

function collectTableDisplayKeys(items) {
  const seen = new Set();
  const keys = [];
  const add = (raw) => {
    const k = String(raw || "").trim();
    if (!k || seen.has(k)) return;
    seen.add(k);
    keys.push(k);
  };
  (items || []).forEach((row) => {
    if (Array.isArray(row?._headers)) {
      row._headers.forEach((h) => add(h));
    }
    Object.keys(row || {}).forEach((k) => {
      if (isTextAreaDisplayColumn(k)) add(k);
    });
  });
  return keys;
}

function isTextAreaDisplayColumn(key) {
  if (!key || key.startsWith("_")) return false;
  if (key.endsWith("_box_page_norm") || key.endsWith("_ocr_line_indices")) return false;
  if (key === "ocr_line_indices" || key === "box_page_norm" || key === "is_inferred") return false;
  // 内部元数据 / 样式明细：不作为业务列平铺（字体字号改由 formatRowFontMeta 展示）
  const hideExact = new Set([
    "cell_ids",
    "label_ids",
    "value_ids",
    "cell_styles",
    "label_cell_styles",
    "value_cell_styles",
    "cell_styles_uniform",
    "label_styles_uniform",
    "value_styles_uniform",
    "font",
    "font_size",
    "font_color",
    "label_font",
    "label_font_size",
    "label_font_color",
    "value_font",
    "value_font_size",
    "value_font_color",
  ]);
  if (hideExact.has(key)) return false;
  if (key.endsWith("_cell_styles") || key.endsWith("_styles_uniform")) return false;
  if (key.endsWith("_font") || key.endsWith("_font_size") || key.endsWith("_font_color")) return false;
  return true;
}

function formatFontSizePt(size) {
  if (size == null || size === "") return "";
  const n = Number(size);
  if (!Number.isFinite(n)) return String(size);
  return `${Number(n.toFixed(2))}pt`;
}

function formatFontMetaChip(font, size, color) {
  const parts = [];
  if (font) parts.push(String(font));
  const sz = formatFontSizePt(size);
  if (sz) parts.push(sz);
  if (!parts.length && !color) return "";
  const colorHtml = color
    ? `<span class="parse-font-swatch" style="background:${escapeHtml(String(color))}" title="${escapeHtml(String(color))}"></span>`
    : "";
  return `<span class="parse-font-chip">${colorHtml}<span>${escapeHtml(parts.join(" · ") || "—")}</span></span>`;
}

/** 折叠摘要用：空白压成单空格后截断（不改动 runs 原文） */
function _textRunsSummaryPreview(text, maxLen = 28) {
  const one = String(text || "").replace(/\s+/g, " ").trim();
  if (!one) return "查看分段";
  if (one.length <= maxLen) return one;
  return `${one.slice(0, maxLen)}…`;
}

/**
 * text_runs 混排：可展开展示。
 * - 折叠：段数 + 拼接预览（截断仅用于摘要）
 * - 展开：每段完整 text（按 run 顺序，原文拼接应等于所属语句）+ 字体芯片
 */
function formatTextRunsChips(runs, mixed) {
  if (!Array.isArray(runs) || runs.length <= 1) return "";
  const usable = runs.filter(
    (r) => r && (r.font || r.font_size != null || r.font_color || String(r.text || "").trim()),
  );
  if (!usable.length) return "";

  // 按 run 顺序直接拼接原文，不插入额外分隔符
  const joined = usable.map((r) => String(r.text ?? "")).join("");
  const rows = usable
    .map((r, i) => {
      const chip = formatFontMetaChip(r.font, r.font_size, r.font_color);
      const full = String(r.text ?? "");
      const label = full.length ? full : `段${i + 1}`;
      if (!chip && !full) return "";
      return `<div class="parse-font-pair parse-font-run"><span class="parse-font-pair-label parse-font-run-text">${escapeHtml(label)}</span>${chip || ""}</div>`;
    })
    .filter(Boolean);
  if (!rows.length) return "";

  const badge = mixed ? "混排 · " : "";
  return `<details class="parse-runs-details" onclick="event.stopPropagation()">
    <summary class="parse-runs-summary">
      <span class="parse-runs-summary-badge">${badge}${usable.length}段</span>
      <span class="parse-runs-summary-preview">${escapeHtml(_textRunsSummaryPreview(joined))}</span>
    </summary>
    <div class="parse-font-meta parse-runs-expanded">${rows.join("")}</div>
  </details>`;
}

function styleHasTextRuns(style) {
  return Array.isArray(style?.text_runs) && style.text_runs.length > 1;
}

/** 从 title/附加栏/明细/变更行提取可读的字体字号展示 HTML */
function formatRowFontMeta(row, area) {
  if (!row || typeof row !== "object") return "";
  if (area === "title_block" || area === "additional_block") {
    const labelRuns = formatTextRunsChips(
      row.label_cell_styles?.[0]?.text_runs || row.label_text_runs,
      row.label_cell_styles?.[0]?.text_runs_mixed || row.label_text_runs_mixed,
    );
    const valueRuns = formatTextRunsChips(
      row.value_cell_styles?.[0]?.text_runs || row.value_text_runs,
      row.value_cell_styles?.[0]?.text_runs_mixed || row.value_text_runs_mixed,
    );
    const labelChip = labelRuns || formatFontMetaChip(row.label_font, row.label_font_size, row.label_font_color);
    const valueChip = valueRuns || formatFontMetaChip(row.value_font, row.value_font_size, row.value_font_color);
    if (!labelChip && !valueChip) return "";
    const bits = [];
    if (labelChip) bits.push(`<span class="parse-font-pair"><span class="parse-font-pair-label">标签</span>${labelChip}</span>`);
    if (valueChip) bits.push(`<span class="parse-font-pair"><span class="parse-font-pair-label">值</span>${valueChip}</span>`);
    return `<div class="parse-font-meta">${bits.join("")}</div>`;
  }
  const styles = Array.isArray(row.cell_styles) ? row.cell_styles : [];
  const mixedStyle = styles.find((s) => styleHasTextRuns(s) || s?.text_runs_mixed);
  if (mixedStyle) {
    const runsHtml = formatTextRunsChips(mixedStyle.text_runs, mixedStyle.text_runs_mixed);
    if (runsHtml) return runsHtml;
  }
  const chip = formatFontMetaChip(row.font, row.font_size, row.font_color);
  if (chip) return `<div class="parse-font-meta">${chip}</div>`;
  return "";
}

function rowHasFontMeta(row, area) {
  return Boolean(formatRowFontMeta(row, area));
}

/** 标题栏：标签 / 值各自下方的字体色块 */
function formatTitleCellWithFont(textHtml, font, size, color, styleExtra) {
  const runsHtml = styleHasTextRuns(styleExtra)
    ? formatTextRunsChips(styleExtra.text_runs, styleExtra.text_runs_mixed)
    : "";
  const chip = runsHtml || formatFontMetaChip(font, size, color);
  if (!chip) return textHtml || "—";
  const chipBlock = (chip.startsWith("<div") || chip.startsWith("<details"))
    ? chip
    : `<div class="parse-font-meta">${chip}</div>`;
  return `<div class="parse-cell-stack"><div class="parse-cell-text">${textHtml || "—"}</div>${chipBlock}</div>`;
}

/** 明细/变更：按列值匹配 cell_styles，否则用行级 font；有 text_runs 以 runs 为准展示 */
function formatBusinessCellWithFont(row, colKey, textHtml) {
  const styles = Array.isArray(row?.cell_styles) ? row.cell_styles : [];
  const cellText = row?.[colKey] == null ? "" : String(row[colKey]);
  let matched = styles.find((s) => String(s?.text ?? "").trim() === cellText.trim());
  if (!matched && styles.length === 1) matched = styles[0];
  if (matched && styleHasTextRuns(matched)) {
    const runsHtml = formatTextRunsChips(matched.text_runs, matched.text_runs_mixed);
    if (runsHtml) {
      return `<div class="parse-cell-stack"><div class="parse-cell-text">${textHtml || "—"}</div>${runsHtml}</div>`;
    }
  }
  const font = matched?.font ?? row?.font;
  const size = matched?.font_size ?? row?.font_size;
  const color = matched?.font_color ?? row?.font_color;
  const chip = formatFontMetaChip(font, size, color);
  if (!chip) return textHtml || "—";
  return `<div class="parse-cell-stack"><div class="parse-cell-text">${textHtml || "—"}</div>${chip}</div>`;
}

function getTextAreaRegions(data) {
  const d = data || state.parseData || state.previewParseData;
  return d?.text_area_regions || d?.text_coord?.text_area_regions || {};
}

function textAreaDisplayLabel(areaId) {
  return REVIEW_AREA_LABELS[areaId] || PARSE_TAB_LABELS[areaId] || areaId;
}

const FORMAT_OPTIONS = ["PDF", "DWG", "Prt"];

const RULE_COND_OPS_FIELD = [
  { value: "eq", label: "等于" },
  { value: "neq", label: "不等于" },
  { value: "contains", label: "包含" },
  { value: "not_contains", label: "不包含" },
  { value: "empty", label: "为空" },
  { value: "not_empty", label: "不为空" },
  { value: "char_type_includes", label: "字符类型包括" },
  { value: "char_type_excludes", label: "字符类型不包括" },
];
const RULE_COND_OPS_TECH = [
  { value: "contains", label: "包含" },
  { value: "not_contains", label: "不包含" },
];
const RULE_COND_OPS_DRAWING = [
  { value: "eq", label: "等于" },
  { value: "neq", label: "不等于" },
  { value: "contains", label: "包含" },
  { value: "not_contains", label: "不包含" },
  { value: "empty", label: "为空" },
  { value: "not_empty", label: "不为空" },
  { value: "gt", label: "大于" },
  { value: "gte", label: "大于或等于" },
  { value: "lt", label: "小于" },
  { value: "lte", label: "小于或等于" },
];
const RULE_COND_NO_VALUE_OPS = new Set(["empty", "not_empty"]);

const CHAR_TYPE_VALUE_OPTIONS = [
  "汉字",
  "字母",
  "大写字母",
  "小写字母",
  "整数",
  "1位小数",
  "2位小数",
  "3位小数",
  "特殊符号",
  "日期",
];

function isCharTypeOperator(op) {
  return op === "char_type_includes" || op === "char_type_excludes";
}

function parseCharTypeValue(raw) {
  if (!raw) return [];
  return String(raw)
    .split(/[；;]/)
    .map((s) => s.trim())
    .filter(Boolean);
}
const RULE_COND_FIELD_AREAS = new Set(["title_block", "bom", "revisions", "additional_block"]);

const RULES_TABLE_COLUMNS = [
  { id: "check", label: "", className: "col-check", draggable: false, width: "46px" },
  { id: "name", label: "规则名称", className: "col-name", width: "148px" },
  { id: "category", label: "类别", className: "col-category", width: "90px" },
  { id: "formats", label: "适用图纸格式", className: "col-formats", width: "100px" },
  { id: "area", label: "审查图纸区域", className: "col-area", width: "168px" },
  { id: "source", label: "规则来源", className: "col-source", width: "96px" },
  // 展示规则关联的全部规则包（badge）；与「规则来源」(国标/行标/企标) 区分
  { id: "package_source", label: "关联规则包", className: "col-package-source", width: "200px" },
  // 判定逻辑不设固定占比，吃掉表格剩余宽度，保证默认可读
  { id: "logic", label: "判定逻辑", className: "col-logic" },
  { id: "examples", label: "正/反例", className: "col-examples", width: "148px" },
  { id: "enabled", label: "启用", className: "col-enabled", draggable: false, width: "72px" },
];

const RULES_TABLE_COL_ORDER_KEY = "drawing_review_rules_table_col_order";

const CONFIG_AREAS = [
  { id: "title_block", label: "标题栏" },
  { id: "bom", label: "明细表" },
  { id: "revisions", label: "变更栏" },
  { id: "additional_block", label: "附加栏" },
];

const PARSE_TAB_LABELS = {
  title_block: "标题栏",
  bom: "明细栏",
  revisions: "变更栏",
  additional_block: "附加栏",
  technical_requirements: "技术要求",
  annotations: "绘图区",
};

const UI = {
  specialAnnotation: "标注信息",
  specialAnnotationShort: "绘图区",
  specialAnnotationExtract: "绘图区信息提取",
  annotationRuleType: "标注信息",
  textRuleType: "文本",
  drawingAreaLabel: "绘图区",
};

async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    ...opts,
  });
  if (res.status === 401) {
    const next = encodeURIComponent(window.location.pathname + window.location.search);
    window.location.href = `/login?next=${next}`;
    throw new Error("未登录或会话已过期");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = err.detail;
    const message = typeof detail === "string"
      ? detail
      : (detail && typeof detail === "object" && detail.message) || res.statusText;
    throw new Error(message || res.statusText);
  }
  return res.json();
}

async function initAuthHeader() {
  const nameEl = $("header-user-name");
  const logoutBtn = $("btn-logout");
  if (!nameEl || !logoutBtn) return;
  try {
    const data = await api("/api/auth/me");
    const user = data.user || {};
    const authEnabled = data.auth_enabled !== false;
    const label = user.user_name || user.user_code || user.user_id || "";
    nameEl.textContent = label ? `${label}` : "";
    if (!authEnabled) {
      logoutBtn.classList.add("hidden");
      return;
    }
    logoutBtn.addEventListener("click", async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
      } catch (e) {
        console.warn("logout:", e);
      }
      window.location.href = "/login";
    });
  } catch (e) {
    console.warn("[auth]", e);
  }
}

function $(id) { return document.getElementById(id); }

let _confirmResolve = null;
const DISPLAY_NAME_MAX = 100;
const CONFIG_FIELD_NAME_MAX = 30;

function truncateDisplayName(text, max = DISPLAY_NAME_MAX) {
  const chars = Array.from(String(text ?? ""));
  if (chars.length <= max) return chars.join("");
  return `${chars.slice(0, max).join("")}…`;
}

function showConfirm(message, { title = "请确认", confirmText = "确定", cancelText = "取消", danger = false, extraHtml = "", hint = "" } = {}) {
  return new Promise((resolve) => {
    const modal = $("app-confirm-modal");
    const titleEl = $("app-confirm-title");
    const msgEl = $("app-confirm-message");
    const extraEl = $("app-confirm-extra");
    const okBtn = $("app-confirm-ok");
    if (!modal || !titleEl || !msgEl || !okBtn) {
      resolve(window.confirm(message));
      return;
    }
    titleEl.textContent = title;
    msgEl.textContent = message;
    if (hint) msgEl.setAttribute("title", hint);
    else msgEl.removeAttribute("title");
    if (extraEl) {
      if (extraHtml) {
        extraEl.innerHTML = extraHtml;
        extraEl.classList.remove("hidden");
      } else {
        extraEl.innerHTML = "";
        extraEl.classList.add("hidden");
      }
    }
    okBtn.textContent = confirmText;
    okBtn.className = danger ? "btn danger sm" : "btn primary sm";
    $("app-confirm-cancel").textContent = cancelText;
    _confirmResolve = resolve;
    modal.classList.remove("hidden");
    okBtn.focus();
  });
}

function closeConfirm(result) {
  $("app-confirm-modal")?.classList.add("hidden");
  $("app-confirm-extra")?.classList.add("hidden");
  $("app-confirm-extra") && ($("app-confirm-extra").innerHTML = "");
  $("app-confirm-message")?.removeAttribute("title");
  if (_confirmResolve) {
    _confirmResolve(result);
    _confirmResolve = null;
  }
}

let _promptResolve = null;
let _promptTrimOnSubmit = true;

function showPrompt(message, { title = "请输入", defaultValue = "", confirmText = "确定", cancelText = "取消", trim = true } = {}) {
  return new Promise((resolve) => {
    const modal = $("app-prompt-modal");
    const input = $("app-prompt-input");
    if (!modal || !input) {
      resolve(window.prompt(message));
      return;
    }
    $("app-prompt-title").textContent = title;
    $("app-prompt-label").textContent = message;
    input.value = defaultValue;
    $("app-prompt-ok").textContent = confirmText;
    $("app-prompt-cancel").textContent = cancelText;
    _promptTrimOnSubmit = trim !== false;
    _promptResolve = resolve;
    modal.classList.remove("hidden");
    input.focus();
    input.select();
  });
}

function closePrompt(submit) {
  const modal = $("app-prompt-modal");
  const input = $("app-prompt-input");
  modal?.classList.add("hidden");
  if (_promptResolve) {
    if (submit) {
      const raw = input?.value ?? "";
      _promptResolve(_promptTrimOnSubmit ? raw.trim() : raw);
    } else {
      _promptResolve(null);
    }
    _promptResolve = null;
  }
}

let _colorPickerResolve = null;

function normalizeHexColor(value) {
  let s = String(value || "").trim();
  if (!s) return "";
  if (!s.startsWith("#")) s = `#${s}`;
  if (!/^#[0-9a-fA-F]{6}$/.test(s)) return "";
  return s.toLowerCase();
}

function hexColorToRgb(hex) {
  const norm = normalizeHexColor(hex);
  if (!norm) return { r: 0, g: 0, b: 0 };
  const h = norm.slice(1);
  return {
    r: parseInt(h.slice(0, 2), 16),
    g: parseInt(h.slice(2, 4), 16),
    b: parseInt(h.slice(4, 6), 16),
  };
}

function rgbToHexColor(r, g, b) {
  const clamp = (n) => Math.max(0, Math.min(255, Number(n) || 0));
  return `#${[clamp(r), clamp(g), clamp(b)]
    .map((n) => n.toString(16).padStart(2, "0"))
    .join("")}`;
}

function syncColorPickerFields(hex) {
  const norm = normalizeHexColor(hex) || "#000000";
  const native = $("app-color-native");
  const hexInput = $("app-color-hex");
  const rInput = $("app-color-r");
  const gInput = $("app-color-g");
  const bInput = $("app-color-b");
  const preview = $("app-color-preview");
  const { r, g, b } = hexColorToRgb(norm);
  if (native) native.value = norm;
  if (hexInput) hexInput.value = norm;
  if (rInput) rInput.value = String(r);
  if (gInput) gInput.value = String(g);
  if (bInput) bInput.value = String(b);
  if (preview) preview.style.background = norm;
}

function showColorPicker({ title = "选择颜色", defaultColor = "#000000" } = {}) {
  return new Promise((resolve) => {
    const modal = $("app-color-picker-modal");
    if (!modal) {
      resolve(window.prompt("请输入颜色 (#RRGGBB 或 r=255,g=0,b=0)", defaultColor));
      return;
    }
    $("app-color-picker-title").textContent = title;
    syncColorPickerFields(defaultColor || "#000000");
    _colorPickerResolve = resolve;
    modal.classList.remove("hidden");
    $("app-color-hex")?.focus();
  });
}

function closeColorPicker(submit) {
  const modal = $("app-color-picker-modal");
  modal?.classList.add("hidden");
  if (!_colorPickerResolve) return;
  if (!submit) {
    _colorPickerResolve(null);
    _colorPickerResolve = null;
    return;
  }
  const hex = normalizeHexColor($("app-color-hex")?.value || $("app-color-native")?.value);
  const rgbText = `r=${$("app-color-r")?.value || 0},g=${$("app-color-g")?.value || 0},b=${$("app-color-b")?.value || 0}`;
  _colorPickerResolve(hex || rgbText);
  _colorPickerResolve = null;
}

function setupColorPickerModal() {
  $("app-color-picker-cancel")?.addEventListener("click", () => closeColorPicker(false));
  $("app-color-picker-ok")?.addEventListener("click", () => closeColorPicker(true));
  $("app-color-picker-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "app-color-picker-modal") closeColorPicker(false);
  });
  $("app-color-native")?.addEventListener("input", (e) => syncColorPickerFields(e.target.value));
  $("app-color-hex")?.addEventListener("input", (e) => syncColorPickerFields(e.target.value));
  const onRgbInput = () => {
    const hex = rgbToHexColor(
      $("app-color-r")?.value,
      $("app-color-g")?.value,
      $("app-color-b")?.value,
    );
    syncColorPickerFields(hex);
  };
  $("app-color-r")?.addEventListener("input", onRgbInput);
  $("app-color-g")?.addEventListener("input", onRgbInput);
  $("app-color-b")?.addEventListener("input", onRgbInput);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("app-color-picker-modal")?.classList.contains("hidden")) {
      closeColorPicker(false);
    }
  });
}

function setupConfirmModal() {
  $("app-confirm-cancel")?.addEventListener("click", () => closeConfirm(false));
  $("app-confirm-ok")?.addEventListener("click", () => closeConfirm(true));
  $("app-confirm-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "app-confirm-modal") closeConfirm(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("app-confirm-modal")?.classList.contains("hidden")) {
      closeConfirm(false);
    }
  });
}

function setupPromptModal() {
  $("app-prompt-cancel")?.addEventListener("click", () => closePrompt(false));
  $("app-prompt-ok")?.addEventListener("click", () => closePrompt(true));
  $("app-prompt-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "app-prompt-modal") closePrompt(false);
  });
  $("app-prompt-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      closePrompt(true);
    }
    if (e.key === "Escape") {
      e.preventDefault();
      closePrompt(false);
    }
  });
}

let lightboxRotationDeg = 0;
let lightboxContext = null;

function clearLightboxImageSize() {
  const img = $("lightbox-img");
  if (!img) return;
  img.style.width = "";
  img.style.height = "";
}

/** 按旋转后的视觉边界适配 stage：只缩小、不放大，避免 90° 后溢出被截断 */
function fitLightboxImage() {
  const img = $("lightbox-img");
  const stage = document.querySelector(".lightbox-stage");
  if (!img || !stage) return;

  const apply = () => {
    const cw = stage.clientWidth;
    const ch = stage.clientHeight;
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    if (!cw || !ch || !nw || !nh) return;

    const sideways = lightboxRotationDeg % 180 !== 0;
    const visualW = sideways ? nh : nw;
    const visualH = sideways ? nw : nh;
    const fitScale = Math.min(cw / visualW, ch / visualH);
    const scale = Math.min(fitScale, 1);

    img.style.width = `${Math.max(1, Math.round(nw * scale))}px`;
    img.style.height = `${Math.max(1, Math.round(nh * scale))}px`;
  };

  if (img.complete && img.naturalWidth) requestAnimationFrame(apply);
  else img.onload = () => requestAnimationFrame(apply);
}

function resetLightboxRotation() {
  lightboxRotationDeg = 0;
  const img = $("lightbox-img");
  if (!img) return;
  img.style.transform = "rotate(0deg)";
  clearLightboxImageSize();
}

function applyLightboxRotation() {
  const img = $("lightbox-img");
  if (!img) return;
  img.style.transform = `rotate(${lightboxRotationDeg}deg)`;
  fitLightboxImage();
}

function rotateLightbox(delta) {
  lightboxRotationDeg = (lightboxRotationDeg + delta + 360) % 360;
  applyLightboxRotation();
}

function loadImageElement(src) {
  return new Promise((resolve, reject) => {
    const probe = new Image();
    probe.onload = () => resolve(probe);
    probe.onerror = () => reject(new Error("图片加载失败"));
    probe.src = src;
  });
}

function setFileInputFiles(input, file) {
  if (!input || !file) return;
  const dt = new DataTransfer();
  dt.items.add(file);
  input.files = dt.files;
}

async function renderRotatedImageFile(src, rotationDeg, fileName = "image.png", mimeType = "image/png") {
  const deg = ((Math.round(rotationDeg) % 360) + 360) % 360;
  if (deg === 0) return null;
  const img = await loadImageElement(src);
  const w = img.naturalWidth;
  const h = img.naturalHeight;
  if (!w || !h) throw new Error("无法读取图片尺寸");
  const canvas = document.createElement("canvas");
  const sideways = deg % 180 !== 0;
  canvas.width = sideways ? h : w;
  canvas.height = sideways ? w : h;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("无法创建画布");
  ctx.translate(canvas.width / 2, canvas.height / 2);
  ctx.rotate((deg * Math.PI) / 180);
  ctx.drawImage(img, -w / 2, -h / 2);
  const outMime = String(mimeType || "image/png").startsWith("image/") ? mimeType : "image/png";
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, outMime, 0.92));
  if (!blob) throw new Error("旋转图片失败");
  const ext = outMime === "image/jpeg" ? ".jpg" : outMime === "image/webp" ? ".webp" : ".png";
  const base = String(fileName || "image").replace(/\.[^.]+$/, "") || "image";
  return new File([blob], `${base}${ext}`, { type: blob.type || outMime });
}

async function applyRotationToExampleRow(row, deg) {
  if (!row || !deg) return;
  const thumbImg = row.querySelector(".ex-thumb");
  const fileInput = row.querySelector(".ex-file");
  const src = thumbImg?.currentSrc || thumbImg?.src;
  if (!src) return;

  const sourceFile = fileInput?.files?.[0];
  const fileName = sourceFile?.name || thumbImg?.alt || "image.png";
  const mime = sourceFile?.type || "image/png";
  const rotated = await renderRotatedImageFile(src, deg, fileName, mime);
  if (!rotated) return;

  revokeExampleThumb(row);
  const url = URL.createObjectURL(rotated);
  row.dataset.objectUrl = url;
  if (thumbImg) {
    thumbImg.src = url;
    thumbImg.alt = rotated.name;
  }

  if (fileInput) {
    setFileInputFiles(fileInput, rotated);
    return;
  }

  if (row.classList.contains("readonly")) {
    row._pendingRotatedFile = rotated;
    row.dataset.pendingRotationReplace = "1";
  }
}

async function persistLightboxRotationIfNeeded() {
  if (!lightboxContext?.persistRotation || !lightboxContext.exampleRow) return;
  if (!lightboxRotationDeg) return;
  await applyRotationToExampleRow(lightboxContext.exampleRow, lightboxRotationDeg);
  lightboxRotationDeg = 0;
  const img = $("lightbox-img");
  if (img) img.style.transform = "rotate(0deg)";
}

function openImageLightbox(src, caption = "", options = {}) {
  const box = $("image-lightbox");
  const img = $("lightbox-img");
  if (!box || !img || !src) return;
  lightboxContext = options.persistRotation
    ? { persistRotation: true, exampleRow: options.exampleRow || null }
    : null;
  resetLightboxRotation();
  img.onload = () => fitLightboxImage();
  img.src = src;
  const overModal = Boolean(document.querySelector(".modal-overlay:not(.hidden)"));
  box.classList.toggle("over-modal", overModal);
  box.classList.remove("hidden");
  document.body.classList.add("lightbox-open");
  if (img.complete) fitLightboxImage();
  $("lightbox-caption").textContent = caption || "";
  const hint = $("lightbox-persist-hint");
  if (hint) hint.classList.toggle("hidden", !lightboxContext?.persistRotation);
}

async function closeImageLightbox() {
  const box = $("image-lightbox");
  if (!box || box.classList.contains("hidden")) return;
  try {
    await persistLightboxRotationIfNeeded();
  } catch (e) {
    alert(e.message || "保存旋转后的图片失败");
    return;
  }
  box.classList.add("hidden");
  box.classList.remove("over-modal");
  resetLightboxRotation();
  lightboxContext = null;
  $("lightbox-img").removeAttribute("src");
  $("lightbox-persist-hint")?.classList.add("hidden");
  document.body.classList.remove("lightbox-open");
}

function bindThumbLightbox(img, caption = "") {
  if (!img) return;
  img.style.cursor = "zoom-in";
  img.title = "点击放大";
  if (img.dataset.lightboxBound === "1") return;
  img.dataset.lightboxBound = "1";
  img.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    const row = img.closest(".example-row");
    const ruleForm = $("rule-form-modal");
    const persistRotation = Boolean(
      row &&
      ruleForm &&
      !ruleForm.classList.contains("hidden") &&
      $("rule-form-card")?.contains(row),
    );
    openImageLightbox(img.src, caption || img.alt || "", {
      persistRotation,
      exampleRow: persistRotation ? row : null,
    });
  });
}

function setupImageLightbox() {
  const closeLightboxSafe = () => {
    closeImageLightbox().catch((e) => alert(e.message || "关闭预览失败"));
  };
  $("lightbox-close")?.addEventListener("click", closeLightboxSafe);
  $("lightbox-backdrop")?.addEventListener("click", closeLightboxSafe);
  $("lightbox-rotate-left")?.addEventListener("click", (e) => {
    e.stopPropagation();
    rotateLightbox(-90);
  });
  $("lightbox-rotate-right")?.addEventListener("click", (e) => {
    e.stopPropagation();
    rotateLightbox(90);
  });
  $("lightbox-footer")?.addEventListener("click", (e) => {
    e.stopPropagation();
  });
  window.addEventListener("resize", () => {
    const box = $("image-lightbox");
    if (box && !box.classList.contains("hidden")) fitLightboxImage();
  });
  document.addEventListener("keydown", (e) => {
    const box = $("image-lightbox");
    if (!box || box.classList.contains("hidden")) return;
    if (e.key === "Escape") {
      closeImageLightbox().catch((err) => alert(err.message || "关闭预览失败"));
      return;
    }
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      rotateLightbox(-90);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      rotateLightbox(90);
    }
  });
}

const APP_TAB_IDS = ["review", "parse", "report", "jobs", "rules", "config", "standards"];

function parseTabFromHash(hash = location.hash) {
  const raw = String(hash || "").replace(/^#\/?/, "").split(/[/?#]/)[0];
  return APP_TAB_IDS.includes(raw) ? raw : "review";
}

function setTabHash(tabId) {
  const next = `#/${tabId}`;
  if (location.hash === next) return;
  // replaceState：切页不堆浏览器历史；刷新可还原
  history.replaceState(null, "", `${location.pathname}${location.search}${next}`);
}

/** 切换顶栏页卡；updateHash=false 用于 hashchange / 启动还原，避免循环写 hash。 */
function activateTab(tabId, { updateHash = true } = {}) {
  const id = APP_TAB_IDS.includes(tabId) ? tabId : "review";
  const btn = document.querySelector(`.tab[data-tab="${id}"]`);
  const panel = $(`panel-${id}`);
  if (!btn || !panel) return;

  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p === panel));

  if (updateHash) setTabHash(id);

  if (id === "parse" || id === "report") {
    ensureJobsLoaded().then(() => renderJobPickers()).catch(console.error);
  }
  if (id === "report") {
    requestAnimationFrame(() => fitReportPreviewViewport());
  }
  if (id === "standards") {
    loadStandards().catch(console.error);
  }
  if (id === "rules") {
    loadTemplateConfig({ silent: true }).catch(console.error);
  }
  if (id === "config") {
    loadTemplateConfig().catch(console.error);
  }
  if (id === "jobs") {
    ensureJobsLoaded().catch(console.error);
  }
  syncAppHeaderHeight();
}

function setupTabs() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => activateTab(btn.dataset.tab));
  });
  window.addEventListener("hashchange", () => {
    activateTab(parseTabFromHash(location.hash), { updateHash: false });
  });
  // 启动：按 URL hash 还原页卡（无 hash 则落到新建任务）
  activateTab(parseTabFromHash(location.hash), { updateHash: true });
}

function stopConfigPoll() {
  if (state.configPollTimer) {
    clearInterval(state.configPollTimer);
    state.configPollTimer = null;
  }
}

function startConfigPoll() {
  stopConfigPoll();
  state.configPollTimer = setInterval(() => {
    loadTemplateConfig({ silent: true }).catch(console.error);
  }, 2000);
}

async function loadTemplateConfig({ silent = false } = {}) {
  const [tplData, styleData] = await Promise.all([
    api("/api/template-config"),
    api("/api/style-config").catch((err) => {
      console.error(err);
      return state.styleConfig || { fonts: [], colors: [] };
    }),
  ]);
  state.templateConfig = tplData;
  state.styleConfig = styleData;
  renderTemplateConfig(tplData);
  renderStyleConfig(styleData);
  window.TextRuleEditor?.applyStyleConfig?.(styleData);
  const job = tplData.job;
  if (job && job.status === "running") {
    startConfigPoll();
  } else {
    stopConfigPoll();
  }
  if (!silent && job && (job.status === "done" || job.status === "failed")) {
    const statusEl = $("config-upload-status");
    if (statusEl && job.status === "done") {
      statusEl.textContent = "字段抽取完成";
      statusEl.classList.remove("hidden", "fail-text");
    } else if (statusEl && job.status === "failed") {
      statusEl.textContent = job.error_message || "部分或全部模块解析失败，请查看下方进度";
      statusEl.classList.remove("hidden");
      statusEl.classList.add("fail-text");
    }
  }
}

function renderStyleConfig(data) {
  if (!data) return;
  renderStyleFontList(data.fonts || []);
  renderStyleColorList(data.colors || []);
}

function renderStyleFontList(fonts) {
  const list = $("config-font-list");
  if (!list) return;
  list.innerHTML = "";
  if (!fonts.length) {
    list.innerHTML = `<li class="config-style-empty muted sm">暂无字体，请点击「添加字体」</li>`;
    return;
  }
  fonts.forEach((item) => {
    const name = item.name || item.label_zh || item.value || "";
    const li = document.createElement("li");
    li.className = "config-style-item";
    li.innerHTML = `
      <div class="config-style-main">
        <span class="config-style-label" title="${escapeHtml(name)}">${escapeHtml(truncateDisplayName(name, CONFIG_FIELD_NAME_MAX))}</span>
      </div>
      <div class="config-style-actions">
        <button type="button" class="btn ghost sm config-style-edit-font" data-font-id="${escapeHtml(item.id)}">编辑</button>
        <button type="button" class="btn ghost danger sm config-style-delete-font" data-font-id="${escapeHtml(item.id)}">删除</button>
      </div>`;
    list.appendChild(li);
  });
}

function formatColorDisplay(hex) {
  const norm = normalizeHexColor(hex);
  if (!norm) return String(hex || "");
  const { r, g, b } = hexColorToRgb(norm);
  return `${norm} · r=${r},g=${g},b=${b}`;
}

function renderStyleColorList(colors) {
  const list = $("config-color-list");
  if (!list) return;
  list.innerHTML = "";
  if (!colors.length) {
    list.innerHTML = `<li class="config-style-empty muted sm">暂无颜色，请点击「添加颜色」</li>`;
    return;
  }
  colors.forEach((item) => {
    const hex = normalizeHexColor(item.hex || item.color || item.value) || "#000000";
    const li = document.createElement("li");
    li.className = "config-style-item";
    li.innerHTML = `
      <div class="config-style-main">
        <span class="config-style-swatch" style="background:${escapeHtml(hex)}" title="${escapeHtml(hex)}"></span>
        <span class="config-style-label">${escapeHtml(formatColorDisplay(hex))}</span>
      </div>
      <div class="config-style-actions">
        <button type="button" class="btn ghost sm config-style-edit-color" data-color-id="${escapeHtml(item.id)}">编辑</button>
        <button type="button" class="btn ghost danger sm config-style-delete-color" data-color-id="${escapeHtml(item.id)}">删除</button>
      </div>`;
    list.appendChild(li);
  });
}

function styleFontDisplayName(item) {
  return String(item?.name || item?.label_zh || item?.value || "").trim();
}

function styleFontStoredName(item) {
  return String(item?.name || item?.label_zh || item?.value || "");
}

function findExistingStyleFont(name, excludeId = "") {
  const needle = String(name ?? "");
  if (!needle) return null;
  return (state.styleConfig?.fonts || []).find((f) => {
    const id = f.id || f.entry_id || "";
    return styleFontStoredName(f) === needle && id !== excludeId;
  }) || null;
}

async function showDuplicateNameNotice(kind, name, title) {
  await showConfirm(`${kind}「${truncateDisplayName(name)}」已存在，无需重复添加。`, {
    title,
    confirmText: "知道了",
    hint: name,
  });
}

async function addStyleFontPrompt() {
  const name = await showPrompt("字体名称：", { title: "添加字体", trim: false });
  if (!name) return;
  const hit = findExistingStyleFont(name);
  if (hit) {
    await showDuplicateNameNotice("字体", styleFontStoredName(hit) || name, "添加字体");
    return;
  }
  const data = await api("/api/style-config/fonts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  state.styleConfig = data;
  renderStyleConfig(data);
  window.TextRuleEditor?.applyStyleConfig?.(data);
}

async function editStyleFont(entryId) {
  const item = (state.styleConfig?.fonts || []).find((f) => f.id === entryId);
  if (!item) return;
  const name = await showPrompt("字体名称：", {
    title: "编辑字体",
    defaultValue: item.name || item.label_zh || item.value || "",
    trim: false,
  });
  if (!name) return;
  const hit = findExistingStyleFont(name, entryId);
  if (hit) {
    await showDuplicateNameNotice("字体", styleFontStoredName(hit) || name, "编辑字体");
    return;
  }
  const data = await api(`/api/style-config/fonts/${encodeURIComponent(entryId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  state.styleConfig = data;
  renderStyleConfig(data);
  window.TextRuleEditor?.applyStyleConfig?.(data);
}

async function deleteStyleFont(entryId) {
  const item = (state.styleConfig?.fonts || []).find((f) => f.id === entryId);
    const name = item?.name || item?.label_zh || item?.value || entryId;
  if (!(await showConfirm(`确定删除字体「${truncateDisplayName(name)}」？`, { title: "删除字体", danger: true, hint: name }))) return;
  const data = await api(`/api/style-config/fonts/${encodeURIComponent(entryId)}`, { method: "DELETE" });
  state.styleConfig = data;
  renderStyleConfig(data);
  window.TextRuleEditor?.applyStyleConfig?.(data);
}

function styleColorStoredHex(item) {
  return String(item?.hex || item?.color || item?.value || "");
}

function colorHexForDuplicateCompare(value) {
  return normalizeHexColor(value);
}

function findExistingStyleColor(hex, excludeId = "") {
  const needle = colorHexForDuplicateCompare(hex);
  if (!needle) return null;
  return (state.styleConfig?.colors || []).find((c) => {
    const id = c.id || c.entry_id || "";
    return colorHexForDuplicateCompare(styleColorStoredHex(c)) === needle && id !== excludeId;
  }) || null;
}

async function addStyleColorPrompt() {
  const color = await showColorPicker({ title: "添加颜色", defaultColor: "#000000" });
  if (!color) return;
  const hit = findExistingStyleColor(color);
  if (hit) {
    const label = formatColorDisplay(styleColorStoredHex(hit) || color);
    await showDuplicateNameNotice("颜色", label, "添加颜色");
    return;
  }
  const data = await api("/api/style-config/colors", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ color }),
  });
  state.styleConfig = data;
  renderStyleConfig(data);
  window.TextRuleEditor?.applyStyleConfig?.(data);
}

async function editStyleColor(entryId) {
  const item = (state.styleConfig?.colors || []).find((c) => c.id === entryId);
  if (!item) return;
  const defaultColor = normalizeHexColor(item.hex || item.color || item.value) || "#000000";
  const color = await showColorPicker({ title: "编辑颜色", defaultColor });
  if (!color) return;
  const hit = findExistingStyleColor(color, entryId);
  if (hit) {
    const label = formatColorDisplay(styleColorStoredHex(hit) || color);
    await showDuplicateNameNotice("颜色", label, "编辑颜色");
    return;
  }
  const data = await api(`/api/style-config/colors/${encodeURIComponent(entryId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ color }),
  });
  state.styleConfig = data;
  renderStyleConfig(data);
  window.TextRuleEditor?.applyStyleConfig?.(data);
}

async function deleteStyleColor(entryId) {
  const item = (state.styleConfig?.colors || []).find((c) => c.id === entryId);
  const hex = item?.hex || item?.color || item?.value || entryId;
  if (!(await showConfirm(`确定删除颜色「${hex}」？`, { title: "删除颜色", danger: true }))) return;
  const data = await api(`/api/style-config/colors/${encodeURIComponent(entryId)}`, { method: "DELETE" });
  state.styleConfig = data;
  renderStyleConfig(data);
  window.TextRuleEditor?.applyStyleConfig?.(data);
}

function renderTemplateConfig(data) {
  if (!data) return;
  CONFIG_AREAS.forEach(({ id }) => {
    renderConfigFieldTags(id, (data.fields || {})[id] || []);
  });
  renderConfigProgress(data.job);
  renderConfigTemplates(data.templates || []);
  renderRuleConditions();
}

function renderConfigFieldTags(area, fields) {
  const box = $(`config-fields-${area}`);
  if (!box) return;
  box.innerHTML = "";
  if (!fields.length) {
    const empty = document.createElement("p");
    empty.className = "muted sm config-field-empty";
    empty.textContent = "暂无字段，上传模板或手动添加";
    box.appendChild(empty);
    return;
  }
  fields.forEach((name) => {
    const chip = document.createElement("span");
    chip.className = "config-field-chip";
    chip.innerHTML = `<span class="config-field-chip-text" title="${escapeHtml(name)}">${escapeHtml(truncateDisplayName(name, CONFIG_FIELD_NAME_MAX))}</span><button type="button" class="config-field-chip-remove" data-area="${escapeHtml(area)}" data-field="${escapeHtml(name)}" aria-label="移除">×</button>`;
    box.appendChild(chip);
  });
}

function renderConfigProgress(job) {
  const wrap = $("config-progress");
  if (!wrap) return;
  if (!job || job.status === "idle") {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");
  const done = job.progress?.done || 0;
  const total = job.progress?.total || 0;
  const pct = total ? Math.round((done / total) * 100) : 0;
  $("config-progress-count").textContent = `${done}/${total}`;
  $("config-progress-fill").style.width = `${pct}%`;
  const cur = job.current;
  const label = $("config-progress-label");
  if (job.status === "running" && cur) {
    label.textContent = `正在解析：${cur.filename} · ${cur.module_label || cur.module}`;
  } else if (job.status === "done") {
    label.textContent = "解析完成";
  } else if (job.status === "failed") {
    label.textContent = job.error_message || "解析失败";
  } else {
    label.textContent = "准备解析…";
  }
  const stepsEl = $("config-progress-steps");
  if (!stepsEl) return;
  stepsEl.innerHTML = "";
  (job.steps || []).forEach((step) => {
    const li = document.createElement("li");
    li.className = `config-progress-step step-${step.status}`;
    let icon = "○";
    if (step.status === "done") icon = "✓";
    else if (step.status === "running") icon = "●";
    else if (step.status === "failed") icon = "✗";
    const detail =
      step.status === "done"
        ? `（${step.fields_found} 个字段）`
        : step.status === "failed"
          ? ` — ${escapeHtml(step.error || "失败")}`
          : "";
    li.innerHTML = `<span class="step-icon">${icon}</span><span class="step-text">${escapeHtml(step.filename)} · ${escapeHtml(step.module_label || step.module)}${detail}</span>`;
    stepsEl.appendChild(li);
  });
}

function renderConfigTemplates(templates) {
  const wrap = $("config-template-list-wrap");
  const list = $("config-template-list");
  if (!wrap || !list) return;
  if (!templates.length) {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");
  list.innerHTML = "";
  templates.forEach((t) => {
    const li = document.createElement("li");
    li.className = "config-template-item";
    const statusClass = t.status === "done" ? "ok" : t.status === "failed" ? "fail" : "pending";
    li.innerHTML = `
      <span class="config-template-name">${escapeHtml(t.filename)}</span>
      <span class="config-template-status ${statusClass}">${escapeHtml(templateStatusLabel(t.status))}</span>
      <button type="button" class="btn ghost sm config-template-delete" data-template-id="${escapeHtml(t.template_id)}">删除记录</button>`;
    list.appendChild(li);
  });
}

function templateStatusLabel(status) {
  const map = { pending: "等待", processing: "解析中", done: "完成", failed: "失败" };
  return map[status] || status || "—";
}

async function uploadConfigTemplates(fileList) {
  const files = Array.from(fileList || []).filter((f) => f && f.size > 0);
  if (!files.length) return;
  const okExt = /\.(pdf|png|jpe?g)$/i;
  const bad = files.filter((f) => !okExt.test(f.name));
  if (bad.length) {
    alert("配置管理仅支持 PDF、PNG、JPG、JPEG");
    return;
  }
  const statusEl = $("config-upload-status");
  statusEl?.classList.remove("hidden", "fail-text");
  if (statusEl) statusEl.textContent = "上传中…";
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f, f.name));
  const res = await fetch("/api/template-config/upload", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "上传失败");
  state.templateConfig = data;
  renderTemplateConfig(data);
  if (statusEl) statusEl.textContent = `已提交 ${files.length} 个模板，正在抽取字段…`;
  startConfigPoll();
}

async function patchConfigFields(area, body) {
  const data = await api("/api/template-config/fields", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ area, ...body }),
  });
  state.templateConfig = data;
  renderTemplateConfig(data);
}

async function removeConfigField(area, fieldName) {
  const areaLabel = CONFIG_AREAS.find((a) => a.id === area)?.label || area;
  const name = String(fieldName ?? "");
  if (
    !(await showConfirm(`确定删除${areaLabel}字段「${truncateDisplayName(name)}」？`, {
      title: "删除字段",
      danger: true,
      hint: name,
    }))
  ) {
    return;
  }
  const fields = ((state.templateConfig?.fields || {})[area] || []).filter((f) => f !== fieldName);
  await patchConfigFields(area, { fields });
}

function findExistingConfigField(area, name) {
  const needle = String(name ?? "");
  if (!needle) return "";
  return ((state.templateConfig?.fields || {})[area] || []).find(
    (f) => String(f) === needle,
  ) || "";
}

async function addConfigFieldPrompt(area) {
  const label = CONFIG_AREAS.find((a) => a.id === area)?.label || area;
  const name = await showPrompt(`添加${label}字段名：`, { title: "添加字段", trim: false });
  if (!name) return;
  const hit = findExistingConfigField(area, name);
  if (hit) {
    await showDuplicateNameNotice("字段", hit, "添加字段");
    return;
  }
  await patchConfigFields(area, { add_field: name });
}

async function clearConfigFields(area) {
  const label = CONFIG_AREAS.find((a) => a.id === area)?.label || area;
  if (!(await showConfirm(`确定清空${label}的全部字段？`, { title: "清空字段", danger: true }))) return;
  await patchConfigFields(area, { clear: true });
}

async function deleteConfigTemplate(templateId) {
  if (!(await showConfirm("确定删除该模板记录？（已合并的字段不会移除）", { title: "删除模板", danger: true }))) return;
  const data = await api(`/api/template-config/templates/${encodeURIComponent(templateId)}`, {
    method: "DELETE",
  });
  state.templateConfig = data;
  renderTemplateConfig(data);
}

function setupConfigUpload() {
  const dropzone = $("config-dropzone");
  const input = $("config-upload-input");
  if (!dropzone || !input) return;

  $("btn-config-pick-files")?.addEventListener("click", (e) => {
    e.stopPropagation();
    input.click();
  });
  dropzone.addEventListener("click", () => input.click());
  input.addEventListener("click", (e) => e.stopPropagation());
  input.addEventListener("change", (e) => {
    uploadConfigTemplates(e.target.files).catch((err) => {
      const statusEl = $("config-upload-status");
      if (statusEl) {
        statusEl.textContent = err.message || "上传失败";
        statusEl.classList.remove("hidden");
        statusEl.classList.add("fail-text");
      }
    });
    input.value = "";
  });

  ["dragenter", "dragover"].forEach((ev) => {
    dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.add("drag-over");
    });
  });
  ["dragleave", "drop"].forEach((ev) => {
    dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.remove("drag-over");
    });
  });
  dropzone.addEventListener("drop", (e) => {
    const files = e.dataTransfer?.files;
    if (files?.length) {
      uploadConfigTemplates(files).catch((err) => alert(err.message || "上传失败"));
    }
  });

  document.querySelectorAll("[data-config-add]").forEach((btn) => {
    btn.addEventListener("click", () => addConfigFieldPrompt(btn.dataset.configAdd).catch((e) => alert(e.message)));
  });
  document.querySelectorAll("[data-config-clear]").forEach((btn) => {
    btn.addEventListener("click", () => clearConfigFields(btn.dataset.configClear).catch((e) => alert(e.message)));
  });

  $("btn-config-add-font")?.addEventListener("click", () => addStyleFontPrompt().catch((e) => alert(e.message)));
  $("btn-config-add-color")?.addEventListener("click", () => addStyleColorPrompt().catch((e) => alert(e.message)));

  document.getElementById("panel-config")?.addEventListener("click", (e) => {
    const editFont = e.target.closest(".config-style-edit-font");
    if (editFont?.dataset.fontId) {
      editStyleFont(editFont.dataset.fontId).catch((err) => alert(err.message));
      return;
    }
    const delFont = e.target.closest(".config-style-delete-font");
    if (delFont?.dataset.fontId) {
      deleteStyleFont(delFont.dataset.fontId).catch((err) => alert(err.message));
      return;
    }
    const editColor = e.target.closest(".config-style-edit-color");
    if (editColor?.dataset.colorId) {
      editStyleColor(editColor.dataset.colorId).catch((err) => alert(err.message));
      return;
    }
    const delColor = e.target.closest(".config-style-delete-color");
    if (delColor?.dataset.colorId) {
      deleteStyleColor(delColor.dataset.colorId).catch((err) => alert(err.message));
      return;
    }
    const rm = e.target.closest(".config-field-chip-remove");
    if (rm?.dataset.area && rm.dataset.field) {
      removeConfigField(rm.dataset.area, rm.dataset.field).catch((err) => alert(err.message));
      return;
    }
    const delBtn = e.target.closest(".config-template-delete");
    if (delBtn?.dataset.templateId) {
      deleteConfigTemplate(delBtn.dataset.templateId).catch((err) => alert(err.message));
    }
  });
}

function fileServeUrl(path) {
  if (!path) return "";
  return `/api/files?path=${encodeURIComponent(path)}`;
}

function filenameStem(name) {
  if (!name) return "";
  return name.replace(/\.pdf$/i, "").replace(/\.[^/.]+$/, "");
}

/** 标准上传：默认显示名 = 完整主文件名（仅去掉末尾 .pdf，保留名称中的 "."） */
function standardUploadDefaultName(fileName) {
  const n = String(fileName ?? "").trim();
  return n.replace(/\.pdf$/i, "");
}

function getStdSliceCollapsedSet(standardId) {
  if (!state.stdSliceCollapsed[standardId]) {
    state.stdSliceCollapsed[standardId] = new Set();
  }
  return state.stdSliceCollapsed[standardId];
}

function bindStdThumbLightboxes(root) {
  root?.querySelectorAll(".std-ref-thumb, .std-slice-thumb").forEach((img) => {
    bindThumbLightbox(img, img.title || img.alt || "");
  });
}

function stdStatusLabel(status) {
  const map = {
    UPLOADED: "已上传",
    SLICING: "切片中",
    SLICED: "切片完成",
    EXTRACTING: "条文抽取中",
    MAPPING: "草稿生成中",
    READY: "待确认",
    FAILED: "失败",
  };
  return map[status] || status;
}

function stdProgressHint(job) {
  const sum = job?.summary || job || {};
  const msg = String(sum.progress_message || job?.progress_message || "").trim();
  if (msg) return msg;
  const st = job?.status || sum.status;
  const slices = sum.slice_count || job?.slice_count || 0;
  const cands = sum.candidate_count ?? (job?.candidates || []).length;
  const drafts = sum.draft_count ?? (job?.draft_rules || []).length;
  switch (st) {
    case "UPLOADED":
      return "已上传，准备开始处理…";
    case "SLICING":
      return "正在按章节切分标准 PDF…";
    case "SLICED":
      return slices ? `切片完成（${slices} 个），即将抽取条文…` : "切片完成，即将抽取条文…";
    case "EXTRACTING":
      return slices ? `条文抽取中（基于 ${slices} 个切片）…` : "条文抽取中…";
    case "MAPPING":
      return cands ? `草稿规则生成中（候选 ${cands}）…` : "草稿规则生成中…";
    case "READY":
      return drafts ? `处理完成，共 ${drafts} 条草稿待确认` : "处理完成，请确认草稿";
    case "FAILED":
      return job?.error_message || sum.error_message || "处理失败";
    default:
      return "";
  }
}

function updateStdProgressUI(job) {
  const root = $("std-progress");
  if (!root || !job) return;
  const st = job.status;
  const running = ["UPLOADED", "SLICING", "SLICED", "EXTRACTING", "MAPPING"].includes(st);
  const show = running || st === "READY" || st === "FAILED";
  root.classList.toggle("hidden", !show);
  if (!show) return;

  const order = ["slice", "extract", "map", "ready"];
  let activeIdx = 0;
  if (st === "UPLOADED" || st === "SLICING") activeIdx = 0;
  else if (st === "SLICED" || st === "EXTRACTING") activeIdx = 1;
  else if (st === "MAPPING") activeIdx = 2;
  else if (st === "READY") activeIdx = 3;
  else if (st === "FAILED") {
    if (!job.slice_count && !(job.summary?.slice_count)) activeIdx = 0;
    else if (!(job.summary?.candidate_count || (job.candidates || []).length)) activeIdx = 1;
    else if (!(job.summary?.draft_count || (job.draft_rules || []).length)) activeIdx = 2;
    else activeIdx = 2;
  }

  order.forEach((key, i) => {
    const el = root.querySelector(`[data-std-step="${key}"]`);
    if (!el) return;
    el.classList.remove("is-done", "is-active", "is-error", "is-pending");
    if (st === "FAILED" && i === activeIdx) el.classList.add("is-error");
    else if (st === "READY" || i < activeIdx) el.classList.add("is-done");
    else if (i === activeIdx) el.classList.add("is-active");
    else el.classList.add("is-pending");
  });

  const msgEl = $("std-progress-msg");
  if (msgEl) msgEl.textContent = stdProgressHint(job);

  const sum = job.summary || {};
  const cur = Number(sum.progress_current || job.progress_current || 0);
  const total = Number(sum.progress_total || job.progress_total || 0);
  const barWrap = $("std-progress-bar-wrap");
  const bar = $("std-progress-bar");
  if (barWrap && bar) {
    const showBar = running && total > 0;
    barWrap.classList.toggle("hidden", !showBar);
    if (showBar) {
      const pct = Math.max(0, Math.min(100, Math.round((cur / total) * 100)));
      bar.style.width = `${pct}%`;
      barWrap.title = `${cur}/${total}`;
    }
  }

  const uploadStatus = $("std-upload-status");
  if (uploadStatus && state.currentStandardId === job.standard_id && running) {
    uploadStatus.textContent = stdProgressHint(job);
  }
  if (uploadStatus && state.currentStandardId === job.standard_id && st === "READY") {
    uploadStatus.textContent = "处理完成，请在右侧确认草稿";
  }
  if (uploadStatus && state.currentStandardId === job.standard_id && st === "FAILED") {
    uploadStatus.textContent = "处理失败，可使用断点续跑";
  }
}

async function loadStandards() {
  state.standards = await api("/api/standards");
  renderStdList();
  if (state.currentStandardId) {
    await loadStandardDetail(state.currentStandardId, { silent: true });
  }
}

function renderStdList() {
  const box = $("std-list");
  if (!box) return;
  if (!state.standards.length) {
    box.innerHTML = "<p>暂无标准文档</p>";
    return;
  }
  box.innerHTML = "";
  state.standards.forEach((s) => {
    const row = document.createElement("div");
    row.className = `std-list-row${s.standard_id === state.currentStandardId ? " active" : ""}`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "std-list-item";
    const uploadedAt = formatJobDateTime(s.created_at || s.uploaded_at || "");
    btn.innerHTML = `
      <span class="std-list-name" title="${escapeHtml(s.name || "")}">${escapeHtml(truncateDisplayName(s.name))}</span>
      <span class="muted sm">${stdStatusLabel(s.status)}${
        s.progress_message && ["SLICING", "EXTRACTING", "MAPPING", "SLICED", "UPLOADED"].includes(s.status)
          ? ` · ${escapeHtml(String(s.progress_message).slice(0, 36))}`
          : ` · 草稿 ${s.draft_count || 0}`
      }</span>
      ${uploadedAt ? `<span class="muted sm std-list-uploaded" title="上传时间">${escapeHtml(uploadedAt)}</span>` : ""}`;
    btn.addEventListener("click", () => loadStandardDetail(s.standard_id).catch((e) => alert(e.message)));
    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn ghost danger sm std-list-delete";
    del.textContent = "删除";
    del.title = "删除该标准文档及全部解析结果";
    del.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteStandard(s.standard_id, s.name).catch((err) => alert(err.message));
    });
    row.appendChild(btn);
    row.appendChild(del);
    box.appendChild(row);
  });
}

async function deleteStandard(standardId, name) {
  const label = name || "该标准";
  if (!(await showConfirm(`确认删除「${truncateDisplayName(label)}」？\n将同时删除切片、草稿与存档数据，不可恢复。`, { title: "删除标准", danger: true, hint: label }))) return;
  await api(`/api/standards/${standardId}`, { method: "DELETE" });
  state.selectedDraftIds.clear();
  if (state.currentStandardId === standardId) {
    stopStdPoll();
    state.currentStandardId = null;
    state.currentStandard = null;
    state.stdSelectedSliceId = null;
    state.stdSliceManifest = null;
    $("std-detail")?.classList.add("hidden");
    $("std-detail-empty")?.classList.remove("hidden");
  }
  await loadStandards();
}

function stopStdPoll() {
  if (state.stdPollTimer) {
    clearInterval(state.stdPollTimer);
    state.stdPollTimer = null;
  }
}

function startStdPoll(standardId) {
  stopStdPoll();
  state.stdPollTimer = setInterval(() => {
    loadStandardDetail(standardId, { silent: true }).catch(console.error);
  }, 2000);
}

function onStdUploadFileChange() {
  const input = $("std-upload-file");
  const nameInput = $("std-upload-name");
  const file = input?.files?.[0];
  if (!file || !nameInput) return;
  nameInput.value = standardUploadDefaultName(file.name);
}

async function uploadStandard() {
  const input = $("std-upload-file");
  const file = input?.files?.[0];
  const name = (($("std-upload-name")?.value || "").trim() || standardUploadDefaultName(file?.name || ""));
  const status = $("std-upload-status");
  if (!file) {
    alert("请选择 PDF 文件");
    return;
  }
  const lower = (file.name || "").toLowerCase();
  if (!lower.endsWith(".pdf") && file.type !== "application/pdf") {
    alert("当前仅支持 PDF 文件。请将 Word/图片转换为 PDF 后再上传。");
    return;
  }
  status.textContent = "上传中…";
  const fd = new FormData();
  fd.append("file", file);
  fd.append("name", name);
  const res = await fetch("/api/standards/upload", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "上传失败");
  status.textContent = "已提交，正在切片…";
  input.value = "";
  if ($("std-upload-name")) $("std-upload-name").value = "";
  await loadStandards();
  await loadStandardDetail(data.standard_id);
}

async function loadStandardDetail(standardId, { silent = false } = {}) {
  const job = await api(`/api/standards/${standardId}`);
  if (state.currentStandardId !== standardId) {
    state.stdSelectedSliceId = null;
    state.stdSourcePageIdx = 0;
  }
  state.currentStandardId = standardId;
  state.currentStandard = job;
  renderStdList();
  $("std-detail-empty")?.classList.add("hidden");
  $("std-detail")?.classList.remove("hidden");
  $("std-detail-title").textContent = job.name || job.source_filename;
  $("std-detail-status").textContent = stdStatusLabel(job.status);
  $("std-detail-status").className = `badge ${job.status === "READY" ? "pass" : job.status === "FAILED" ? "fail" : ""}`;
  const sum = job.summary || {};
  $("std-detail-meta").textContent =
    `切片 ${sum.slice_count || 0} · 候选 ${sum.candidate_count || 0} · 草稿 ${sum.draft_count || 0} · 存档 ${sum.archived_count || 0}`;
  updateStdProgressUI(job);
  const errBox = $("std-detail-error");
  if (job.error_message) {
    errBox.textContent = job.error_message;
    errBox.classList.remove("hidden");
  } else {
    errBox.classList.add("hidden");
  }
  updateStdResumeBar(job);
  await loadTemplateConfig({ silent: true }).catch(console.error);
  renderStdDrafts(job);
  renderStdArchivedPanels(job);
  updateStdArchivedTabCounts(job);
  await renderStdSliceTree(standardId);
  if (["SLICING", "EXTRACTING", "MAPPING", "SLICED", "UPLOADED"].includes(job.status)) {
    startStdPoll(standardId);
  } else {
    stopStdPoll();
  }
  if (!silent && job.status === "READY") {
    $("std-upload-status").textContent = "";
  }
}

function updateStdResumeBar(job) {
  const bar = $("std-resume-bar");
  if (!bar) return;
  const resume = job?.summary?.resume || {};
  const show = !!resume.can_resume;
  bar.classList.toggle("hidden", !show);
  const btnExt = $("btn-std-resume-extract");
  const btnSlice = $("btn-std-resume-slice");
  if (btnExt) {
    btnExt.hidden = !resume.can_resume_extract;
    btnExt.classList.toggle("primary", resume.recommended === "extract");
  }
  if (btnSlice) {
    btnSlice.hidden = !resume.can_resume_slice;
    btnSlice.classList.toggle("primary", resume.recommended === "slice");
  }
}

async function resumeStandard(fromStage) {
  if (!state.currentStandardId) return;
  const labels = {
    extract: "从抽取重试（复用切片，重新抽候选并映射草稿）",
    slice: "从切片重试（重新切片→抽取→映射，仍用已上传 PDF）",
  };
  const tip = labels[fromStage] || fromStage;
  if (!(await showConfirm(`确认${tip}？`, { title: "断点续跑" }))) return;
  await api(`/api/standards/${state.currentStandardId}/resume`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ from_stage: fromStage }),
  });
  await loadStandardDetail(state.currentStandardId);
  startStdPoll(state.currentStandardId);
}

function formatStdDraftProvenance(draft) {
  const p = draft?.provenance || {};
  const chapter = (p.title_path || []).join(" / ") || p.section_key || "";
  const clause = p.clause_ref || "";
  if (chapter && clause && chapter !== clause) return `${chapter} / ${clause}`;
  return clause || chapter || "";
}

/** 规则中心：标准管理来源的章节文案（与草稿条款来源一致） */
function formatRuleStdChapter(prov) {
  const p = prov || {};
  const chapter = (p.title_path || []).join(" / ") || p.section_key || "";
  const clause = p.clause_ref || "";
  if (chapter && clause && String(chapter) !== String(clause)) return `${chapter} / ${clause}`;
  return clause || chapter || "";
}

function formatRuleStdDocLine(prov) {
  const p = prov || {};
  const name = String(p.standard_name || "").trim();
  const file = String(p.source_filename || "").trim();
  if (name && file && name !== file.replace(/\.[^.]+$/, "")) return `${name} · ${file}`;
  return name || file || "";
}

function ruleStdSourceCellHtml(r) {
  const prov = r.provenance || {};
  const docLine = formatRuleStdDocLine(prov);
  const chapter = formatRuleStdChapter(prov);
  const refs = (r.few_shot_examples?.reference || []).filter((x) => x && x.img_path);
  const thumb = refs[0];
  const tipParts = ["标准管理", docLine, chapter].filter(Boolean);
  const tip = tipParts.join(" · ");
  const thumbHtml = thumb
    ? `<img class="rule-list-ex-thumb rule-std-source-thumb" src="${fileServeUrl(thumb.img_path)}" alt="切片" title="${escapeHtml(thumb.description || chapter || "切片")}" loading="lazy" />`
    : "";
  const missing = !docLine && !chapter && !thumb;
  return `<td class="col-source col-source-std" title="${escapeHtml(tip)}">
    <div class="rule-std-source">
      <span class="badge sm rule-std-source-badge">标准管理</span>
      ${docLine ? `<div class="rule-std-source-doc">${escapeHtml(docLine)}</div>` : ""}
      ${chapter ? `<div class="rule-std-source-chapter muted sm">${escapeHtml(chapter)}</div>` : ""}
      ${thumbHtml ? `<div class="rule-std-source-thumbs">${thumbHtml}</div>` : ""}
      ${missing ? `<div class="muted sm">来源信息缺失</div>` : ""}
    </div>
  </td>`;
}

function stdReviewAreaOfDraft(d) {
  if ((d.rule_type || "") === "KNOWN_ANNOTATION") return "drawing_area";
  return d.target_area_or_class || "title_block";
}

function stdReviewAreaOptionsHtml(selected) {
  const areas = [
    { id: "title_block", label: "标题栏" },
    { id: "bom", label: "明细栏" },
    { id: "revisions", label: "变更栏" },
    { id: "additional_block", label: "附加栏" },
    { id: "technical_requirements", label: "技术要求" },
    { id: "drawing_area", label: "绘图区" },
  ];
  return areas
    .map(
      (a) =>
        `<option value="${escapeHtml(a.id)}" ${a.id === selected ? "selected" : ""}>${escapeHtml(a.label)}</option>`,
    )
    .join("");
}

function stdAnnotationOptionsHtml(selected) {
  const attrs = annotationAttributeOptions();
  const opts = ['<option value="">请选择目标类型</option>'];
  attrs.forEach((a) => {
    const id = a.id || a.value;
    const label = a.label || a.label_zh || id;
    opts.push(
      `<option value="${escapeHtml(id)}" ${id === selected ? "selected" : ""}>${escapeHtml(label)}</option>`,
    );
  });
  return opts.join("");
}

function normalizeStdProperty(selected, areaId = "title_block") {
  const fields = templateFieldsForArea(areaId || "title_block");
  const val = String(selected || "").trim();
  if (!val || val === "__all__") return "__all__";
  return fields.includes(val) ? val : "__all__";
}

function stdPropertyOptionsHtml(selected, areaId = "title_block") {
  const area = areaId || "title_block";
  const fields = templateFieldsForArea(area);
  const val = normalizeStdProperty(selected, area);
  const opts = [`<option value="__all__" ${val === "__all__" ? "selected" : ""}>全部属性</option>`];
  fields.forEach((name) => {
    opts.push(
      `<option value="${escapeHtml(name)}" ${name === val ? "selected" : ""}>${escapeHtml(name)}</option>`,
    );
  });
  return opts.join("");
}

/** 自然语言规则：标题栏 / 附加栏 + item 时可指定审核字段 */
function isPropertySelectableArea(areaId) {
  return areaId === "title_block" || areaId === "additional_block";
}

function initStdFormatTagSelect(root, initialFormats) {
  if (!root || root._stdFormatReady) {
    root?._setFormats?.(initialFormats);
    return;
  }
  const box = root.querySelector(".tag-select-box");
  const tagsEl = root.querySelector(".tag-select-tags");
  const menu = root.querySelector(".tag-select-menu");
  const placeholder = root.querySelector(".tag-select-placeholder");
  if (!box || !tagsEl || !menu) return;

  let selected = new Set();

  function renderTags() {
    tagsEl.innerHTML = "";
    const has = selected.size > 0;
    placeholder?.classList.toggle("hidden", has);
    Array.from(selected).forEach((val) => {
      const chip = document.createElement("span");
      chip.className = "tag-select-chip";
      chip.innerHTML = `${escapeHtml(val)}<button type="button" class="tag-select-chip-remove" data-value="${escapeHtml(val)}" aria-label="移除">×</button>`;
      tagsEl.appendChild(chip);
    });
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.classList.toggle("selected", selected.has(opt.dataset.value));
    });
  }

  function toggleMenu(open) {
    const show = open === undefined ? menu.classList.contains("hidden") : open;
    menu.classList.toggle("hidden", !show);
    box.classList.toggle("open", show);
  }

  box.addEventListener("click", (e) => {
    if (e.target.closest(".tag-select-chip-remove")) return;
    e.stopPropagation();
    toggleMenu();
  });
  menu.querySelectorAll(".tag-select-option").forEach((opt) => {
    opt.addEventListener("click", (e) => {
      e.stopPropagation();
      const v = opt.dataset.value;
      if (selected.has(v)) selected.delete(v);
      else selected.add(v);
      renderTags();
    });
  });
  tagsEl.addEventListener("click", (e) => {
    const btn = e.target.closest(".tag-select-chip-remove");
    if (!btn) return;
    e.stopPropagation();
    selected.delete(btn.dataset.value);
    renderTags();
  });
  document.addEventListener("click", (e) => {
    if (!root.contains(e.target)) toggleMenu(false);
  });

  root._getFormats = () => Array.from(selected);
  root._setFormats = (formats) => {
    selected = new Set(Array.isArray(formats) ? formats.filter(Boolean) : []);
    if (!selected.size) selected.add("PDF");
    renderTags();
  };
  root._stdFormatReady = true;
  root._setFormats(initialFormats || ["PDF"]);
}

function fillStdPublishPackageSelect() {
  const sel = $("std-publish-package");
  if (!sel) return;
  const prev = sel.value || state.selectedPackageId || "all_rules";
  const pkgs = state.rulePackages?.length
    ? state.rulePackages
    : [{ package_id: "all_rules", name: "全部规则" }];
  sel.innerHTML = pkgs
    .map(
      (p) =>
        `<option value="${escapeHtml(p.package_id)}" ${p.package_id === prev ? "selected" : ""}>${escapeHtml(p.name || p.package_id)}</option>`,
    )
    .join("");
  if (![...sel.options].some((o) => o.value === prev) && sel.options.length) {
    sel.value = sel.options[0].value;
  }
}

function showStdPublishDialog(count) {
  return new Promise((resolve) => {
    const modal = $("std-publish-modal");
    if (!modal) {
      resolve(null);
      return;
    }
    fillStdPublishPackageSelect();
    const hint = $("std-publish-hint");
    if (hint) hint.textContent = `将发布选中的 ${count} 条草稿规则。`;
    const finish = (pkgId) => {
      modal.classList.add("hidden");
      modal._resolve = null;
      resolve(pkgId);
    };
    modal._resolve = finish;
    modal.classList.remove("hidden");
    $("std-publish-ok")?.focus();
  });
}

function setupStdPublishModal() {
  const modal = $("std-publish-modal");
  if (!modal || modal._bound) return;
  modal._bound = true;
  $("std-publish-cancel")?.addEventListener("click", () => modal._resolve?.(null));
  $("std-publish-ok")?.addEventListener("click", () => {
    const packageId = $("std-publish-package")?.value || "all_rules";
    modal._resolve?.(packageId);
  });
  modal.addEventListener("click", (e) => {
    if (e.target.id === "std-publish-modal") modal._resolve?.(null);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.classList.contains("hidden")) modal._resolve?.(null);
  });
}

function renderStdDrafts(job) {
  const box = $("std-draft-list");
  if (!box) return;
  const drafts = (job.draft_rules || []).filter((d) => d.mapping_status !== "published");
  if (!drafts.length) {
    box.innerHTML = '<p class="muted">暂无待确认草稿（处理中或无可映射条文）</p>';
    updateStdPublishBtn();
    return;
  }
  box.innerHTML = "";
  drafts.forEach((d) => {
    const div = document.createElement("div");
    div.className = "std-draft-item";
    const checked = state.selectedDraftIds.has(d.draft_id) ? "checked" : "";
    const refs = (d.positive_refs || [])
      .map((r) => `<img class="std-ref-thumb" src="${fileServeUrl(r.path)}" alt="" title="${escapeHtml(r.description || "")}" />`)
      .join("");
    const reviewArea = stdReviewAreaOfDraft(d);
    const isDrawing = reviewArea === "drawing_area";
    const grain = d.text_audit_grain === "item" ? "item" : "area";
    const canItem = ["title_block", "bom", "revisions", "additional_block"].includes(reviewArea);
    const showProperty = isPropertySelectableArea(reviewArea) && grain === "item";
    const formats = d.drawing_formats?.length ? d.drawing_formats : ["PDF"];
    const fmtId = `std-fmt-${d.draft_id}`;
    div.innerHTML = `
      <label class="std-draft-check"><input type="checkbox" data-std-draft="${d.draft_id}" ${checked} /></label>
      <div class="std-draft-main">
        <div class="std-draft-meta rule-meta-grid" data-std-meta="${d.draft_id}">
          <div class="field col-rule-name">
            <span class="field-label">规则名称</span>
            <input type="text" class="control" data-std-draft-name="${d.draft_id}" value="${escapeHtml(d.name)}" placeholder="请输入规则名称" />
          </div>
          <div class="field col-rule-formats">
            <span class="field-label">适用图纸格式</span>
            <div class="tag-select rule-format-select" id="${fmtId}" data-std-draft-formats="${d.draft_id}">
              <div class="tag-select-box" tabindex="0" role="combobox" aria-expanded="false">
                <div class="tag-select-tags"></div>
                <span class="tag-select-placeholder">点击选择格式</span>
                <span class="tag-select-caret" aria-hidden="true">▾</span>
              </div>
              <div class="tag-select-menu hidden" role="listbox">
                <button type="button" class="tag-select-option" data-value="PDF">PDF</button>
                <button type="button" class="tag-select-option" data-value="DWG">DWG</button>
                <button type="button" class="tag-select-option" data-value="Prt">Prt</button>
              </div>
            </div>
          </div>
          <div class="field col-review-area">
            <span class="field-label">审查图纸区域</span>
            <select class="control" data-std-draft-area="${d.draft_id}">${stdReviewAreaOptionsHtml(reviewArea)}</select>
          </div>
          <div class="field col-rule-source">
            <span class="field-label">规则来源</span>
            <select class="control" disabled>
              <option value="standard_management" selected>标准管理</option>
            </select>
          </div>
          <div class="field col-target-type ${isDrawing ? "" : "hidden"}" data-std-target-type-wrap="${d.draft_id}">
            <span class="field-label">目标类型</span>
            <select class="control" data-std-draft-anno="${d.draft_id}">${stdAnnotationOptionsHtml(isDrawing ? d.target_area_or_class : "")}</select>
          </div>
          <div class="field col-rule-severity">
            <span class="field-label">严重度</span>
            <select class="control" data-std-draft-severity="${d.draft_id}">
              <option value="WARNING" ${d.severity !== "ERROR" && d.severity !== "INFO" ? "selected" : ""}>警告</option>
              <option value="ERROR" ${d.severity === "ERROR" ? "selected" : ""}>错误</option>
              <option value="INFO" ${d.severity === "INFO" ? "selected" : ""}>建议</option>
            </select>
          </div>
          <div class="field col-text-grain ${canItem ? "" : "hidden"}" data-std-grain-wrap="${d.draft_id}">
            <span class="field-label">审核层级</span>
            <select class="control" data-std-draft-grain="${d.draft_id}">
              <option value="area" ${grain === "area" ? "selected" : ""}>area（整区一次；块为空仍送审）</option>
              <option value="item" ${grain === "item" ? "selected" : ""}>item（按条目轮询；块为空代码跳过）</option>
            </select>
            <p class="muted sm" style="margin:0.35rem 0 0">标题栏 / 明细栏 / 变更栏 / 附加栏可选。area=缺块也送审；item=缺块直接 SKIP。</p>
          </div>
          <div class="field col-text-property ${showProperty ? "" : "hidden"}" data-std-prop-wrap="${d.draft_id}">
            <span class="field-label">审核字段</span>
            <select class="control" data-std-draft-property="${d.draft_id}">${stdPropertyOptionsHtml(d.property || "__all__", reviewArea)}</select>
            <p class="muted sm" style="margin:0.35rem 0 0">标题栏 / 附加栏 + item 时可选。全部属性=轮询所有键值对。</p>
          </div>
        </div>
        <label class="field std-draft-field">
          <span class="field-label">判定逻辑</span>
          <textarea class="control" rows="3" data-std-draft-prompt="${d.draft_id}" placeholder="请输入规则的详细要求">${escapeHtml(d.audit_prompt)}</textarea>
        </label>
        <label class="field std-draft-field">
          <span class="field-label">修改建议</span>
          <textarea class="control" rows="2" data-std-draft-suggestion="${d.draft_id}" placeholder="审核未通过时在报告中固定显示的修改建议">${escapeHtml(d.modification_suggestion || "")}</textarea>
        </label>
        <p class="muted sm">条款来源：${escapeHtml(formatStdDraftProvenance(d))}</p>
        ${refs ? `<div class="std-ref-thumbs"><span class="muted sm std-ref-label">说明图像</span>${refs}</div>` : ""}
      </div>
      <div class="std-draft-actions">
        <button type="button" class="btn ghost sm" data-std-draft-save="${d.draft_id}">保存</button>
        <button type="button" class="btn primary sm" data-std-draft-ingest="${d.draft_id}" title="单条入库：可预检转结构化或自然语言">入库</button>
        <button type="button" class="btn ghost danger" data-std-draft-delete="${d.draft_id}">删除</button>
      </div>`;
    box.appendChild(div);

    initStdFormatTagSelect(div.querySelector(`#${CSS.escape(fmtId)}`), formats);

    const areaSel = div.querySelector(`[data-std-draft-area="${d.draft_id}"]`);
    const grainSel = div.querySelector(`[data-std-draft-grain="${d.draft_id}"]`);
    const grainWrap = div.querySelector(`[data-std-grain-wrap="${d.draft_id}"]`);
    const propWrap = div.querySelector(`[data-std-prop-wrap="${d.draft_id}"]`);
    const annoWrap = div.querySelector(`[data-std-target-type-wrap="${d.draft_id}"]`);
    const meta = div.querySelector(`[data-std-meta="${d.draft_id}"]`);
    const syncVisibility = () => {
      const area = areaSel?.value || "title_block";
      const drawing = area === "drawing_area";
      const itemOk = ["title_block", "bom", "revisions", "additional_block"].includes(area);
      annoWrap?.classList.toggle("hidden", !drawing);
      grainWrap?.classList.toggle("hidden", !itemOk);
      if (!itemOk && grainSel) grainSel.value = "area";
      const showProp = isPropertySelectableArea(area) && grainSel?.value === "item";
      propWrap?.classList.toggle("hidden", !showProp);
      if (showProp) {
        const propSel = div.querySelector(`[data-std-draft-property="${d.draft_id}"]`);
        const cur = propSel?.value || "__all__";
        if (propSel) propSel.innerHTML = stdPropertyOptionsHtml(cur, area);
        window.TextRuleEditor?.fillNlPropertySelect?.(propSel, area, cur);
      }
      meta?.classList.toggle("has-target-type", drawing);
    };
    areaSel?.addEventListener("change", syncVisibility);
    grainSel?.addEventListener("change", syncVisibility);
    syncVisibility();
  });
  box.querySelectorAll("[data-std-draft]").forEach((cb) => {
    cb.addEventListener("change", () => {
      if (cb.checked) state.selectedDraftIds.add(cb.dataset.stdDraft);
      else state.selectedDraftIds.delete(cb.dataset.stdDraft);
      updateStdPublishBtn();
    });
  });
  bindStdThumbLightboxes(box);
  updateStdPublishBtn();
}

async function saveStdDraft(draftId) {
  if (!state.currentStandardId) return;
  const name = document.querySelector(`[data-std-draft-name="${draftId}"]`)?.value?.trim();
  const auditPrompt = document.querySelector(`[data-std-draft-prompt="${draftId}"]`)?.value?.trim();
  const reviewArea = document.querySelector(`[data-std-draft-area="${draftId}"]`)?.value || "title_block";
  const severity = document.querySelector(`[data-std-draft-severity="${draftId}"]`)?.value || "WARNING";
  const suggestion = document.querySelector(`[data-std-draft-suggestion="${draftId}"]`)?.value?.trim() || "";
  let grain = document.querySelector(`[data-std-draft-grain="${draftId}"]`)?.value || "area";
  let property = document.querySelector(`[data-std-draft-property="${draftId}"]`)?.value?.trim() || "";
  const fmtRoot = document.querySelector(`[data-std-draft-formats="${draftId}"]`);
  const drawingFormats = fmtRoot?._getFormats?.() || ["PDF"];
  if (!name || !auditPrompt) {
    alert("规则名称与判定逻辑不能为空");
    return;
  }
  if (!drawingFormats.length) {
    alert("请至少选择一种适用图纸格式");
    return;
  }
  let ruleType = "TEXT_AREA";
  let target = reviewArea;
  if (reviewArea === "drawing_area") {
    ruleType = "KNOWN_ANNOTATION";
    target = document.querySelector(`[data-std-draft-anno="${draftId}"]`)?.value?.trim() || "";
    if (!target) {
      alert("绘图区请选择目标类型");
      return;
    }
    grain = "area";
    property = "";
  } else if (!["title_block", "bom", "revisions", "additional_block"].includes(reviewArea)) {
    grain = "area";
    property = "";
  }
  if (grain !== "item" || !isPropertySelectableArea(reviewArea)) property = "";
  if (grain === "item" && isPropertySelectableArea(reviewArea)) {
    property = normalizeStdProperty(property, reviewArea);
  }

  await api(`/api/standards/${state.currentStandardId}/drafts/${draftId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name,
      audit_prompt: auditPrompt,
      rule_type: ruleType,
      target_area_or_class: target,
      severity,
      text_audit_grain: grain,
      property,
      drawing_formats: drawingFormats,
      modification_suggestion: suggestion,
    }),
  });
  await loadStandardDetail(state.currentStandardId, { silent: true });
}

async function deleteStdDraft(draftId) {
  if (!state.currentStandardId) return;
  if (!(await showConfirm("确认删除该草稿规则？", { title: "删除草稿", danger: true }))) return;
  await api(`/api/standards/${state.currentStandardId}/drafts/${draftId}`, { method: "DELETE" });
  state.selectedDraftIds.delete(draftId);
  await loadStandardDetail(state.currentStandardId, { silent: true });
}

function getStdArchivedBuckets(job) {
  const items = (job.candidates || []).filter(
    (c) =>
      c.mapping_status === "archived" ||
      c.mapping_status === "deferred" ||
      (!c.executable && c.mapping_status !== "needs_review"),
  );
  return {
    geometry: items.filter((c) => c.applicability === "FEATURE_GEOMETRY"),
    unknown: items.filter((c) => c.applicability === "UNKNOWN_ANNOTATION"),
    other: items.filter((c) => !["FEATURE_GEOMETRY", "UNKNOWN_ANNOTATION"].includes(c.applicability)),
  };
}

function renderStdArchivedList(box, items) {
  if (!box) return;
  if (!items.length) {
    box.innerHTML = '<p class="muted">暂无条目</p>';
    return;
  }
  box.innerHTML = items
    .map(
      (c) => `<div class="std-archived-item">
        <h5>${escapeHtml(c.clause_ref || c.section_key)} <span class="badge sm">${escapeHtml(c.applicability)}</span></h5>
        <p>${escapeHtml(c.requirement_text)}</p>
        <p class="muted sm">${escapeHtml(c.executable_reason || "")}</p>
      </div>`,
    )
    .join("");
}

function renderStdArchivedPanels(job) {
  const buckets = getStdArchivedBuckets(job);
  renderStdArchivedList($("std-archived-geometry-list"), buckets.geometry);
  renderStdArchivedList($("std-archived-unknown-list"), buckets.unknown);
  renderStdArchivedList($("std-archived-other-list"), buckets.other);
}

function updateStdArchivedTabCounts(job) {
  const buckets = getStdArchivedBuckets(job);
  const total = buckets.geometry.length + buckets.unknown.length + buckets.other.length;
  const mainBtn = document.querySelector('#std-sub-tabs [data-std-tab="archived"]');
  if (mainBtn) {
    const base = mainBtn.dataset.stdTabLabel || "暂不可执行";
    mainBtn.dataset.stdTabLabel = base;
    mainBtn.textContent = total ? `${base} (${total})` : base;
  }
  const subTabs = {
    geometry: buckets.geometry.length,
    unknown: buckets.unknown.length,
    other: buckets.other.length,
  };
  document.querySelectorAll("#std-archived-sub-tabs [data-std-archived-tab]").forEach((btn) => {
    const key = btn.dataset.stdArchivedTab;
    const base = btn.dataset.stdTabLabel || btn.textContent.replace(/\s*\(\d+\)\s*$/, "").trim();
    btn.dataset.stdTabLabel = base;
    const n = subTabs[key];
    if (n !== undefined) btn.textContent = n ? `${base} (${n})` : base;
  });
}

function buildStdSliceTree(slices) {
  const root = { title: "", path: [], children: new Map(), slices: [] };
  slices.forEach((slice) => {
    const path = slice.title_path?.length
      ? slice.title_path
      : [slice.raw_title || slice.section_key || slice.slice_id || "未命名"];
    let node = root;
    path.forEach((seg, idx) => {
      const key = path.slice(0, idx + 1).join("\u0001");
      if (!node.children.has(key)) {
        node.children.set(key, { title: seg, path: path.slice(0, idx + 1), children: new Map(), slices: [] });
      }
      node = node.children.get(key);
      if (idx === path.length - 1) node.slices.push(slice);
    });
  });
  return root;
}

function stdSliceImageUrl(slice) {
  if (!state.currentStandard?.slice_output_dir || !slice?.image) return "";
  return fileServeUrl(`${state.currentStandard.slice_output_dir}/${slice.image}`);
}

function findStdSliceById(sliceId) {
  return (state.stdSliceManifest?.slices || []).find((s) => s.slice_id === sliceId) || null;
}

function stdRenderPageUrl(pageIndex) {
  const dir = state.currentStandard?.slice_output_dir;
  if (dir == null || pageIndex == null) return "";
  const idx = String(pageIndex).padStart(4, "0");
  return fileServeUrl(`${dir}/_work/render/page_${idx}.jpg`);
}

function stdPdfPageUrl(pageIndex) {
  const pdf = state.currentStandard?.source_pdf_path;
  if (!pdf || pageIndex == null) return "";
  return `${fileServeUrl(pdf)}#page=${pageIndex + 1}`;
}

function getStdSlicePageRange(slice) {
  const bands = Array.isArray(slice?.page_bands) ? slice.page_bands : [];
  if (bands.length) {
    const pages = [];
    for (const b of bands) {
      const p = Number(b?.page_index);
      if (Number.isFinite(p) && !pages.includes(p)) pages.push(p);
    }
    if (pages.length) return pages;
  }
  const range = slice?.page_range || [];
  if (!range.length) return [];
  const lo = range[0];
  const hi = range.length > 1 ? range[1] : lo;
  const pages = [];
  for (let p = lo; p <= hi; p += 1) pages.push(p);
  return pages;
}

function getStdSliceBandForPage(slice, pageIndex) {
  const bands = Array.isArray(slice?.page_bands) ? slice.page_bands : [];
  const hit = bands.find((b) => Number(b?.page_index) === Number(pageIndex));
  return hit || null;
}

function normalizeStdBandBox(band) {
  if (!band) return null;
  if (Array.isArray(band.box) && band.box.length >= 4) {
    return band.box.map(Number);
  }
  const x = Number(band.x);
  const y = Number(band.y);
  const w = Number(band.width);
  const h = Number(band.height);
  if (![x, y, w, h].every(Number.isFinite)) return null;
  return [x, y, x + w, y + h];
}

function placeStdSourceHighlightOn(pageImg, overlay, box) {
  if (!overlay || !pageImg || !box || box.length < 4) {
    overlay?.classList.add("hidden");
    return;
  }
  const nw = pageImg.naturalWidth;
  const nh = pageImg.naturalHeight;
  const cw = pageImg.clientWidth;
  const ch = pageImg.clientHeight;
  if (!nw || !nh || !cw || !ch) {
    overlay.classList.add("hidden");
    return;
  }
  const scale = Math.min(cw / nw, ch / nh);
  const dispW = nw * scale;
  const dispH = nh * scale;
  const offsetX = (cw - dispW) / 2;
  const offsetY = (ch - dispH) / 2;
  const [x1, y1, x2, y2] = box;
  overlay.style.left = `${offsetX + x1 * scale}px`;
  overlay.style.top = `${offsetY + y1 * scale}px`;
  overlay.style.width = `${Math.max(0, (x2 - x1) * scale)}px`;
  overlay.style.height = `${Math.max(0, (y2 - y1) * scale)}px`;
  overlay.classList.remove("hidden");
}

function refreshAllStdSourceHighlights() {
  const slice = findStdSliceById(state.stdSelectedSliceId);
  if (!slice) return;
  document.querySelectorAll(".std-source-page-wrap[data-page-index]").forEach((wrap) => {
    const pageIndex = Number(wrap.dataset.pageIndex);
    const pageImg = wrap.querySelector("img.std-source-img");
    const overlay = wrap.querySelector(".std-source-highlight");
    const box = normalizeStdBandBox(getStdSliceBandForPage(slice, pageIndex));
    placeStdSourceHighlightOn(pageImg, overlay, box);
  });
}

function selectStdSlice(sliceId) {
  state.stdSelectedSliceId = sliceId;
  state.stdSourcePageIdx = 0;
  document.querySelectorAll(".std-slice-leaf").forEach((el) => {
    el.classList.toggle("selected", el.dataset.sliceId === sliceId);
  });
  renderStdSliceSourcePanel(findStdSliceById(sliceId));
}

function renderStdSliceSourcePanel(slice) {
  const empty = $("std-source-empty");
  const detail = $("std-source-detail");
  if (!slice) {
    empty?.classList.remove("hidden");
    detail?.classList.add("hidden");
    const pagesEl = $("std-source-pages");
    if (pagesEl) pagesEl.innerHTML = "";
    return;
  }
  empty?.classList.add("hidden");
  detail?.classList.remove("hidden");
  const title = (slice.title_path || []).join(" / ") || slice.raw_title || slice.slice_id;
  $("std-source-title").textContent = title;
  const pages = getStdSlicePageRange(slice);
  const pageLabel = pages.length ? pages.join("–") : "—";
  const bandHint = Array.isArray(slice.page_bands) && slice.page_bands.length
    ? (pages.length > 1 ? ` · 跨 ${pages.length} 页高亮` : " · 已定位高亮")
    : "";
  $("std-source-meta").textContent =
    `${slice.section_key || ""} · 原文页 ${pageLabel}${bandHint} · 点击原文图可放大`;
  renderStdSourcePageView(slice, pages);
}

function renderStdSourcePageView(slice, pages) {
  const pagesList = pages?.length ? pages : getStdSlicePageRange(slice);
  const pagesEl = $("std-source-pages");
  const pdfFrame = $("std-source-pdf-frame");
  const pdfLink = $("std-source-pdf-link");
  const firstPage = pagesList[0];
  const pdfUrl = firstPage != null ? stdPdfPageUrl(firstPage) : "";
  if (pdfLink) {
    pdfLink.href = pdfUrl || fileServeUrl(state.currentStandard?.source_pdf_path || "");
  }
  if (!pagesEl) return;
  if (!pagesList.length) {
    $("std-source-page-label").textContent = "";
    pagesEl.innerHTML = "";
    return;
  }
  const total = pagesList.length;
  $("std-source-page-label").textContent =
    total > 1 ? `（共 ${total} 页：${pagesList.join("、")}）` : `（页码 ${pagesList[0]}）`;

  // 跨页：一次叠放各页，每页各自高亮对应 band
  pagesEl.innerHTML = pagesList.map((pageIndex, i) => {
    const url = stdRenderPageUrl(pageIndex);
    return `<div class="std-source-page-card" data-page-index="${pageIndex}">
      <span class="std-source-page-card-label">第 ${i + 1}/${total} 段 · 页码 ${pageIndex}</span>
      <div class="std-source-page-wrap" data-page-index="${pageIndex}">
        <img class="std-source-img" alt="原文第 ${pageIndex} 页" data-src="${escapeHtml(url || "")}" />
        <div class="std-source-highlight hidden" aria-hidden="true"></div>
      </div>
    </div>`;
  }).join("");
  pdfFrame?.classList.add("hidden");

  let loadedOk = 0;
  pagesEl.querySelectorAll(".std-source-page-wrap").forEach((wrap) => {
    const pageIndex = Number(wrap.dataset.pageIndex);
    const pageImg = wrap.querySelector("img.std-source-img");
    const overlay = wrap.querySelector(".std-source-highlight");
    const url = pageImg?.dataset?.src || "";
    if (!pageImg || !url) return;
    const paint = () => {
      const box = normalizeStdBandBox(getStdSliceBandForPage(slice, pageIndex));
      placeStdSourceHighlightOn(pageImg, overlay, box);
    };
    pageImg.onload = () => {
      loadedOk += 1;
      paint();
    };
    pageImg.onerror = () => {
      wrap.classList.add("hidden");
      // 全部渲染失败时回退 PDF iframe（仅首页）
      if (loadedOk === 0 && pdfFrame && pdfUrl && pagesList.indexOf(pageIndex) === 0) {
        pagesEl.classList.add("hidden");
        pdfFrame.src = pdfUrl;
        pdfFrame.classList.remove("hidden");
      }
    };
    pageImg.style.cursor = "zoom-in";
    pageImg.onclick = (e) => {
      e.stopPropagation();
      openImageLightbox(pageImg.src, `原文第 ${pageIndex} 页`);
    };
    pageImg.src = url;
    if (pageImg.complete && pageImg.naturalWidth) paint();
  });
  pagesEl.classList.remove("hidden");
}

function renderStdSliceCard(slice) {
  const path = stdSliceImageUrl(slice);
  const page = (slice.page_range || []).join("–");
  const caption = `${(slice.title_path || []).join(" / ") || slice.raw_title || slice.slice_id} · 页 ${page}`;
  const selected = state.stdSelectedSliceId === slice.slice_id ? " selected" : "";
  return `<div class="std-slice-leaf${selected}" data-slice-id="${escapeHtml(slice.slice_id)}" role="button" tabindex="0">
    <div class="std-slice-leaf-meta">
      <span class="std-slice-leaf-title">${escapeHtml(slice.raw_title || slice.section_key || slice.slice_id)}</span>
      <span class="muted sm">${escapeHtml(slice.section_key || "")}${page ? ` · 页 ${page}` : ""}</span>
    </div>
    ${path ? `<img class="std-slice-thumb" src="${path}" alt="${escapeHtml(caption)}" title="${escapeHtml(caption)}" loading="lazy" />` : '<p class="muted sm">无切片图</p>'}
  </div>`;
}

function stdSliceNodeHasBody(node) {
  return Boolean(node.children?.size || node.slices?.length);
}

function renderStdSliceNode(node, collapsedSet, depth = 0) {
  if (!stdSliceNodeHasBody(node)) return "";
  const pathKey = node.path.join("\u0001");
  const collapsed = Boolean(pathKey) && collapsedSet.has(pathKey);
  const childHtml = [...node.children.values()]
    .map((child) => renderStdSliceNode(child, collapsedSet, depth + 1))
    .join("");
  const sliceHtml = (node.slices || []).map((s) => renderStdSliceCard(s)).join("");
  if (!node.title && depth === 0) {
    return childHtml + sliceHtml;
  }
  return `<div class="std-slice-node" data-depth="${depth}" data-slice-path="${escapeHtml(pathKey)}">
    <div class="std-slice-node-head">
      ${stdSliceNodeHasBody(node)
        ? `<button type="button" class="std-slice-toggle" data-slice-path="${escapeHtml(pathKey)}" aria-expanded="${!collapsed}">${collapsed ? "▶" : "▼"}</button>`
        : '<span class="std-slice-toggle-spacer"></span>'}
      <span class="std-slice-node-title">${escapeHtml(node.title)}</span>
      <span class="muted sm std-slice-node-count">${node.slices.length ? `${node.slices.length} 切片` : ""}</span>
    </div>
    <div class="std-slice-node-body${collapsed ? " collapsed" : ""}">
      ${sliceHtml}
      ${childHtml}
    </div>
  </div>`;
}

async function renderStdSliceTree(standardId) {
  const box = $("std-slice-tree");
  if (!box) return;
  try {
    const manifest = await api(`/api/standards/${standardId}/slices`);
    state.stdSliceManifest = manifest;
    if (manifest.ready === false) {
      box.innerHTML = `<p class="muted">${escapeHtml(manifest.message || "切片处理中，请稍候…")}</p>`;
      renderStdSliceSourcePanel(null);
      return;
    }
    const slices = manifest.slices || [];
    if (!slices.length) {
      box.innerHTML = '<p class="muted">暂无切片</p>';
      return;
    }
    const collapsedSet = getStdSliceCollapsedSet(standardId);
    const tree = buildStdSliceTree(slices);
    box.innerHTML = renderStdSliceNode(tree, collapsedSet, 0);
    bindStdThumbLightboxes(box);
    if (state.stdSelectedSliceId) {
      selectStdSlice(state.stdSelectedSliceId);
    } else {
      renderStdSliceSourcePanel(null);
    }
  } catch {
    box.innerHTML = '<p class="muted">切片尚未就绪</p>';
    renderStdSliceSourcePanel(null);
  }
}

function toggleStdSliceNode(pathKey) {
  if (!state.currentStandardId || !pathKey) return;
  const collapsedSet = getStdSliceCollapsedSet(state.currentStandardId);
  if (collapsedSet.has(pathKey)) collapsedSet.delete(pathKey);
  else collapsedSet.add(pathKey);
  renderStdSliceTreeFromCache();
}

function setAllStdSliceCollapsed(collapsed) {
  if (!state.currentStandardId || !state.stdSliceManifest?.slices?.length) return;
  const collapsedSet = getStdSliceCollapsedSet(state.currentStandardId);
  collapsedSet.clear();
  if (collapsed) {
    const tree = buildStdSliceTree(state.stdSliceManifest.slices);
    const walk = (node) => {
      const pathKey = (node.path || []).join("\u0001");
      if (pathKey && stdSliceNodeHasBody(node)) collapsedSet.add(pathKey);
      node.children?.forEach(walk);
    };
    tree.children.forEach(walk);
  }
  renderStdSliceTreeFromCache();
}

function renderStdSliceTreeFromCache() {
  const box = $("std-slice-tree");
  if (!box || !state.stdSliceManifest?.slices?.length || !state.currentStandardId) return;
  const collapsedSet = getStdSliceCollapsedSet(state.currentStandardId);
  const tree = buildStdSliceTree(state.stdSliceManifest.slices);
  box.innerHTML = renderStdSliceNode(tree, collapsedSet, 0);
  bindStdThumbLightboxes(box);
  if (state.stdSelectedSliceId) {
    document.querySelectorAll(".std-slice-leaf").forEach((el) => {
      el.classList.toggle("selected", el.dataset.sliceId === state.stdSelectedSliceId);
    });
  }
}

function updateStdPublishBtn() {
  const btn = $("btn-std-publish");
  if (!btn) return;
  btn.disabled = state.selectedDraftIds.size === 0;
  btn.textContent = state.selectedDraftIds.size
    ? `批量发布自然语言 (${state.selectedDraftIds.size})`
    : "批量发布（自然语言）";
}

function setNlOverlapBusyVisible(visible, hintText) {
  const el = $("nl-overlap-busy-modal");
  if (!el) return;
  const hint = el.querySelector(".nl-overlap-busy-hint");
  if (hint && hintText) hint.textContent = hintText;
  if (hint && !visible && !hintText) {
    hint.textContent = "正在比对本规则包内的自然语言与结构化规则，请稍候…";
  }
  el.classList.toggle("hidden", !visible);
}

async function confirmStdPublishOverlap(draftIds, packageId) {
  if (!state.currentStandardId || !draftIds?.length) return true;
  let busyShown = false;
  try {
    setNlOverlapBusyVisible(
      true,
      `正在检测 ${draftIds.length} 条草稿与规则包内规则（含本批互检），请稍候…`,
    );
    busyShown = true;
    const res = await api(`/api/standards/${state.currentStandardId}/publish-precheck`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft_ids: draftIds, package_id: packageId }),
    });
    setNlOverlapBusyVisible(false);
    busyShown = false;
    if (!res?.has_issues) return true;
    const items = Array.isArray(res?.items) ? res.items : [];
    const problem = items.filter((it) => it.has_duplicates || it.has_conflicts);
    if (!problem.length) return true;
    const sections = problem.map((it) => {
      const overlap = it.overlap || {};
      const scope = overlap.scope || {};
      return {
        title: `草稿：${it.name || it.draft_id}`,
        overlap,
        candidateName: it.name || "",
        candidatePrompt: scope.prompt_normalized || "",
      };
    });
    if (window.NlRuleEntry?.showOverlapConfirm && window.NlRuleEntry?.buildOverlapModalModelFromSections) {
      const model = window.NlRuleEntry.buildOverlapModalModelFromSections(sections);
      return window.NlRuleEntry.showOverlapConfirm(model, {
        title: "重复/冲突检测",
        confirmText: "仍要发布",
        cancelText: "取消",
      });
    }
    return showConfirm("目标规则包内检测到重复或冲突，是否仍要发布？", {
      title: "重复/冲突检测",
      confirmText: "仍要发布",
      cancelText: "取消",
    });
  } catch (e) {
    console.warn("std publish overlap precheck failed", e);
    return showConfirm(
      `冲突/重复检测未能完成：${e.message || e}\n是否仍要发布？`,
      { title: "检测异常", confirmText: "仍要发布", cancelText: "取消" },
    );
  } finally {
    if (busyShown) setNlOverlapBusyVisible(false);
  }
}

async function publishStdDrafts() {
  const ids = [...state.selectedDraftIds];
  if (!ids.length || !state.currentStandardId) return;
  setupStdPublishModal();
  const packageId = await showStdPublishDialog(ids.length);
  if (!packageId) return;
  const overlapOk = await confirmStdPublishOverlap(ids, packageId);
  if (!overlapOk) return;
  const res = await api(`/api/standards/${state.currentStandardId}/publish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ draft_ids: ids, package_id: packageId }),
  });
  ids.forEach((id) => state.selectedDraftIds.delete(id));
  if (res.errors?.length) alert(`部分失败：\n${res.errors.join("\n")}`);
  await loadRules();
  await loadStandardDetail(state.currentStandardId);
  alert(`已以自然语言发布 ${res.published_rule_ids?.length || 0} 条规则`);
}

/** 单条入库弹窗状态 */
const stdIngestState = {
  draftId: null,
  packageId: null,
  parseResult: null,
  busy: false,
};

function collectStdDraftFields(draftId) {
  const name = document.querySelector(`[data-std-draft-name="${draftId}"]`)?.value?.trim() || "";
  const auditPrompt =
    document.querySelector(`[data-std-draft-prompt="${draftId}"]`)?.value?.trim() || "";
  const reviewArea =
    document.querySelector(`[data-std-draft-area="${draftId}"]`)?.value || "title_block";
  const severity =
    document.querySelector(`[data-std-draft-severity="${draftId}"]`)?.value || "WARNING";
  const suggestion =
    document.querySelector(`[data-std-draft-suggestion="${draftId}"]`)?.value?.trim() || "";
  let grain = document.querySelector(`[data-std-draft-grain="${draftId}"]`)?.value || "area";
  let property = document.querySelector(`[data-std-draft-property="${draftId}"]`)?.value?.trim() || "";
  const fmtRoot = document.querySelector(`[data-std-draft-formats="${draftId}"]`);
  const drawingFormats = fmtRoot?._getFormats?.() || ["PDF"];
  let dimensionTypeId = "";
  if (reviewArea === "drawing_area") {
    dimensionTypeId =
      document.querySelector(`[data-std-draft-anno="${draftId}"]`)?.value?.trim() || "";
    grain = "area";
    property = "";
  }
  return {
    name,
    auditPrompt,
    reviewArea,
    severity,
    suggestion,
    grain,
    property,
    drawingFormats,
    dimensionTypeId,
  };
}

function setStdIngestStep(step, cls) {
  document.querySelectorAll("[data-std-ingest-step]").forEach((el) => {
    el.classList.remove("is-active", "is-done", "is-error");
    if (el.dataset.stdIngestStep === step && cls) el.classList.add(cls);
  });
}

function resetStdIngestParsePanels() {
  stdIngestState.parseResult = null;
  setStdIngestStep("preflight", "");
  setStdIngestStep("parse", "");
  const banner = $("std-ingest-banner");
  if (banner) {
    banner.className = "nl-parse-pipeline-banner muted sm";
    banner.textContent = "尚未分析。请点击「规则预检与解析」。";
  }
  const pfS = $("std-ingest-pf-status");
  const pfD = $("std-ingest-pf-detail");
  const pS = $("std-ingest-parse-status");
  const pD = $("std-ingest-parse-detail");
  if (pfS) {
    pfS.className = "nl-parse-pipeline-status is-muted";
    pfS.textContent = "等待开始…";
  }
  if (pfD) pfD.innerHTML = "";
  if (pS) {
    pS.className = "nl-parse-pipeline-status is-muted";
    pS.textContent = "等待预检通过…";
  }
  if (pD) pD.innerHTML = "";
  const btnStruct = $("std-ingest-as-structured");
  const btnNl = $("std-ingest-as-nl");
  if (btnStruct) {
    btnStruct.disabled = true;
    btnStruct.title = "仅当解析为完整结构化时可点";
  }
  if (btnNl) btnNl.disabled = false;
}

function hideStdIngestModal() {
  const modal = $("std-ingest-modal");
  if (!modal) return;
  modal.classList.add("hidden");
  modal.setAttribute("aria-hidden", "true");
  stdIngestState.draftId = null;
  stdIngestState.packageId = null;
  stdIngestState.parseResult = null;
  stdIngestState.busy = false;
}

function showStdIngestModal({ draftId, packageId, fields }) {
  const modal = $("std-ingest-modal");
  if (!modal) return;
  stdIngestState.draftId = draftId;
  stdIngestState.packageId = packageId;
  stdIngestState.parseResult = null;
  const areaLabel =
    {
      title_block: "标题栏",
      bom: "明细栏",
      revisions: "变更栏",
      additional_block: "附加栏",
      technical_requirements: "技术要求",
      drawing_area: "绘图区",
    }[fields.reviewArea] || fields.reviewArea;
  $("std-ingest-meta").textContent =
    `规则：${fields.name || "—"} · 区域：${areaLabel}` +
    (fields.dimensionTypeId ? ` · 目标类型：${fields.dimensionTypeId}` : "") +
    ` · 规则包：${packageId}`;
  $("std-ingest-prompt").value = fields.auditPrompt || "";
  resetStdIngestParsePanels();
  modal.classList.remove("hidden");
  modal.setAttribute("aria-hidden", "false");
}

function stdIngestConditionsFromParse(result, prompt) {
  if (!result) return null;
  if (result.textCondition && typeof result.textCondition === "object") {
    const c = { ...result.textCondition };
    if (prompt && !String(c.natural_language || "").trim()) c.natural_language = prompt;
    return [c];
  }
  if (result.condition && typeof result.condition === "object") {
    const c = { ...result.condition };
    if (prompt && !String(c.natural_language || "").trim()) c.natural_language = prompt;
    return [c];
  }
  return null;
}

async function runStdIngestParse() {
  if (stdIngestState.busy || !stdIngestState.draftId) return;
  const fields = collectStdDraftFields(stdIngestState.draftId);
  const prompt = fields.auditPrompt;
  if (!prompt) {
    alert("判定逻辑为空，请先保存草稿内容");
    return;
  }
  if (fields.reviewArea === "drawing_area" && !fields.dimensionTypeId) {
    alert("绘图区请先选择目标类型并保存");
    return;
  }
  const Nl = window.NlRuleEntry;
  if (!Nl?.requestPreflightNaturalLanguage || !Nl?.requestParseNaturalLanguage) {
    alert("规则预检模块未加载，请刷新页面后重试");
    return;
  }
  stdIngestState.busy = true;
  const runBtn = $("std-ingest-run-parse");
  if (runBtn) {
    runBtn.disabled = true;
    runBtn.textContent = "预检/解析中…";
  }
  resetStdIngestParsePanels();
  $("std-ingest-as-nl").disabled = true;
  setStdIngestStep("preflight", "is-active");
  const banner = $("std-ingest-banner");
  if (banner) {
    banner.className = "nl-parse-pipeline-banner muted sm";
    banner.textContent = "正在进行规则预检…";
  }
  const pfS = $("std-ingest-pf-status");
  if (pfS) {
    pfS.className = "nl-parse-pipeline-status is-muted";
    pfS.textContent = "预检进行中…";
  }
  try {
    const preflight = await Nl.requestPreflightNaturalLanguage(
      prompt,
      fields.reviewArea,
      fields.dimensionTypeId || undefined,
      null,
      {
        text_audit_grain: fields.grain || "area",
        property:
          fields.grain === "item" &&
          (fields.reviewArea === "title_block" || fields.reviewArea === "additional_block")
            ? fields.property || "__all__"
            : "",
      },
    );
    const pfDetail = $("std-ingest-pf-detail");
    const unsupported =
      String(preflight?.parse_mode || "") === "unsupported" ||
      preflight?.nl_only === true ||
      preflight?.structured_entry === false;
    if (preflight?.passed === false) {
      setStdIngestStep("preflight", unsupported ? "is-done" : "is-error");
      if (pfS) {
        pfS.className = `nl-parse-pipeline-status ${unsupported ? "is-warn" : "is-error"}`;
        pfS.textContent = unsupported
          ? "预检：该区域/类型不支持结构化"
          : "预检未通过";
      }
      if (pfDetail) {
        pfDetail.innerHTML = `<div>${escapeHtml(preflight.reason || "")}</div>`;
      }
      if (banner) {
        banner.className = `nl-parse-pipeline-banner ${unsupported ? "is-warn" : "is-error"}`;
        banner.textContent = unsupported
          ? "无法转结构化，可「以自然语言入库」。"
          : "预检未通过，请改判定逻辑后重新分析；仍可以自然语言入库。";
      }
      stdIngestState.parseResult = { status: "none", preflight, review_area: fields.reviewArea };
      $("std-ingest-as-nl").disabled = false;
      return;
    }
    setStdIngestStep("preflight", "is-done");
    if (pfS) {
      pfS.className = "nl-parse-pipeline-status is-ok";
      pfS.textContent = "预检通过";
    }
    if (pfDetail) pfDetail.innerHTML = `<div>${escapeHtml(preflight.reason || "通过")}</div>`;
    setStdIngestStep("parse", "is-active");
    if (banner) banner.textContent = "预检通过，正在解析为结构化规则…";
    const pS = $("std-ingest-parse-status");
    if (pS) {
      pS.className = "nl-parse-pipeline-status is-muted";
      pS.textContent = "解析进行中…";
    }
    const result = await Nl.requestParseNaturalLanguage(
      prompt,
      fields.reviewArea,
      fields.dimensionTypeId || undefined,
      preflight,
      {
        text_audit_grain: fields.grain || "area",
        property:
          fields.grain === "item" &&
          (fields.reviewArea === "title_block" ||
            fields.reviewArea === "additional_block")
            ? fields.property || "__all__"
            : "",
      },
    );
    if (!result.preflight) result.preflight = preflight;
    stdIngestState.parseResult = result;
    const status = result.status || "none";
    const pD = $("std-ingest-parse-detail");
    setStdIngestStep(
      "parse",
      status === "full" || status === "partial" ? "is-done" : "is-error",
    );
    if (pS) {
      pS.className = `nl-parse-pipeline-status ${
        status === "full" ? "is-ok" : status === "partial" ? "is-warn" : "is-error"
      }`;
      pS.textContent =
        status === "full"
          ? "解析成功（完整）"
          : status === "partial"
            ? "部分解析"
            : "解析失败";
    }
    if (pD) {
      let parseDetail = `<div>${escapeHtml(result.reason || "")}</div>`;
      const missingZh =
        Array.isArray(result.missing_labels_zh) && result.missing_labels_zh.length
          ? result.missing_labels_zh.join("、")
          : Array.isArray(result.missing) && result.missing.length
            ? result.missing.join("、")
            : "";
      if (missingZh) {
        parseDetail += `<div class="muted sm" style="margin-top:6px">待补全：${escapeHtml(missingZh)}</div>`;
      }
      pD.innerHTML = parseDetail;
    }
    if (banner) {
      if (status === "full") {
        banner.className = "nl-parse-pipeline-banner is-ok";
        banner.textContent = "可「以结构化入库」，也可「以自然语言入库」。";
      } else if (status === "partial") {
        banner.className = "nl-parse-pipeline-banner is-warn";
        banner.textContent =
          "仅部分解析成功。标准管理入库要求完整结构化，请改文后重析，或以自然语言入库。";
      } else {
        banner.className = "nl-parse-pipeline-banner is-error";
        banner.textContent = "无法转结构化，请「以自然语言入库」或修改判定逻辑后重析。";
      }
    }
    const btnStruct = $("std-ingest-as-structured");
    if (btnStruct) {
      btnStruct.disabled = status !== "full" || !stdIngestConditionsFromParse(result, prompt);
      btnStruct.title =
        status === "full" ? "将以结构化规则写入规则中心" : "需完整解析成功才可结构化入库";
    }
    $("std-ingest-as-nl").disabled = false;
  } catch (e) {
    if (banner) {
      banner.className = "nl-parse-pipeline-banner is-error";
      banner.textContent = `分析失败：${e.message || e}`;
    }
    setStdIngestStep("preflight", "is-error");
    $("std-ingest-as-nl").disabled = false;
  } finally {
    stdIngestState.busy = false;
    if (runBtn) {
      runBtn.disabled = false;
      runBtn.textContent = "规则预检与解析";
    }
  }
}

async function openStdDraftIngest(draftId) {
  if (!state.currentStandardId || !draftId) return;
  await saveStdDraft(draftId);
  setupStdPublishModal();
  const packageId = await showStdPublishDialog(1);
  if (!packageId) return;
  const overlapOk = await confirmStdPublishOverlap([draftId], packageId);
  if (!overlapOk) return;
  const fields = collectStdDraftFields(draftId);
  if (!fields.name || !fields.auditPrompt) {
    alert("规则名称与判定逻辑不能为空");
    return;
  }
  showStdIngestModal({ draftId, packageId, fields });
}

async function commitStdIngestAsNl() {
  if (!stdIngestState.draftId || !stdIngestState.packageId || !state.currentStandardId) return;
  const res = await api(`/api/standards/${state.currentStandardId}/publish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      draft_ids: [stdIngestState.draftId],
      package_id: stdIngestState.packageId,
    }),
  });
  if (res.errors?.length) {
    alert(`入库失败：\n${res.errors.join("\n")}`);
    return;
  }
  state.selectedDraftIds.delete(stdIngestState.draftId);
  hideStdIngestModal();
  await loadRules();
  await loadStandardDetail(state.currentStandardId);
  alert(`已以自然语言入库 ${res.published_rule_ids?.length || 0} 条`);
}

async function commitStdIngestAsStructured() {
  if (!stdIngestState.draftId || !stdIngestState.packageId || !state.currentStandardId) return;
  const fields = collectStdDraftFields(stdIngestState.draftId);
  const conditions = stdIngestConditionsFromParse(
    stdIngestState.parseResult,
    fields.auditPrompt,
  );
  if (!conditions?.length) {
    alert("无完整结构化条件，请先成功解析或改用自然语言入库");
    return;
  }
  const reviewArea =
    stdIngestState.parseResult?.review_area || fields.reviewArea || "title_block";
  const res = await api(`/api/standards/${state.currentStandardId}/publish-structured`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      draft_id: stdIngestState.draftId,
      package_id: stdIngestState.packageId,
      review_area: reviewArea,
      conditions,
    }),
  });
  if (res.errors?.length) {
    alert(`结构化入库失败：\n${res.errors.join("\n")}`);
    return;
  }
  state.selectedDraftIds.delete(stdIngestState.draftId);
  hideStdIngestModal();
  await loadRules();
  await loadStandardDetail(state.currentStandardId);
  alert(`已以结构化规则入库 ${res.published_rule_ids?.length || 0} 条`);
}

function setupStdIngestModal() {
  const modal = $("std-ingest-modal");
  if (!modal || modal.dataset.initialized === "1") return;
  modal.dataset.initialized = "1";
  modal.querySelectorAll("[data-std-ingest-close]").forEach((el) => {
    el.addEventListener("click", () => hideStdIngestModal());
  });
  $("std-ingest-run-parse")?.addEventListener("click", () =>
    runStdIngestParse().catch((e) => alert(e.message)),
  );
  $("std-ingest-as-nl")?.addEventListener("click", () =>
    commitStdIngestAsNl().catch((e) => alert(e.message)),
  );
  $("std-ingest-as-structured")?.addEventListener("click", () =>
    commitStdIngestAsStructured().catch((e) => alert(e.message)),
  );
}

const STD_TAB_PANELS = {
  drafts: "std-tab-drafts",
  archived: "std-tab-archived",
  slices: "std-tab-slices",
};

function setupStdArchivedSubTabs() {
  document.querySelectorAll("#std-archived-sub-tabs .sub-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#std-archived-sub-tabs .sub-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.stdArchivedTab;
      $("std-archived-panel-geometry")?.classList.toggle("hidden", tab !== "geometry");
      $("std-archived-panel-unknown")?.classList.toggle("hidden", tab !== "unknown");
      $("std-archived-panel-other")?.classList.toggle("hidden", tab !== "other");
    });
  });
}

function setupStdSubTabs() {
  document.querySelectorAll("#std-sub-tabs .sub-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#std-sub-tabs .sub-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.stdTab;
      Object.entries(STD_TAB_PANELS).forEach(([key, panelId]) => {
        $(panelId)?.classList.toggle("hidden", tab !== key);
      });
    });
  });
  $("std-slice-tree")?.addEventListener("click", (e) => {
    const leaf = e.target.closest(".std-slice-leaf");
    if (leaf?.dataset.sliceId) {
      if (!e.target.closest(".std-slice-thumb")) {
        selectStdSlice(leaf.dataset.sliceId);
      }
      return;
    }
    if (e.target.closest(".std-slice-thumb")) return;
    const head = e.target.closest(".std-slice-node-head");
    const btn = e.target.closest(".std-slice-toggle") || head?.querySelector(".std-slice-toggle");
    if (!btn?.dataset.slicePath) return;
    e.preventDefault();
    toggleStdSliceNode(btn.dataset.slicePath);
  });
  $("std-slice-tree")?.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const leaf = e.target.closest(".std-slice-leaf");
    if (!leaf?.dataset.sliceId) return;
    e.preventDefault();
    selectStdSlice(leaf.dataset.sliceId);
  });
}

function isBubbleResultView() {
  if (window.__PARSE_AGENT__) return false;
  return document.querySelector(".parse-result-card-tab.active")?.dataset.resultView === "bubble";
}

function annotationDisplayType(item) {
  return item?.attributes_zh || item?.attribute_ids?.[0] || item?.class_name || "—";
}

let parseLayoutLoadSeq = 0;

function layoutDetectionsPath(data) {
  const arts = data?.parse_artifacts || data?.artifacts || {};
  return arts.detections_json || arts.layout_dets_json || "";
}

/** 与尺寸管线一致：drawing 版面框，置信度高于 0.5，按距左上角由近到远。 */
function layoutDrawingRegions(payload) {
  const dets = payload?.detections || payload?.layout_dets || [];
  const regions = [];
  dets.forEach((det) => {
    const kind = String(det?.class_name || det?.kind || "").trim().toLowerCase();
    if (kind !== "drawing") return;
    const conf = Number(det?.confidence ?? det?.score ?? 1);
    if (!Number.isFinite(conf) || conf <= 0.5) return;
    const box = det?.xyxy || det?.bbox;
    if (!box || box.length < 4) return;
    const xyxy = [0, 1, 2, 3].map((i) => Number(box[i]));
    if (xyxy.some((n) => !Number.isFinite(n))) return;
    regions.push({ kind, xyxy });
  });
  regions.sort((a, b) => {
    const da = a.xyxy[0] * a.xyxy[0] + a.xyxy[1] * a.xyxy[1];
    const db = b.xyxy[0] * b.xyxy[0] + b.xyxy[1] * b.xyxy[1];
    return da - db || a.xyxy[1] - b.xyxy[1] || a.xyxy[0] - b.xyxy[0];
  });
  return regions;
}

async function loadParseLayoutRegions(data) {
  const seq = ++parseLayoutLoadSeq;
  const path = layoutDetectionsPath(data);
  const jobId = data?.job_id || "";
  if (!path) {
    state.parseLayoutRegions = [];
    state.parseLayoutLoadedKey = "";
    state.bubbleNumberSignature = "";
    renderBubbleAnnotationList();
    if (isBubbleResultView()) drawParseBboxes();
    return;
  }
  const key = `${jobId}|${path}`;
  if (state.parseLayoutLoadedKey === key) return;
  try {
    const resp = await fetch(fileServeUrl(path), { credentials: "same-origin" });
    if (!resp.ok || seq !== parseLayoutLoadSeq) return;
    const payload = await resp.json();
    if (seq !== parseLayoutLoadSeq) return;
    state.parseLayoutRegions = layoutDrawingRegions(payload);
    state.parseLayoutLoadedKey = key;
    renderBubbleAnnotationList();
    if (isBubbleResultView()) drawParseBboxes();
  } catch (err) {
    console.warn("[parse] 版面 detections 读取失败", err);
  }
}

function regionXyxy(regionName, regions) {
  const matched = String(regionName || "").match(/^(.*)#(\d+)$/i);
  if (!matched || !regions?.length) return null;
  const roi = regions[Number(matched[2]) - 1];
  if (!roi?.xyxy) return null;
  if (roi.kind && roi.kind !== matched[1].toLowerCase()) return null;
  return roi.xyxy;
}

/** 屏幕坐标下，从正上方向逆时针转到 (x, y) 的角度。 */
function ccwAngleFromUp(x, y, ox, oy) {
  const ang = Math.atan2(-(x - ox), -(y - oy));
  return ang < 0 ? ang + Math.PI * 2 : ang;
}

function ccwDelta(x, y, ox, oy, start) {
  let delta = ccwAngleFromUp(x, y, ox, oy) - start;
  if (delta < 0) delta += Math.PI * 2;
  return delta;
}

function orderCounterclockwiseFromPoint(points, seed) {
  if (!seed || points.length <= 1) return points;
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  points.forEach((point) => {
    minX = Math.min(minX, point.x1);
    minY = Math.min(minY, point.y1);
    maxX = Math.max(maxX, point.x2);
    maxY = Math.max(maxY, point.y2);
  });
  const ox = (minX + maxX) / 2;
  const oy = (minY + maxY) / 2;
  const start = ccwAngleFromUp(seed.x, seed.y, ox, oy);
  return [...points].sort((a, b) => {
    const aa = ccwDelta(a.x, a.y, ox, oy, start);
    const bb = ccwDelta(b.x, b.y, ox, oy, start);
    if (Math.abs(aa - bb) > 1e-6) return aa - bb;
    if (a.key === seed.key) return -1;
    if (b.key === seed.key) return 1;
    return (a.x1 * a.x1 + a.y1 * a.y1) - (b.x1 * b.x1 + b.y1 * b.y1);
  });
}

function layoutBoxForGroup(regionName, group, regions) {
  const xyxy = regionXyxy(regionName, regions);
  if (!xyxy) return null;
  const [x1, y1, x2, y2] = xyxy;
  const ox = (x1 + x2) / 2;
  const oy = (y1 + y2) / 2;
  const xs = group.map((entry) => entry.cx).sort((a, b) => a - b);
  const ys = group.map((entry) => entry.cy).sort((a, b) => a - b);
  const mx = xs[Math.floor((xs.length - 1) / 2)];
  const my = ys[Math.floor((ys.length - 1) / 2)];
  const half = 0.5 * Math.hypot(x2 - x1, y2 - y1);
  if (Math.hypot(mx - ox, my - oy) > Math.max(half * 1.5, 8)) return null;
  return { x1, y1, x2, y2, x: ox, y: oy };
}

function groupBounds(group) {
  let x1 = Infinity;
  let y1 = Infinity;
  let x2 = -Infinity;
  let y2 = -Infinity;
  group.forEach((entry) => {
    x1 = Math.min(x1, entry.cx);
    y1 = Math.min(y1, entry.cy);
    x2 = Math.max(x2, entry.cx);
    y2 = Math.max(y2, entry.cy);
  });
  return {
    x1,
    y1,
    x2,
    y2,
    x: (x1 + x2) / 2,
    y: (y1 + y2) / 2,
  };
}

function sortGroupCounterclockwise(group, bounds, startEntry) {
  const sx = startEntry ? startEntry.cx : bounds.x1;
  const sy = startEntry ? startEntry.cy : bounds.y1;
  const start = ccwAngleFromUp(sx, sy, bounds.x, bounds.y);
  group.sort((a, b) => {
    const aa = ccwDelta(a.cx, a.cy, bounds.x, bounds.y, start);
    const bb = ccwDelta(b.cx, b.cy, bounds.x, bounds.y, start);
    if (Math.abs(aa - bb) > 1e-6) return aa - bb;
    if (startEntry && a === startEntry) return -1;
    if (startEntry && b === startEntry) return 1;
    const da = a.x1 * a.x1 + a.y1 * a.y1;
    const db = b.x1 * b.x1 + b.y1 * b.y1;
    return da - db || a.index - b.index;
  });
}

function closestToTopLeft(group) {
  return group.reduce((best, entry) => {
    const da = entry.x1 * entry.x1 + entry.y1 * entry.y1;
    const db = best.x1 * best.x1 + best.y1 * best.y1;
    if (da < db - 1e-6) return entry;
    if (Math.abs(da - db) <= 1e-6 && (entry.y1 < best.y1 || (entry.y1 === best.y1 && entry.x1 < best.x1))) return entry;
    return best;
  });
}

/** 1 号是最靠近图纸左上角的标注；从其所属版面起，区域内逆时针连续编号。 */
function bubbleAnnotationOrder(items) {
  const entries = (items || []).map((item, index) => {
    const box = item?.bbox;
    const x1 = Number(box?.[0]);
    const y1 = Number(box?.[1]);
    const x2 = Number(box?.[2]);
    const y2 = Number(box?.[3]);
    const ok = [x1, y1, x2, y2].every(Number.isFinite);
    return {
      item,
      index,
      ok,
      x1: ok ? x1 : 0,
      y1: ok ? y1 : 0,
      cx: ok ? (x1 + x2) / 2 : 0,
      cy: ok ? (y1 + y2) / 2 : 0,
    };
  });
  const groups = new Map();
  entries.forEach((entry) => {
    const key = entry.ok ? (entry.item?.region || "区外") : "__missing__";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(entry);
  });
  const placedEntries = entries.filter((entry) => entry.ok);
  if (!placedEntries.length) return entries.map((entry) => entry.item);

  const first = closestToTopLeft(placedEntries);
  const firstKey = first.item?.region || "区外";
  const regions = state.parseLayoutRegions || [];
  const placed = [];
  const loose = [];
  groups.forEach((group, key) => {
    if (key === "__missing__") return;
    const box = layoutBoxForGroup(key, group, regions);
    const bounds = box || groupBounds(group);
    const point = { key, ...bounds };
    if (box) placed.push(point);
    else loose.push(point);
  });
  const seed = [...placed, ...loose].find((point) => point.key === firstKey)
    || { key: firstKey, ...groupBounds(groups.get(firstKey) || [first]) };
  const others = [...placed, ...loose].filter((point) => point.key !== firstKey);
  const regionOrder = orderCounterclockwiseFromPoint([seed, ...others], seed);
  const ordered = [];
  regionOrder.forEach((point) => {
    const group = groups.get(point.key);
    if (!group) return;
    const startEntry = point.key === firstKey ? first : closestToTopLeft(group);
    sortGroupCounterclockwise(group, point, startEntry);
    ordered.push(...group);
  });
  (groups.get("__missing__") || []).forEach((entry) => ordered.push(entry));
  return ordered.map((entry) => entry.item);
}

function bubbleNumberInputSignature(items) {
  const regionKey = (state.parseLayoutRegions || [])
    .map((region) => (region?.xyxy || []).join(","))
    .join("|");
  const itemKey = (items || []).map((item) => (
    `${item?.annotation_id || ""}|${item?.region || ""}|${(item?.bbox || []).join(",")}`
  )).join(";");
  return `${regionKey}#${itemKey}`;
}

function currentBubbleOrder() {
  const items = state.parseData?.annotations?.items || [];
  const signature = bubbleNumberInputSignature(items);
  if (signature === state.bubbleNumberSignature && state.bubbleOrderedItems) {
    return state.bubbleOrderedItems;
  }
  const ordered = bubbleAnnotationOrder(items);
  ordered.forEach((item, index) => {
    if (item) item.__bubbleNo = index + 1;
  });
  state.bubbleNumberSignature = signature;
  state.bubbleOrderedItems = ordered;
  state.bubbleListSignature = "";
  return ordered;
}

function bubbleNoOf(item) {
  const no = Number(item?.__bubbleNo);
  return Number.isFinite(no) && no > 0 ? no : null;
}

function renderBubbleAnnotationList() {
  const box = $("parse-bubble-list");
  if (!box) return;
  const items = currentBubbleOrder();
  if (!items.length) {
    box.innerHTML = `<p class="muted parse-bubble-empty">暂无标注信息</p>`;
    return;
  }
  const rows = items.map((item) => {
    const active = state.selectedAnnotationId === item.annotation_id ? " ann-row-active" : "";
    const content = highlightParseSearchText(item.content || "—", { toleranceDisplay: true });
    const bubbleNo = bubbleNoOf(item);
    return `<tr class="${active.trim()}" data-annotation-id="${escapeHtml(item.annotation_id || "")}" data-bubble-no="${bubbleNo || ""}">
      <td class="parse-bubble-col-no">${bubbleNo || "—"}</td>
      <td class="parse-bubble-col-type">${escapeHtml(annotationDisplayType(item))}</td>
      <td class="parse-bubble-content">${content}</td>
    </tr>`;
  }).join("");
  box.innerHTML = `<table class="parse-bubble-table">
    <thead><tr><th class="parse-bubble-col-no">序号</th><th class="parse-bubble-col-type">类型</th><th>内容</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
  box.querySelectorAll("tbody tr").forEach((row) => {
    row.addEventListener("click", () => selectAnnotation(row.dataset.annotationId, { focus: true }));
  });
  state.bubbleListSignature = state.bubbleNumberSignature;
}

function setupParseResultCardTabs() {
  const tabs = document.querySelectorAll(".parse-result-card-tab");
  if (!tabs.length) return;
  tabs.forEach((btn) => {
    btn.addEventListener("click", () => {
      const view = btn.dataset.resultView;
      tabs.forEach((item) => {
        const active = item === btn;
        item.classList.toggle("active", active);
        item.setAttribute("aria-selected", active ? "true" : "false");
      });
      document.querySelectorAll("[data-result-pane]").forEach((pane) => {
        pane.classList.toggle("hidden", pane.dataset.resultPane !== view);
      });
      if (view === "bubble") renderBubbleAnnotationList();
      updateAnnotationCanvasMode();
      drawParseBboxes();
    });
  });
}

function setupParseSubTabs() {
  document.querySelectorAll("#parse-sub-tabs .sub-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#parse-sub-tabs .sub-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      updateAnnotationCanvasMode();
      renderParseSubPanel(btn.dataset.parseTab);
      drawParseBboxes();
      refreshParseSearchAfterRender();
    });
  });
}

function getActiveParseTab() {
  return document.querySelector("#parse-sub-tabs .sub-tab.active")?.dataset.parseTab || "title_block";
}

function parseTabStatusMark(key, ps) {
  if (!ps || window.__PARSE_AGENT__) return "";
  const textTabs = new Set(["title_block", "bom", "revisions", "additional_block", "technical_requirements"]);
  let status = "";
  if (textTabs.has(key)) status = ps.text;
  else if (key === "annotations") status = ps.annotations;
  if (status === "done") {
    return `<span class="parse-tab-mark ok" title="识别成功" aria-label="识别成功">✓</span>`;
  }
  if (status === "failed") {
    return `<span class="parse-tab-mark bad" title="识别失败" aria-label="识别失败">!</span>`;
  }
  return "";
}

function updateParseTabCounts(data) {
  const ps = data?.parse_status || {};
  document.querySelectorAll("#parse-sub-tabs .sub-tab").forEach((btn) => {
    const key = btn.dataset.parseTab;
    let count = 0;
    if (key === "annotations") count = data?.annotations?.total ?? (data?.annotations?.items?.length || 0);
    else count = textAreaDisplayCount(data?.text_areas?.[key]);
    const label = `${PARSE_TAB_LABELS[key] || key} (${count})`;
    if (window.__PARSE_AGENT__) {
      btn.textContent = label;
      return;
    }
    btn.innerHTML = `<span class="parse-tab-label">${escapeHtml(label)}${parseTabStatusMark(key, ps)}</span>`;
  });
  updateParseTabSummary();
}

function updateParseTabSummary() {
  const el = $("parse-tab-summary");
  if (!el) return;
  const data = state.parseData;
  const tab = getActiveParseTab();
  if (!data) {
    el.textContent = "";
    return;
  }
  const label = PARSE_TAB_LABELS[tab] || tab;
  let count = 0;
  let total = 0;
  if (tab === "annotations") {
    count = data.annotations?.items?.length || 0;
    total = data.annotations?.total || count;
    el.textContent = count ? `${label} ${count} 条${total !== count ? `（共 ${total} 条）` : ""}` : `${label} 0 条`;
  } else {
    count = textAreaDisplayCount(data.text_areas?.[tab]);
    el.textContent = count ? `${label} ${count} 条` : `${label} 0 条`;
  }
}

function escapeRegex(str) {
  return String(str).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function isActiveParseSearchMatch(matchKind, matchKey) {
  const cur = state.parseSearchMatches[state.parseSearchIndex];
  if (!cur) return false;
  if (cur.kind === "annotation") return matchKind === "annotation" && cur.id === matchKey;
  return cur.kind === matchKind && cur.index === matchKey;
}

function highlightParseSearchText(text, { active = false, toleranceDisplay = false } = {}) {
  const raw = String(text ?? "");
  if (toleranceDisplay && window.DimensionDisplay?.buildHighlightedHtml) {
    return window.DimensionDisplay.buildHighlightedHtml(raw, state.parseSearchQuery, { active });
  }
  const q = (state.parseSearchQuery || "").trim();
  if (!q) return escapeHtml(raw);
  const re = new RegExp(escapeRegex(q), "gi");
  let lastIndex = 0;
  const parts = [];
  let m;
  while ((m = re.exec(raw)) !== null) {
    parts.push(escapeHtml(raw.slice(lastIndex, m.index)));
    const cls = active ? "parse-search-mark parse-search-mark-active" : "parse-search-mark";
    parts.push(`<mark class="${cls}">${escapeHtml(m[0])}</mark>`);
    lastIndex = m.index + m[0].length;
    if (!m[0].length) {
      re.lastIndex += 1;
      break;
    }
  }
  parts.push(escapeHtml(raw.slice(lastIndex)));
  return parts.join("");
}

function collectParseSearchMatches(query) {
  const q = (query || "").trim().toLowerCase();
  if (!q || !state.parseData) return [];
  const tab = getActiveParseTab();
  const matches = [];
  const data = state.parseData;

  if (tab === "annotations") {
    (data.annotations?.items || []).forEach((a, index) => {
      const text = (a.content || "").toLowerCase();
      if (text.includes(q)) matches.push({ tab, kind: "annotation", id: a.annotation_id, index });
    });
  } else if (tab === "technical_requirements") {
    (data.text_areas?.technical_requirements?.items || []).forEach((t, index) => {
      if (techItemText(t).toLowerCase().includes(q)) matches.push({ tab, kind: "tech", index });
    });
  } else if (tab === "title_block" || tab === "additional_block") {
    (data.text_areas?.[tab]?.items || []).forEach((row, index) => {
      const hay = `${row.label || ""} ${row.value ?? ""}`.toLowerCase();
      if (hay.includes(q)) matches.push({ tab, kind: tab, index });
    });
  } else {
    (data.text_areas?.[tab]?.items || []).forEach((row, index) => {
      const hay = Object.entries(row || {})
        .filter(([k]) => !k.startsWith("is_"))
        .map(([, v]) => String(v ?? ""))
        .join(" ")
        .toLowerCase();
      if (hay.includes(q)) matches.push({ tab, kind: tab, index });
    });
  }
  return matches;
}

function clearParseSearchHighlights() {
  document.querySelectorAll("#parse-sub-panels .parse-search-hit, #parse-sub-panels .parse-search-active").forEach((el) => {
    el.classList.remove("parse-search-hit", "parse-search-active");
  });
}

function markParseSearchHits() {
  clearParseSearchHighlights();
  state.parseSearchMatches.forEach((m, idx) => {
    const el = findParseSearchElement(m);
    if (el) el.classList.add(idx === state.parseSearchIndex ? "parse-search-active" : "parse-search-hit");
  });
}

function findParseSearchElement(match) {
  if (!match) return null;
  if (match.kind === "annotation") {
    return document.querySelector(`#parse-sub-panels .parse-ann-card[data-annotation-id="${CSS.escape(match.id)}"]`);
  }
  const area = match.tab || (match.kind === "tech" ? "technical_requirements" : match.kind);
  return document.querySelector(
    `#parse-sub-panels [data-text-area="${CSS.escape(area)}"][data-text-index="${match.index}"]`,
  );
}

function focusParseSearchMatch(idx) {
  if (idx < 0 || !state.parseSearchMatches.length) {
    clearParseSearchHighlights();
    updateParseSearchNavUI();
    return;
  }
  state.parseSearchIndex = idx;
  renderParseSubPanel(getActiveParseTab());
  markParseSearchHits();
  const m = state.parseSearchMatches[idx];
  if (m.kind === "annotation") {
    selectAnnotation(m.id, { focus: true });
  } else {
    const area = m.tab || (m.kind === "tech" ? "technical_requirements" : m.kind);
    selectTextAreaItem(area, m.index, { focus: true });
  }
  const el = findParseSearchElement(m);
  el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  updateParseSearchNavUI();
}

function updateParseSearchNavUI() {
  const total = state.parseSearchMatches.length;
  const cur = total && state.parseSearchIndex >= 0 ? state.parseSearchIndex + 1 : 0;
  const countEl = $("parse-search-count");
  if (countEl) countEl.textContent = total ? `${cur}/${total}` : "0/0";
  const prev = $("parse-search-prev");
  const next = $("parse-search-next");
  if (prev) prev.disabled = total <= 1;
  if (next) next.disabled = total <= 1;
}

function runParseTabSearch() {
  const q = $("parse-tab-search")?.value || "";
  state.parseSearchQuery = q;
  state.parseSearchMatches = collectParseSearchMatches(q);
  state.parseSearchIndex = state.parseSearchMatches.length ? 0 : -1;
  renderParseSubPanel(getActiveParseTab());
  markParseSearchHits();
  focusParseSearchMatch(state.parseSearchIndex);
}

function refreshParseSearchAfterRender() {
  if (!state.parseSearchQuery.trim()) {
    updateParseSearchNavUI();
    updateParseTabSummary();
    return;
  }
  state.parseSearchMatches = collectParseSearchMatches(state.parseSearchQuery);
  if (!state.parseSearchMatches.length) {
    state.parseSearchIndex = -1;
    clearParseSearchHighlights();
  } else if (state.parseSearchIndex >= state.parseSearchMatches.length) {
    state.parseSearchIndex = 0;
  }
  markParseSearchHits();
  if (state.parseSearchIndex >= 0) {
    const el = findParseSearchElement(state.parseSearchMatches[state.parseSearchIndex]);
    el?.scrollIntoView({ block: "nearest", behavior: "instant" });
  }
  updateParseSearchNavUI();
  updateParseTabSummary();
}

function setupParseSearch() {
  $("parse-search-run")?.addEventListener("click", () => runParseTabSearch());
  $("parse-tab-search")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runParseTabSearch();
    }
  });
  $("parse-search-prev")?.addEventListener("click", () => {
    if (!state.parseSearchMatches.length) return;
    const nextIdx = state.parseSearchIndex <= 0
      ? state.parseSearchMatches.length - 1
      : state.parseSearchIndex - 1;
    focusParseSearchMatch(nextIdx);
  });
  $("parse-search-next")?.addEventListener("click", () => {
    if (!state.parseSearchMatches.length) return;
    const nextIdx = state.parseSearchIndex >= state.parseSearchMatches.length - 1
      ? 0
      : state.parseSearchIndex + 1;
    focusParseSearchMatch(nextIdx);
  });
}

const WIDE_PARSE_TABLE_AREAS = new Set(["bom", "revisions"]);
const WIDE_PARSE_TABLE_MIN_COL_PX = 112;

function enableTableColumnResize(table, { force = false, wideTable = false, minColWidth = WIDE_PARSE_TABLE_MIN_COL_PX } = {}) {
  if (!table) return;
  if (force) {
    table.querySelectorAll(".col-resize-grip").forEach((g) => g.remove());
    delete table.dataset.resizeBound;
    table.classList.remove("data-table-wide");
  }
  if (table.dataset.resizeBound) return;
  table.dataset.resizeBound = "1";
  table.classList.add("data-table-resizable");
  table.style.tableLayout = "fixed";

  const headers = table.querySelectorAll("thead th");
  if (wideTable) {
    table.classList.add("data-table-wide");
    table.style.width = "max-content";
    table.style.minWidth = "100%";
    headers.forEach((th) => {
      if (!th.style.width) {
        th.style.width = `${minColWidth}px`;
        th.style.minWidth = `${minColWidth}px`;
      }
    });
  } else {
    table.style.width = "100%";
    headers.forEach((th) => {
      // 判定逻辑列故意不写 width，吃掉剩余空间；勿再均分成窄列
      if (!th.style.width && !th.classList.contains("col-logic")) {
        th.style.width = `${Math.max(80, Math.floor(100 / headers.length))}%`;
      }
    });
  }

  headers.forEach((th, index) => {
    if (index >= headers.length - 1 || th.classList.contains("col-check")) return;
    const grip = document.createElement("span");
    grip.className = "col-resize-grip";
    grip.title = "拖动调整列宽";
    grip.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const startX = e.clientX;
      const startW = th.offsetWidth;
      document.body.classList.add("col-resizing");
      const onMove = (ev) => {
        const nextW = Math.max(48, startW + ev.clientX - startX);
        th.style.width = `${nextW}px`;
        if (wideTable) th.style.minWidth = `${nextW}px`;
      };
      const onUp = () => {
        document.body.classList.remove("col-resizing");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
    th.appendChild(grip);
  });
}

function wrapResizableTable(table, { wideTable = false } = {}) {
  const wrap = document.createElement("div");
  wrap.className = wideTable ? "table-scroll-wrap table-scroll-wrap--wide" : "table-scroll-wrap";
  wrap.appendChild(table);
  enableTableColumnResize(table, { wideTable });
  return wrap;
}

function viewerScreenToLogical(pz, viewport, clientX, clientY) {
  if (!viewport || !pz) return { x: 0, y: 0 };
  if (typeof pz.screenToLogical === "function") {
    return pz.screenToLogical(clientX, clientY);
  }
  const rect = viewport.getBoundingClientRect();
  return {
    x: (clientX - rect.left - pz.tx) / pz.scale,
    y: (clientY - rect.top - pz.ty) / pz.scale,
  };
}

function screenToImageCoords(clientX, clientY) {
  return viewerScreenToLogical(state.panZoom, $("panzoom-viewport"), clientX, clientY);
}

function handleParseViewportPointer(e) {
  const { x, y } = screenToImageCoords(e.clientX, e.clientY);
  const activeTab = document.querySelector("#parse-sub-tabs .sub-tab.active")?.dataset.parseTab;
  if (isBubbleResultView() || activeTab === "annotations") {
    const id = (isBubbleResultView() && hitTestAnnotationCallout(e.clientX, e.clientY)) || hitTestAnnotation(x, y);
    if (!id) return false;
    selectAnnotation(id, { focus: false });
    return true;
  }
  if (TEXT_AREA_TABS.has(activeTab)) {
    const hit = hitTestTextAreaItem(activeTab, x, y);
    if (hit == null) return false;
    selectTextAreaItem(activeTab, hit, { focus: false });
    return true;
  }
  return false;
}

function parseViewShouldPreserve() {
  if (isBubbleResultView()) return !!state.selectedAnnotationId;
  const tab = document.querySelector("#parse-sub-tabs .sub-tab.active")?.dataset.parseTab;
  if (tab === "annotations") return !!state.selectedAnnotationId;
  if (TEXT_AREA_TABS.has(tab)) return !!state.selectedTextItem;
  return false;
}

function hitTestAnnotation(imageX, imageY) {
  const items = state.parseData?.annotations?.items || [];
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const a = items[i];
    const [x1, y1, x2, y2] = a.bbox || [];
    if (x2 == null) continue;
    if (imageX >= x1 && imageX <= x2 && imageY >= y1 && imageY <= y2) return a.annotation_id;
  }
  return null;
}

function hitTestTextAreaItem(area, imageX, imageY) {
  const size = getParseLogicalSize();
  if (!size?.width) return null;
  const items = state.parseData?.text_areas?.[area]?.items || [];
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const normBox = resolveTextItemBox(area, i);
    const px = normBoxToPixel(normBox, size.width, size.height);
    if (!px) continue;
    const [x1, y1, x2, y2] = px;
    if (imageX >= x1 && imageX <= x2 && imageY >= y1 && imageY <= y2) return i;
  }
  return null;
}

function zoomControlSpec(kind) {
  if (kind === "parse") {
    return {
      input: $("ann-focus-zoom"),
      label: $("ann-focus-zoom-val"),
      getPz: () => state.panZoom,
      viewport: $("panzoom-viewport"),
    };
  }
  return {
    input: $("report-ann-focus-zoom"),
    label: $("report-ann-focus-zoom-val"),
    getPz: () => state.previewPanZoom,
    viewport: $("preview-panzoom-viewport"),
  };
}

function formatZoomLabel(scale) {
  const n = Number(scale);
  if (!Number.isFinite(n)) return "1.00×";
  if (n < 1) return `${(Math.round(n * 100) / 100).toFixed(2)}×`;
  return `${(Math.round(n * 10) / 10).toFixed(1)}×`;
}

function snapZoomSliderValue(scale, input) {
  const min = parseFloat(input?.min) || 0.08;
  const max = parseFloat(input?.max) || 8;
  const clamped = Math.max(min, Math.min(max, scale));
  return clamped < 1 ? Math.round(clamped * 100) / 100 : Math.round(clamped * 10) / 10;
}

function syncZoomControl(kind) {
  const spec = zoomControlSpec(kind);
  const pz = spec.getPz?.();
  if (!spec.input || !pz || !Number.isFinite(pz.scale)) return;
  if (document.activeElement !== spec.input) {
    spec.input.value = String(snapZoomSliderValue(pz.scale, spec.input));
  }
  if (spec.label) spec.label.textContent = formatZoomLabel(pz.scale);
}

function applyZoomFromSlider(kind) {
  const spec = zoomControlSpec(kind);
  const pz = spec.getPz?.();
  const viewport = spec.viewport;
  if (!pz || !viewport || !spec.input) return;
  const next = parseFloat(spec.input.value);
  if (!Number.isFinite(next)) return;
  const prev = pz.scale || 1;
  const vw = viewport.clientWidth || 1;
  const vh = viewport.clientHeight || 1;
  const cx = (vw / 2 - (pz.tx || 0)) / prev;
  const cy = (vh / 2 - (pz.ty || 0)) / prev;
  pz.scale = Math.max(0.08, Math.min(8, next));
  pz.tx = vw / 2 - cx * pz.scale;
  pz.ty = vh / 2 - cy * pz.scale;
  pz.apply();
  if (spec.label) spec.label.textContent = formatZoomLabel(pz.scale);
}

function setupFocusZoomControls() {
  [
    ["ann-focus-zoom", "parse"],
    ["report-ann-focus-zoom", "report"],
  ].forEach(([id, kind]) => {
    const input = $(id);
    if (!input || input.dataset.bound) return;
    input.dataset.bound = "1";
    input.addEventListener("input", () => applyZoomFromSlider(kind));
  });
}

function focusBboxOnViewport(bbox, { pz, viewport, padding = 48 } = {}) {
  if (!pz || !viewport || !bbox?.length) return;
  let [x1, y1, x2, y2] = bbox;
  if (pz.mode === "pdf" && pz.layoutWidth && pz.logicalWidth) {
    const sx = pz.layoutWidth / pz.logicalWidth;
    const sy = pz.layoutHeight / pz.logicalHeight;
    x1 *= sx;
    y1 *= sy;
    x2 *= sx;
    y2 *= sy;
  }
  const bw = Math.max(x2 - x1, 8);
  const bh = Math.max(y2 - y1, 8);
  const vw = viewport.clientWidth;
  const vh = viewport.clientHeight;
  const fitScale = Math.min(vw / (bw + padding * 2), vh / (bh + padding * 2), 6);
  const zoomMul = Number(state.focusZoomMultiplier);
  const mul = Number.isFinite(zoomMul) && zoomMul > 0 ? zoomMul : 1;
  const cx = (x1 + x2) / 2;
  const cy = (y1 + y2) / 2;
  pz.scale = Math.max(0.08, Math.min(8, fitScale * mul));
  pz.tx = vw / 2 - cx * pz.scale;
  pz.ty = vh / 2 - cy * pz.scale;
  pz.apply();
}

function focusBboxOnMap(bbox) {
  focusBboxOnViewport(bbox, { pz: state.panZoom, viewport: $("panzoom-viewport") });
}

function focusBboxOnPreview(bbox) {
  focusBboxOnViewport(bbox, { pz: state.previewPanZoom, viewport: $("preview-panzoom-viewport") });
}

function techItemText(item) {
  if (typeof item === "string") return item;
  if (item && typeof item === "object") return String(item.text ?? "");
  return String(item ?? "");
}

function getTextCoordContext(data) {
  const d = data || state.parseData;
  return {
    pageSize: d?.page_size || d?.text_coord?.page_size || {},
    crops: d?.text_coord?.crops || [],
    ocrData: d?.text_coord?.ocr_data || {},
  };
}

function mergeNormBoxes(boxes) {
  const valid = (boxes || []).filter((b) => b && b.length === 4);
  if (!valid.length) return null;
  const xs1 = valid.map((b) => b[0]);
  const ys1 = valid.map((b) => b[1]);
  const xs2 = valid.map((b) => b[2]);
  const ys2 = valid.map((b) => b[3]);
  return [Math.min(...xs1), Math.min(...ys1), Math.max(...xs2), Math.max(...ys2)];
}

function normBoxToPixel(box, imgW, imgH) {
  if (!box || box.length !== 4 || !imgW || !imgH) return null;
  const [x1, y1, x2, y2] = box.map(Number);
  return [x1 / 1000 * imgW, y1 / 1000 * imgH, x2 / 1000 * imgW, y2 / 1000 * imgH];
}

function cropPageNormBox(cropId, ctx) {
  const crop = (ctx?.crops || []).find((c) => c.crop_id === cropId);
  if (!crop?.page_xyxy) return null;
  const pw = ctx?.pageSize?.width || crop.page_width;
  const ph = ctx?.pageSize?.height || crop.page_height;
  if (!pw || !ph) return null;
  const [x1, y1, x2, y2] = crop.page_xyxy;
  return [(x1 / pw) * 1000, (y1 / ph) * 1000, (x2 / pw) * 1000, (y2 / ph) * 1000];
}

/** @deprecated 明细行 x 扩到 crop 已迁至 text-extract；保留函数以免旧调用报错。 */
function expandNormBoxXToCrop(box, cropBox) {
  if (!box || box.length < 4) return box;
  if (!cropBox || cropBox.length < 4) return box.map(Number);
  return [Number(cropBox[0]), Number(box[1]), Number(cropBox[2]), Number(box[3])];
}

function boxFromOcrIndices(cropId, indices, ocrData) {
  if (!cropId || !Array.isArray(indices) || !indices.length) return null;
  const lines = ocrData?.[cropId]?.lines || [];
  const byIdx = Object.fromEntries(lines.map((ln) => [ln.index, ln]));
  const boxes = indices.map((i) => byIdx[i]?.box_page_norm).filter((b) => b && b.length === 4);
  return mergeNormBoxes(boxes);
}

function findOcrBoxesForText(cropId, text, ocrData) {
  const t = String(text ?? "").trim();
  if (!t || !cropId) return [];
  const lines = ocrData?.[cropId]?.lines || [];
  let matched = lines.filter((ln) => String(ln.text ?? "").trim() === t);
  if (!matched.length && t.length >= 4) {
    matched = lines.filter((ln) => {
      const lt = String(ln.text ?? "").trim();
      return lt.length >= 4 && (lt === t || lt.includes(t) || t.includes(lt));
    });
  }
  // 「第 张」「共 张」：OCR 常是分词或无空格
  if (!matched.length) {
    const nospace = t.replace(/\s+/g, "");
    if (nospace === "第张" || nospace === "共张") {
      const head = nospace[0];
      matched = lines.filter((ln) => {
        const lt = String(ln.text ?? "").trim();
        const ns = lt.replace(/\s+/g, "");
        return ns === nospace || new RegExp(`^${head}\\s*张$`).test(lt);
      });
      if (!matched.length) {
        const heads = lines.filter((ln) => String(ln.text ?? "").trim() === head);
        const zhangs = lines.filter((ln) => String(ln.text ?? "").trim() === "张");
        matched = [...heads, ...zhangs];
      }
    }
  }
  return matched.map((ln) => ln.box_page_norm).filter(Boolean);
}

/** 同文案多框时只留离 anchor 最近的一个（避免标题栏「材料/重量」误并变更表头）。 */
function pickNearestNormBox(boxes, anchorBox) {
  const valid = (boxes || []).filter((b) => b && b.length === 4);
  if (valid.length <= 1) return valid;
  if (!anchorBox || anchorBox.length !== 4) {
    // 无锚点：偏下（标题栏通常在变更栏下方）
    return [valid.reduce((best, b) => ((b[1] + b[3]) / 2 > (best[1] + best[3]) / 2 ? b : best))];
  }
  const ax = (Number(anchorBox[0]) + Number(anchorBox[2])) / 2;
  const ay = (Number(anchorBox[1]) + Number(anchorBox[3])) / 2;
  let best = valid[0];
  let bestD = Infinity;
  for (const b of valid) {
    const cx = (Number(b[0]) + Number(b[2])) / 2;
    const cy = (Number(b[1]) + Number(b[3])) / 2;
    const d = (cx - ax) ** 2 + (cy - ay) ** 2;
    if (d < bestD) {
      bestD = d;
      best = b;
    }
  }
  return [best];
}

function resolveTextRowBox(row, valueKey, ctx) {
  if (!row || typeof row !== "object") return null;
  const cropId = row._source_crop;
  const fromOcr = boxFromOcrIndices(cropId, row.ocr_line_indices, ctx?.ocrData);
  if (fromOcr) return fromOcr;
  const box = row.box_page_norm;
  if (box && box.length === 4 && Math.max(...box) <= 1000) return box;
  const val = row[valueKey] ?? row.label ?? row.text;
  if (val != null && String(val).trim()) {
    const merged = mergeNormBoxes(findOcrBoxesForText(cropId, val, ctx?.ocrData));
    if (merged) return merged;
  }
  return cropPageNormBox(cropId, ctx);
}

function resolveTableRowBox(row, columns, ctx) {
  const boxes = [];
  // 先用最稀有单元格作锚点，再就近并其它格，避免「Q235」等同文案把多行并成逐级变大框
  const cellVals = (columns || [])
    .map((col) => ({ col, val: row[col] }))
    .filter((x) => x.val != null && String(x.val).trim());
  const rarity = cellVals.map((x) => {
    const hits = findOcrBoxesForText(row._source_crop, x.val, ctx?.ocrData);
    return { ...x, hits, n: hits.length || 9999, len: String(x.val).trim().length };
  });
  rarity.sort((a, b) => a.n - b.n || b.len - a.len);
  let anchor = null;
  if (rarity.length && rarity[0].hits.length) {
    const ab = pickNearestNormBox(rarity[0].hits, null);
    anchor = mergeNormBoxes(ab);
    if (anchor) boxes.push(anchor);
  }
  for (const col of columns) {
    const direct = row[`${col}_box_page_norm`];
    if (direct && direct.length === 4 && Math.max(...direct) <= 1000) {
      boxes.push(direct);
      continue;
    }
    const colIdx = row[`${col}_ocr_line_indices`];
    if (colIdx && colIdx.length) {
      const fromOcr = boxFromOcrIndices(row._source_crop, colIdx, ctx?.ocrData);
      if (fromOcr) {
        boxes.push(fromOcr);
        continue;
      }
    }
    const val = row[col];
    if (val == null || !String(val).trim()) continue;
    const nearest = pickNearestNormBox(
      findOcrBoxesForText(row._source_crop, val, ctx?.ocrData),
      anchor || mergeNormBoxes(boxes),
    );
    const m = mergeNormBoxes(nearest);
    if (m) {
      boxes.push(m);
      if (!anchor) anchor = m;
    }
  }
  // 行级 ocr_line_indices 仅在没有单元格命中时回退（旧逻辑并集易膨胀）
  if (!boxes.length && row.ocr_line_indices) {
    const fromOcr = boxFromOcrIndices(row._source_crop, row.ocr_line_indices, ctx?.ocrData);
    if (fromOcr) return fromOcr;
  }
  return mergeNormBoxes(boxes) || (
    row.box_page_norm && row.box_page_norm.length === 4 && Math.max(...row.box_page_norm.map(Number)) <= 1000
      ? row.box_page_norm.map(Number)
      : null
  ) || cropPageNormBox(row._source_crop, ctx);
}

function resolveTextItemBox(area, index, data) {
  const d = data || state.parseData;
  const items = d?.text_areas?.[area]?.items || [];
  const row = items[index];
  if (!row) return null;
  const ctx = getTextCoordContext(d);
  if (area === "title_block" || area === "additional_block") {
    // label+value 并集；同文案多命中时就近选一处，避免并入变更栏同名表头
    const boxes = [];
    const fromOcr = boxFromOcrIndices(row._source_crop, row.ocr_line_indices, ctx?.ocrData);
    if (fromOcr) boxes.push(fromOcr);
    if (row.box_page_norm && row.box_page_norm.length === 4 && Math.max(...row.box_page_norm) <= 1000) {
      boxes.push(row.box_page_norm);
    }
    let anchor = mergeNormBoxes(boxes);
    const valueText = row.value;
    if (valueText != null && String(valueText).trim()) {
      const vBoxes = pickNearestNormBox(
        findOcrBoxesForText(row._source_crop, valueText, ctx?.ocrData),
        anchor,
      );
      const vm = mergeNormBoxes(vBoxes);
      if (vm) {
        boxes.push(vm);
        anchor = mergeNormBoxes([anchor, vm].filter(Boolean)) || vm;
      }
    }
    const labelText = row.label;
    if (labelText != null && String(labelText).trim()) {
      const lBoxes = pickNearestNormBox(
        findOcrBoxesForText(row._source_crop, labelText, ctx?.ocrData),
        anchor,
      );
      const lm = mergeNormBoxes(lBoxes);
      if (lm) boxes.push(lm);
    }
    return mergeNormBoxes(boxes) || cropPageNormBox(row._source_crop, ctx);
  }
  if (area === "technical_requirements") return resolveTextRowBox(row, "text", ctx);
  if (area === "bom" || area === "revisions") {
    // CAD/PRT/DWG 结构化行常直接带 box_page_norm；勿只走 OCR 匹配（无 text_coord 时会丢框）
    let rowBox = null;
    const direct = row.box_page_norm;
    if (direct && direct.length === 4 && Math.max(...direct.map(Number)) <= 1000) {
      rowBox = direct.map(Number);
    } else {
      const keys = Object.keys(row).filter(
        (k) =>
          !k.startsWith("_")
          && !k.endsWith("_box_page_norm")
          && !k.endsWith("_ocr_line_indices")
          && ![
            "cell_ids",
            "cell_styles",
            "cell_styles_uniform",
            "box_page_norm",
            "font",
            "font_size",
            "font_color",
            "ocr_line_indices",
          ].includes(k),
      );
      rowBox = resolveTableRowBox(row, keys, ctx);
    }
    // 明细行 x 扩到 crop：已由 text-extract 落盘（expand_merged_bom_boxes_x_to_crop）；此处直接用
    return rowBox;
  }
  return null;
}

function normalizeRegionBoxes(val) {
  if (!val) return [];
  if (Array.isArray(val) && val.length === 4 && val.every((x) => typeof x === "number" || typeof x === "string")) {
    return [val.map(Number)];
  }
  if (Array.isArray(val) && val.length && Array.isArray(val[0])) {
    return val.filter((b) => b && b.length === 4).map((b) => b.map(Number));
  }
  return [];
}

function resolveTextAreaRegionBoxes(area, data) {
  const regions = getTextAreaRegions(data);
  const fromRegion = normalizeRegionBoxes(regions[area]);
  if (fromRegion.length) return fromRegion;
  const d = data || state.parseData || state.previewParseData;
  const items = d?.text_areas?.[area]?.items || [];
  const ctx = getTextCoordContext(d);
  const boxes = items.map((_, i) => resolveTextItemBox(area, i, d)).filter(Boolean);
  const merged = mergeNormBoxes(boxes);
  return merged ? [merged] : [];
}

function resolveTextAreaRegionBox(area, data) {
  const boxes = resolveTextAreaRegionBoxes(area, data);
  return boxes.length === 1 ? boxes[0] : mergeNormBoxes(boxes);
}

function focusNormBoxOnMap(normBox) {
  const size = getParseLogicalSize();
  const px = normBoxToPixel(normBox, size?.width, size?.height);
  if (px) focusBboxOnMap(px);
}

function focusNormBoxOnPreview(normBox) {
  const size = getPreviewLogicalSize();
  const px = normBoxToPixel(normBox, size?.width, size?.height);
  if (px) focusBboxOnPreview(px);
}

function focusNormBoxesOnPreview(normBoxes) {
  const boxes = (normBoxes || []).filter((b) => b && b.length === 4);
  if (!boxes.length) return;
  const merged = mergeNormBoxes(boxes);
  if (merged) focusNormBoxOnPreview(merged);
}

function resolveReportTextAreaBoxes(area, boxFromIssue, boxRegionsFromIssue) {
  const fromRegions = normalizeRegionBoxes(boxRegionsFromIssue);
  if (fromRegions.length) return fromRegions;
  if (boxFromIssue && boxFromIssue.length === 4) return [boxFromIssue];
  return resolveTextAreaRegionBoxes(area, state.previewParseData);
}

function resolveReportTextAreaBox(area, boxFromIssue) {
  const boxes = resolveReportTextAreaBoxes(area, boxFromIssue, null);
  return boxes.length === 1 ? boxes[0] : mergeNormBoxes(boxes);
}

function getJobAnnotationMap(job) {
  const map = new Map();
  (job?.drawing?.annotations || []).forEach((a) => {
    if (a.annotation_id) map.set(a.annotation_id, a);
  });
  return map;
}

function getJobAnnotationIds(job) {
  return new Set(getJobAnnotationMap(job).keys());
}

function screenToPreviewImageCoords(clientX, clientY) {
  return viewerScreenToLogical(state.previewPanZoom, $("preview-panzoom-viewport"), clientX, clientY);
}

function hitTestReportAnnotation(imageX, imageY) {
  const anns = state.previewJob?.drawing?.annotations || [];
  for (let i = anns.length - 1; i >= 0; i -= 1) {
    const a = anns[i];
    const [x1, y1, x2, y2] = a.bbox || [];
    if (x2 == null) continue;
    if (imageX >= x1 && imageX <= x2 && imageY >= y1 && imageY <= y2) return a.annotation_id;
  }
  return null;
}

function updateAnnotationRowHighlight(annotationId, { scroll = true } = {}) {
  document.querySelectorAll("#parse-sub-panels [data-annotation-id], #parse-bubble-list [data-annotation-id]").forEach((el) => {
    el.classList.toggle("ann-row-active", el.dataset.annotationId === annotationId);
  });
  if (annotationId && scroll) {
    const scope = isBubbleResultView() ? "#parse-bubble-list" : "#parse-sub-panels";
    const row = document.querySelector(`${scope} [data-annotation-id="${CSS.escape(annotationId)}"]`);
    row?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}

function updateTextAreaRowHighlight({ scroll = true } = {}) {
  const sel = state.selectedTextItem;
  document.querySelectorAll("#parse-sub-panels tr.parse-text-row").forEach((el) => {
    const active = sel && el.dataset.textArea === sel.area && el.dataset.textIndex === String(sel.index);
    el.classList.toggle("parse-text-row-active", active);
  });
  document.querySelectorAll("#parse-sub-panels .parse-tech-list li").forEach((el) => {
    const active = sel && el.dataset.textArea === sel.area && el.dataset.textIndex === String(sel.index);
    el.classList.toggle("parse-text-row-active", active);
  });
  if (sel && scroll) {
    const row = document.querySelector(
      `#parse-sub-panels [data-text-area="${CSS.escape(sel.area)}"][data-text-index="${sel.index}"]`,
    );
    row?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}

function selectTextAreaItem(area, index, { focus = false } = {}) {
  state.selectedTextItem = { area, index };
  state.selectedAnnotationId = null;
  updateTextAreaRowHighlight();
  updateAnnotationRowHighlight(null);
  drawParseBboxes();
  if (focus) {
    const box = resolveTextItemBox(area, index);
    if (box) focusNormBoxOnMap(box);
  }
}

function selectAnnotation(annotationId, { focus = false } = {}) {
  state.selectedAnnotationId = annotationId || null;
  state.selectedTextItem = null;
  updateAnnotationRowHighlight(state.selectedAnnotationId);
  updateTextAreaRowHighlight();
  drawParseBboxes();
  if (focus && annotationId) {
    const item = state.parseData?.annotations?.items?.find((a) => a.annotation_id === annotationId);
    if (item?.bbox?.length >= 4) focusBboxOnMap(item.bbox);
  }
}

function updateAnnotationCanvasMode() {
  const viewport = $("panzoom-viewport");
  const bubble = isBubbleResultView();
  const tab = document.querySelector("#parse-sub-tabs .sub-tab.active")?.dataset.parseTab || "";
  const active = bubble || tab === "annotations";
  const textTab = !bubble && TEXT_AREA_TABS.has(tab);
  viewport?.classList.toggle("ann-mode", active);
  $("ann-focus-zoom-wrap")?.classList.toggle("hidden", !active && !textTab);
  if (!active && !textTab) {
    state.selectedAnnotationId = null;
    state.selectedTextItem = null;
  } else if (active) {
    state.selectedTextItem = null;
  } else if (textTab) {
    state.selectedAnnotationId = null;
  }
}

function linkifyAnnotationIds(text, knownIds) {
  if (!text) return "";
  const escaped = escapeHtml(text);
  return escaped.replace(/\b(ann_\d+)\b/g, (match) => {
    if (knownIds?.size && !knownIds.has(match)) return match;
    return `<button type="button" class="ann-id-link" data-ann-id="${match}">${match}</button>`;
  });
}

function formatIssueAnnotationLabel(issue) {
  if (issue.annotation_id) {
    return `<button type="button" class="ann-id-link" data-ann-id="${escapeHtml(issue.annotation_id)}">${escapeHtml(issue.annotation_id)}</button>`;
  }
  return escapeHtml(issue.field_name || "");
}

function selectReportAnnotation(annotationId, { focus = true } = {}) {
  state.selectedReportAnnotationId = annotationId || null;
  state.selectedReportTextItem = null;
  document.querySelectorAll("#report-results .ann-id-link").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.annId === annotationId);
  });
  document.querySelectorAll("#report-results .text-field-link").forEach((btn) => {
    btn.classList.remove("active");
  });
  if (focus && annotationId) {
    const ann = getJobAnnotationMap(state.previewJob).get(annotationId);
    if (ann?.bbox?.length >= 4) {
      focusBboxOnPreview(ann.bbox);
      return;
    }
  }
  drawReportBboxes();
}

function selectReportTextArea(area, { boxPageNorm = null, boxRegions = null, focus = true } = {}) {
  state.selectedReportAnnotationId = null;
  state.selectedReportTextItem = { area, boxPageNorm, boxRegions };
  document.querySelectorAll("#report-results .ann-id-link").forEach((btn) => {
    btn.classList.remove("active");
  });
  document.querySelectorAll("#report-results .text-field-link").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.textArea === area);
  });
  const boxes = resolveReportTextAreaBoxes(area, boxPageNorm, boxRegions);
  if (focus && boxes.length) focusNormBoxesOnPreview(boxes);
  drawReportBboxes();
}

function ruleTypeLabel(ruleType, rule) {
  if (rule && ruleCategoryOf(rule) === "structured") {
    const area = rule.review_area || "";
    if (area && area !== "drawing_area") return UI.textRuleType;
    return UI.annotationRuleType;
  }
  return ruleType === "TEXT_AREA" ? UI.textRuleType : UI.annotationRuleType;
}

function structuredDimensionTypeIds(rule) {
  const ids = [];
  for (const c of rule.conditions || []) {
    const raw = c?.dimensionType;
    const id = typeof raw === "string" ? raw : (raw?.id || "");
    if (id && !ids.includes(id)) ids.push(id);
  }
  // 仅绘图区规则才把 target_area_or_class 当作尺寸类型 id；
  // 文本区结构化规则的 target 是 title_block 等区域 id，不能当 dimensionType。
  const area = rule.review_area || "";
  const isDrawing =
    area === "drawing_area" ||
    rule.rule_type === "KNOWN_ANNOTATION" ||
    (!area && rule.rule_type !== "TEXT_AREA");
  if (!isDrawing) return ids;

  const t = String(rule.target_area_or_class || "").trim();
  if (!ids.length && t && t !== "drawing_area" && !t.includes(",")) {
    ids.push(t);
  } else if (!ids.length && t.includes(",")) {
    t.split(",").map((x) => x.trim()).filter(Boolean).forEach((id) => {
      if (!ids.includes(id)) ids.push(id);
    });
  }
  return ids;
}

function dimensionTypeLabelById(typeId) {
  if (!typeId) return "";
  const fromSchema = (state.ruleEditorSchema?.dimensionTypes || []).find((t) => t.id === typeId);
  if (fromSchema?.label_zh) return fromSchema.label_zh;
  const attr = annotationAttributeOptions().find((x) => x.id === typeId);
  if (attr?.label) return attr.label;
  const legacy = legacyAliasLabel(typeId);
  if (legacy) return legacy;
  return typeId;
}

/** 从 rule-editor schema 按 id/value 查参数中文名（子类型 enum_value、审核项等）。 */
function schemaParamLabelZh(token, dimensionTypeId) {
  const t = String(token || "").trim();
  if (!t) return "";

  function labelOf(p) {
    if (!p || typeof p !== "object") return "";
    if (p.id !== t && p.value !== t) return "";
    return String(p.label_zh || p.label || "").trim();
  }

  function searchParams(params) {
    for (const p of params || []) {
      const direct = labelOf(p);
      if (direct) return direct;
      for (const c of p.children || []) {
        const child = labelOf(c);
        if (child) return child;
      }
    }
    return "";
  }

  const types = state.ruleEditorSchema?.dimensionTypes || [];
  if (dimensionTypeId) {
    const dt = types.find((x) => x.id === dimensionTypeId);
    const hit = searchParams(dt?.parameters);
    if (hit) return hit;
  }
  for (const dt of types) {
    const hit = searchParams(dt.parameters);
    if (hit) return hit;
  }
  return "";
}

function structuredTargetLabel(rule) {
  const ids = structuredDimensionTypeIds(rule);
  if (ids.length) return ids.map(dimensionTypeLabelById).join("、");
  const area = rule.review_area || "";
  if (area && area !== "drawing_area") {
    return REVIEW_AREA_LABELS[area] || textAreaFilterLabel(area) || area;
  }
  return UI.drawingAreaLabel;
}

function resultTargetDisplayLabel(r) {
  const rule = state.rules.find((x) => x.rule_id === r.rule_id);
  if (rule && ruleCategoryOf(rule) === "structured") {
    return structuredTargetLabel(rule);
  }
  const target = String(r.target || "").trim();
  if (!target) return "—";
  if (r.rule_type === "TEXT_AREA" || REVIEW_AREA_LABELS[target]) {
    return REVIEW_AREA_LABELS[target] || textAreaFilterLabel(target) || target;
  }
  if (target.includes(",")) {
    return target.split(",").map((x) => dimensionTypeLabelById(x.trim())).filter(Boolean).join("、");
  }
  return dimensionTypeLabelById(target) || target;
}

function textAreaFilterLabel(areaId) {
  const area = state.meta.text_areas.find((x) => x.id === areaId);
  if (!area) return areaId;
  return area.id === "technical_requirements" ? "技术要求区域" : area.label;
}

function ruleFilterLabelFor(filter) {
  const f = filter || "all";
  if (f === "all") return "";
  if (f === "TEXT_AREA") return UI.textRuleType;
  if (f === "KNOWN_ANNOTATION") return UI.annotationRuleType;
  const sep = f.indexOf(":");
  if (sep < 0) return ruleTypeLabel(f);
  const type = f.slice(0, sep);
  const target = f.slice(sep + 1);
  if (type === "TEXT_AREA") return textAreaFilterLabel(target);
  return targetDisplayLabel({ rule_type: type, target_area_or_class: target });
}

function ruleFilterLabel() {
  return ruleFilterLabelFor(state.ruleFilter);
}

const LEGACY_COARSE_TARGET_IDS = new Set(["dimension", "gdt", "hole", "roughness"]);

function isLegacyCoarseTarget(targetId) {
  return LEGACY_COARSE_TARGET_IDS.has(targetId);
}

function annotationAttributeOptions() {
  return state.meta.annotation_attributes?.length
    ? state.meta.annotation_attributes
    : state.meta.annotation_targets || [];
}

function legacyAliasLabel(targetId) {
  const alias = (state.meta.legacy_detection_aliases || []).find((x) => x.id === targetId);
  return alias?.label || null;
}

function ensureLegacyTargetOption(sel, targetId) {
  if (!sel || !targetId || [...sel.options].some((o) => o.value === targetId)) return;
  const alias = (state.meta.legacy_detection_aliases || []).find((x) => x.id === targetId);
  if (!alias) return;
  const og = sel.querySelector("optgroup[data-legacy-targets]") || (() => {
    const g = document.createElement("optgroup");
    g.label = "兼容（旧粗类目标）";
    g.dataset.legacyTargets = "1";
    sel.appendChild(g);
    return g;
  })();
  const o = document.createElement("option");
  o.value = alias.id;
  o.textContent = `${alias.label}（旧：${alias.legacy_label}）`;
  og.appendChild(o);
}

function populateTextAreaFilterSelect(sel, filterState) {
  if (!sel) return;
  const prev = filterState?.startsWith("TEXT_AREA:") ? filterState.split(":")[1] : "";
  sel.innerHTML = '<option value="">全部</option>';
  (state.meta.text_areas || []).forEach((a) => {
    const o = document.createElement("option");
    o.value = a.id;
    o.textContent = a.id === "technical_requirements" ? "技术要求区域" : a.label;
    sel.appendChild(o);
  });
  sel.value = prev && [...sel.options].some((o) => o.value === prev) ? prev : "";
}

function populateAnnotationFilterSelect(sel, filterState) {
  if (!sel) return;
  const prev = filterState?.startsWith("KNOWN_ANNOTATION:") ? filterState.split(":")[1] : "";
  sel.innerHTML = '<option value="">全部</option>';
  annotationAttributeOptions().forEach((a) => {
    const o = document.createElement("option");
    o.value = a.id;
    o.textContent = a.label;
    sel.appendChild(o);
  });
  sel.value = prev && [...sel.options].some((o) => o.value === prev) ? prev : "";
}

function populateRuleFilters() {
  populateRuleListTargetFilter();
  populateRuleListExtraFilters();
  syncRuleListAreaFilterUI();
  renderJobRuleCategoryPicker();
}

function populateRuleListExtraFilters() {
  const formatSel = $("rule-list-filter-format");
  if (formatSel) {
    const prev = state.ruleFormatFilter || "all";
    formatSel.innerHTML = '<option value="all">全部</option>';
    FORMAT_OPTIONS.forEach((f) => {
      const o = document.createElement("option");
      o.value = f;
      o.textContent = f;
      formatSel.appendChild(o);
    });
    formatSel.value = prev && [...formatSel.options].some((o) => o.value === prev) ? prev : "all";
  }

  const sourceSel = $("rule-list-filter-source");
  if (sourceSel) {
    const prev = state.ruleSourceFilter || "all";
    sourceSel.innerHTML = '<option value="all">全部</option>';
    RULE_SOURCE_OPTIONS.forEach((s) => {
      const o = document.createElement("option");
      o.value = s.value;
      o.textContent = s.label;
      sourceSel.appendChild(o);
    });
    sourceSel.value = prev && [...sourceSel.options].some((o) => o.value === prev) ? prev : "all";
  }

  const enabledSel = $("rule-list-filter-enabled");
  if (enabledSel) {
    enabledSel.value = state.ruleEnabledFilter || "all";
  }

  const sortSel = $("rule-list-sort");
  if (sortSel) {
    sortSel.value = state.ruleListSort || "default";
  }
}

function setRuleListExtraFilters({ format, enabled, source, sort } = {}) {
  if (format !== undefined) state.ruleFormatFilter = format || "all";
  if (enabled !== undefined) state.ruleEnabledFilter = enabled || "all";
  if (source !== undefined) state.ruleSourceFilter = source || "all";
  if (sort !== undefined) state.ruleListSort = sort || "default";
  renderRules();
}

function populateRuleListTargetFilter() {
  const sel = $("rule-list-filter-target");
  if (!sel) return;
  const prev = state.ruleTargetFilter || "";
  sel.innerHTML = '<option value="">全部</option>';
  annotationAttributeOptions().forEach((a) => {
    const o = document.createElement("option");
    o.value = a.id;
    o.textContent = a.label;
    sel.appendChild(o);
  });
  sel.value = prev && [...sel.options].some((o) => o.value === prev) ? prev : "";
}

function syncRuleListAreaFilterUI() {
  const area = state.ruleAreaFilter || "all";
  const areaSel = $("rule-list-filter-area");
  if (areaSel) areaSel.value = area;
  const targetWrap = $("rule-list-filter-target-wrap");
  const isDrawing = area === "drawing_area";
  targetWrap?.classList.toggle("hidden", !isDrawing);
  if (!isDrawing) {
    state.ruleTargetFilter = "";
    if ($("rule-list-filter-target")) $("rule-list-filter-target").value = "";
  }
}

function setRuleAreaFilter(area) {
  state.ruleAreaFilter = area || "all";
  if (state.ruleAreaFilter !== "drawing_area") state.ruleTargetFilter = "";
  syncRuleListAreaFilterUI();
  renderRules();
}

function ruleSourceLabel(source) {
  return RULE_SOURCE_LABELS[source] || source || "—";
}

function pushUniqueLabel(parts, label) {
  const s = String(label || "").trim();
  if (!s || s === "—" || parts.includes(s)) return;
  parts.push(s);
}

/** 自然语言规则的最底层标注类型（如公差类型「圆度」）。 */
function annotationTypeLeafLabel(rule) {
  const at = rule.annotation_type || rule.annotationType;
  if (!at) return "";
  if (typeof at === "string") return at.trim();
  return String(at.label_zh || at.label || at.value || "").trim();
}

/**
 * 结构化条件里的层级标签：尺寸/目标类型 → 标注子类型 → 审核项。
 * 用于规则中心「审查图纸区域」列显示到最深一层。
 */
function structuredHierarchyLabels(rule) {
  const labels = [];
  for (const c of rule.conditions || []) {
    if (!c || typeof c !== "object") continue;
    const dimRaw = c.dimensionType;
    const dim =
      (typeof dimRaw === "string" ? dimensionTypeLabelById(dimRaw) : "") ||
      dimRaw?.label_zh ||
      dimRaw?.label ||
      dimensionTypeLabelById(dimRaw?.id || dimRaw?.value) ||
      "";
    pushUniqueLabel(labels, dim);
    const anno = c.annotationType;
    pushUniqueLabel(
      labels,
      anno?.label_zh || anno?.label || anno?.value || (typeof anno === "string" ? anno : ""),
    );
    const item = c.auditItem;
    pushUniqueLabel(labels, item?.label_zh || item?.label || item?.id || "");
  }
  if (!labels.length) {
    structuredDimensionTypeIds(rule).forEach((id) => {
      pushUniqueLabel(labels, dimensionTypeLabelById(id));
    });
  }
  return labels;
}

function reviewAreaDisplayForRule(rule) {
  const reviewArea =
    rule.review_area ||
    (rule.rule_type === "KNOWN_ANNOTATION" ? "drawing_area" : rule.target_area_or_class);
  if (reviewArea === "drawing_area" || rule.rule_type === "KNOWN_ANNOTATION") {
    const parts = [REVIEW_AREA_LABELS.drawing_area || "绘图区"];
    if (ruleCategoryOf(rule) === "structured") {
      structuredHierarchyLabels(rule).forEach((l) => pushUniqueLabel(parts, l));
    } else {
      // 目标类型（形位公差）+ 最底层（圆度等 annotation_type）
      pushUniqueLabel(parts, targetDisplayLabel(rule));
      pushUniqueLabel(parts, annotationTypeLeafLabel(rule));
      structuredHierarchyLabels(rule).forEach((l) => pushUniqueLabel(parts, l));
    }
    return parts.join(" · ");
  }
  const areaLabel = REVIEW_AREA_LABELS[reviewArea] || reviewArea || "—";
  // 标题栏 / 附加栏 item：第二层显示审核字段（全部属性或具体 label）
  if (
    (reviewArea === "title_block" || reviewArea === "additional_block") &&
    rule.text_audit_grain === "item"
  ) {
    let prop = String(rule.property || "").trim() || "__all__";
    if (prop.includes(" - ")) {
      const bits = prop.split(" - ");
      prop = (bits[bits.length - 1] || "").trim() || prop;
    }
    const leaf = prop === "__all__" ? "全部属性" : prop;
    return `${areaLabel} · ${leaf}`;
  }
  return areaLabel;
}

function readDrawingFormatsFromForm() {
  const root = $("rule-drawing-formats");
  if (root?._getFormats) return root._getFormats();
  return [];
}

function setDrawingFormatsOnForm(formats) {
  $("rule-drawing-formats")?._setFormats?.(formats);
}

function initFormatTagSelect() {
  const root = $("rule-drawing-formats");
  const box = $("rule-format-box");
  const tagsEl = $("rule-format-tags");
  const menu = $("rule-format-menu");
  const placeholder = $("rule-format-placeholder");
  if (!root || !box || !tagsEl || !menu) return;

  let selected = new Set();

  function renderTags() {
    tagsEl.innerHTML = "";
    const has = selected.size > 0;
    placeholder?.classList.toggle("hidden", has);
    Array.from(selected).forEach((val) => {
      const chip = document.createElement("span");
      chip.className = "tag-select-chip";
      chip.innerHTML = `${escapeHtml(val)}<button type="button" class="tag-select-chip-remove" data-value="${escapeHtml(val)}" aria-label="移除 ${escapeHtml(val)}">×</button>`;
      tagsEl.appendChild(chip);
    });
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.classList.toggle("selected", selected.has(opt.dataset.value));
    });
  }

  function toggleMenu(open) {
    const show = open === undefined ? menu.classList.contains("hidden") : open;
    menu.classList.toggle("hidden", !show);
    box.classList.toggle("open", show);
    box.setAttribute("aria-expanded", show ? "true" : "false");
  }

  box.addEventListener("click", (e) => {
    if (e.target.closest(".tag-select-chip-remove")) return;
    e.stopPropagation();
    toggleMenu();
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      toggleMenu();
    }
    if (e.key === "Escape") toggleMenu(false);
  });

  menu.querySelectorAll(".tag-select-option").forEach((opt) => {
    opt.addEventListener("click", (e) => {
      e.stopPropagation();
      const v = opt.dataset.value;
      if (selected.has(v)) selected.delete(v);
      else selected.add(v);
      renderTags();
    });
  });

  tagsEl.addEventListener("click", (e) => {
    const btn = e.target.closest(".tag-select-chip-remove");
    if (!btn) return;
    e.stopPropagation();
    selected.delete(btn.dataset.value);
    renderTags();
  });

  document.addEventListener("click", (e) => {
    if (!root.contains(e.target)) toggleMenu(false);
  });

  root._getFormats = () => Array.from(selected);
  root._setFormats = (formats) => {
    selected = new Set(Array.isArray(formats) ? formats.filter(Boolean) : []);
    renderTags();
  };

  renderTags();
}

function renderJobPackageMenuOptions(menu) {
  if (!menu) return;
  menu.innerHTML = "";
  (state.rulePackages || []).forEach((pkg) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tag-select-option";
    btn.dataset.value = pkg.package_id;
    btn.textContent = pkg.name;
    menu.appendChild(btn);
  });
}

function initJobPackageTagSelect() {
  const root = $("job-rule-packages");
  const box = $("job-package-box");
  const tagsEl = $("job-package-tags");
  const placeholder = $("job-package-placeholder");
  const menu = $("job-package-menu");
  if (!root || !box || !tagsEl || !menu) return;

  // 新建任务：默认不预选规则包，由用户主动选择
  let selected = new Set();

  function syncMenuOptionState() {
    const hasAllRules = selected.has("all_rules");
    const hasOthers = Array.from(selected).some((v) => v !== "all_rules");
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      const v = opt.dataset.value;
      const isAll = v === "all_rules";
      const disabled = (hasAllRules && !isAll) || (hasOthers && isAll);
      opt.classList.toggle("disabled", disabled);
      opt.setAttribute("aria-disabled", disabled ? "true" : "false");
    });
  }

  function togglePackageSelection(packageId) {
    if (packageId === "all_rules") {
      if (selected.has("all_rules")) {
        selected.delete("all_rules");
      } else {
        selected.clear();
        selected.add("all_rules");
      }
      return;
    }
    if (selected.has("all_rules")) {
      selected.delete("all_rules");
    }
    if (selected.has(packageId)) selected.delete(packageId);
    else selected.add(packageId);
  }

  function renderTags() {
    tagsEl.innerHTML = "";
    const has = selected.size > 0;
    placeholder?.classList.toggle("hidden", has);
    if (placeholder) {
      placeholder.textContent = has ? "点击选择规则包" : "请选择审核规则包";
    }
    Array.from(selected).forEach((val) => {
      const chip = document.createElement("span");
      chip.className = "tag-select-chip";
      chip.innerHTML = `${escapeHtml(packageNameById(val))}<button type="button" class="tag-select-chip-remove" data-value="${escapeHtml(val)}" aria-label="移除">×</button>`;
      tagsEl.appendChild(chip);
    });
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.classList.toggle("selected", selected.has(opt.dataset.value));
    });
    syncMenuOptionState();
  }

  function bindMenuOptions() {
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.replaceWith(opt.cloneNode(true));
    });
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.addEventListener("click", (e) => {
        e.stopPropagation();
        if (opt.classList.contains("disabled")) return;
        togglePackageSelection(opt.dataset.value);
        renderTags();
      });
    });
    syncMenuOptionState();
  }

  function toggleMenu(open) {
    const show = open === undefined ? menu.classList.contains("hidden") : open;
    menu.classList.toggle("hidden", !show);
    box.classList.toggle("open", show);
    box.setAttribute("aria-expanded", show ? "true" : "false");
  }

  box.addEventListener("click", (e) => {
    if (e.target.closest(".tag-select-chip-remove")) return;
    e.stopPropagation();
    toggleMenu();
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      toggleMenu();
    }
    if (e.key === "Escape") toggleMenu(false);
  });

  tagsEl.addEventListener("click", (e) => {
    const btn = e.target.closest(".tag-select-chip-remove");
    if (!btn) return;
    e.stopPropagation();
    selected.delete(btn.dataset.value);
    renderTags();
  });

  document.addEventListener("click", (e) => {
    if (!root.contains(e.target)) toggleMenu(false);
  });

  root._getPackageIds = () => Array.from(selected);
  root._setPackageIds = (ids) => {
    // 空数组 = 不选；不再默认回落到「全部规则」
    selected = new Set(Array.isArray(ids) ? ids.filter(Boolean) : []);
    renderTags();
  };
  root._refreshMenu = () => {
    renderJobPackageMenuOptions(menu);
    bindMenuOptions();
    renderTags();
  };

  renderJobPackageMenuOptions(menu);
  bindMenuOptions();
  renderTags();
}

function readJobPackageIdsFromForm() {
  const root = $("job-rule-packages");
  if (root?._getPackageIds) return root._getPackageIds();
  return [];
}

function defaultRerunPackageIds(job) {
  if (job?.package_ids?.length) return job.package_ids.filter(Boolean);
  const inferred = new Set();
  (job?.rule_ids || []).forEach((rid) => {
    const rule = state.rules.find((r) => r.rule_id === rid);
    rulePackageIds(rule || {}).forEach((pid) => inferred.add(pid));
  });
  const ids = [...inferred];
  return ids.length ? ids : ["all_rules"];
}

function applyRerunPackageDelta(prevIds, nextIds) {
  const prev = new Set(prevIds || []);
  const next = new Set(nextIds || []);
  if (!state.rerunSelectedRuleIds) state.rerunSelectedRuleIds = new Set();
  [...prev].filter((id) => !next.has(id)).forEach((pkgId) => {
    resolveRuleIdsFromPackages([pkgId]).forEach((rid) => state.rerunSelectedRuleIds.delete(rid));
  });
  [...next].filter((id) => !prev.has(id)).forEach((pkgId) => {
    resolveRuleIdsFromPackages([pkgId]).forEach((rid) => state.rerunSelectedRuleIds.add(rid));
  });
  renderRerunRuleList(state.currentJob);
}

function initRerunPackageTagSelect() {
  const root = $("rerun-rule-packages");
  const box = $("rerun-package-box");
  const tagsEl = $("rerun-package-tags");
  const placeholder = $("rerun-package-placeholder");
  const menu = $("rerun-package-menu");
  if (!root || !box || !tagsEl || !menu) return;

  let selected = new Set();

  function syncMenuOptionState() {
    const hasAllRules = selected.has("all_rules");
    const hasOthers = Array.from(selected).some((v) => v !== "all_rules");
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      const v = opt.dataset.value;
      const isAll = v === "all_rules";
      const disabled = (hasAllRules && !isAll) || (hasOthers && isAll);
      opt.classList.toggle("disabled", disabled);
      opt.setAttribute("aria-disabled", disabled ? "true" : "false");
    });
  }

  function togglePackageSelection(packageId) {
    if (packageId === "all_rules") {
      if (selected.has("all_rules")) selected.delete("all_rules");
      else {
        selected.clear();
        selected.add("all_rules");
      }
      return;
    }
    if (selected.has("all_rules")) selected.delete("all_rules");
    if (selected.has(packageId)) selected.delete(packageId);
    else selected.add(packageId);
  }

  function renderTags() {
    tagsEl.innerHTML = "";
    const has = selected.size > 0;
    placeholder?.classList.toggle("hidden", has);
    Array.from(selected).forEach((val) => {
      const chip = document.createElement("span");
      chip.className = "tag-select-chip";
      chip.innerHTML = `${escapeHtml(packageNameById(val))}<button type="button" class="tag-select-chip-remove" data-value="${escapeHtml(val)}" aria-label="移除">×</button>`;
      tagsEl.appendChild(chip);
    });
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.classList.toggle("selected", selected.has(opt.dataset.value));
    });
    syncMenuOptionState();
  }

  function bindMenuOptions() {
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.replaceWith(opt.cloneNode(true));
    });
    menu.querySelectorAll(".tag-select-option").forEach((opt) => {
      opt.addEventListener("click", (e) => {
        e.stopPropagation();
        if (opt.classList.contains("disabled")) return;
        const prev = Array.from(selected);
        togglePackageSelection(opt.dataset.value);
        renderTags();
        applyRerunPackageDelta(prev, Array.from(selected));
      });
    });
    syncMenuOptionState();
  }

  function toggleMenu(open) {
    const show = open === undefined ? menu.classList.contains("hidden") : open;
    menu.classList.toggle("hidden", !show);
    box.classList.toggle("open", show);
    box.setAttribute("aria-expanded", show ? "true" : "false");
  }

  box.addEventListener("click", (e) => {
    if (e.target.closest(".tag-select-chip-remove")) return;
    e.stopPropagation();
    toggleMenu();
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      toggleMenu();
    }
    if (e.key === "Escape") toggleMenu(false);
  });

  tagsEl.addEventListener("click", (e) => {
    const btn = e.target.closest(".tag-select-chip-remove");
    if (!btn) return;
    e.stopPropagation();
    const prev = Array.from(selected);
    selected.delete(btn.dataset.value);
    renderTags();
    applyRerunPackageDelta(prev, Array.from(selected));
  });

  document.addEventListener("click", (e) => {
    if (!root.contains(e.target)) toggleMenu(false);
  });

  root._getPackageIds = () => Array.from(selected);
  root._setPackageIds = (ids) => {
    selected = new Set(Array.isArray(ids) ? ids.filter(Boolean) : []);
    renderTags();
  };
  root._refreshMenu = () => {
    renderJobPackageMenuOptions(menu);
    bindMenuOptions();
    renderTags();
  };

  renderJobPackageMenuOptions(menu);
  bindMenuOptions();
  renderTags();
}

function resolveRuleIdsFromPackages(packageIds) {
  const rules = enabledRules();
  const idSet = new Set();
  (packageIds || []).forEach((pkgId) => {
    if (pkgId === "all_rules") {
      rules.forEach((r) => idSet.add(r.rule_id));
    } else {
      rules.filter((r) => ruleInPackage(r, pkgId)).forEach((r) => idSet.add(r.rule_id));
    }
  });
  return [...idSet].sort();
}

function syncJobStartButton() {
  const btn = $("btn-start-audit");
  if (!btn) return;
  btn.disabled = !state.stagedUpload;
}

function clearJobFileInputs() {
  ["drawing-file-single", "drawing-files", "drawing-folder"].forEach((id) => {
    const el = $(id);
    if (el) el.value = "";
  });
}

function readDirectoryEntries(reader) {
  return new Promise((resolve, reject) => {
    reader.readEntries(resolve, reject);
  });
}

async function walkFileSystemEntry(entry, pathPrefix = "") {
  const files = [];
  if (!entry) return files;
  if (entry.isFile) {
    const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
    const rel = pathPrefix ? `${pathPrefix}${file.name}` : file.name;
    try {
      Object.defineProperty(file, "webkitRelativePath", { value: rel, configurable: true });
    } catch (_) {
      file.webkitRelativePath = rel;
    }
    files.push(file);
    return files;
  }
  if (!entry.isDirectory) return files;
  const reader = entry.createReader();
  let batch = [];
  do {
    batch = await readDirectoryEntries(reader);
    for (const child of batch) {
      const childPrefix = pathPrefix ? `${pathPrefix}${entry.name}/` : `${entry.name}/`;
      files.push(...await walkFileSystemEntry(child, childPrefix));
    }
  } while (batch.length > 0);
  return files;
}

async function collectDroppedFiles(dataTransfer) {
  const fallback = Array.from(dataTransfer?.files || []);
  const items = dataTransfer?.items;
  if (!items?.length) return fallback;

  // DataTransferItemList 在第一次 await 后会失效，必须先同步取出全部 entry
  const entries = [];
  const plainFiles = [];
  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    if (item.kind !== "file") continue;
    const entry = typeof item.webkitGetAsEntry === "function" ? item.webkitGetAsEntry() : null;
    if (entry) entries.push(entry);
    else {
      const file = item.getAsFile();
      if (file) plainFiles.push(file);
    }
  }

  const files = [];
  for (const entry of entries) {
    files.push(...await walkFileSystemEntry(entry));
  }
  if (files.length) return files;
  if (plainFiles.length) return plainFiles;
  return fallback;
}

function setupJobUpload() {
  const dropzone = $("job-upload-dropzone");
  const singleInput = $("drawing-file-single");
  const filesInput = $("drawing-files");
  const folderInput = $("drawing-folder");
  const pickBtn = $("btn-job-pick-files");
  const pickMenu = $("job-upload-pick-menu");
  const pickWrap = $("job-upload-pick-wrap");
  if (!dropzone || !filesInput) return;

  function togglePickMenu(open) {
    if (!pickMenu) return;
    const show = open === undefined ? pickMenu.classList.contains("hidden") : open;
    pickMenu.classList.toggle("hidden", !show);
  }

  async function handleFiles(fileList, { single = false } = {}) {
    let files = Array.from(fileList || []);
    if (single) files = files.slice(0, 1);
    clearJobFileInputs();
    await onFilesSelected(files);
    syncJobStartButton();
  }

  [singleInput, filesInput, folderInput].forEach((el) => {
    el?.addEventListener("click", (e) => e.stopPropagation());
  });

  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag-over");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("drag-over"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag-over");
    collectDroppedFiles(e.dataTransfer)
      .then((files) => {
        if (files.length) return handleFiles(files);
        return null;
      })
      .catch((err) => alert(err.message));
  });
  dropzone.addEventListener("click", (e) => {
    if (e.target.closest("#btn-job-pick-files, #job-upload-pick-menu, .upload-pick-option, #drawing-file-single, #drawing-files, #drawing-folder")) return;
    filesInput.click();
  });

  pickBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    togglePickMenu();
  });

  pickMenu?.querySelectorAll("[data-pick-mode]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      togglePickMenu(false);
      const mode = btn.dataset.pickMode;
      if (mode === "single") singleInput?.click();
      else if (mode === "folder") folderInput?.click();
      else filesInput.click();
    });
  });

  document.addEventListener("click", (e) => {
    if (!pickWrap?.contains(e.target)) togglePickMenu(false);
  });

  singleInput?.addEventListener("change", (e) => {
    if (!e.target.files?.length) return;
    handleFiles(e.target.files, { single: true }).catch((err) => alert(err.message));
  });
  filesInput.addEventListener("change", (e) => {
    if (!e.target.files?.length) return;
    handleFiles(e.target.files).catch((err) => alert(err.message));
  });
  folderInput?.addEventListener("change", (e) => {
    if (!e.target.files?.length) return;
    handleFiles(e.target.files).catch((err) => alert(err.message));
  });

  $("prt-model-append-input")?.addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    appendPrtModelFile(file).catch((err) => alert(err.message));
  });
}

function getRulesTableColumnOrder() {
  const defaultOrder = RULES_TABLE_COLUMNS.map((c) => c.id);
  try {
    const raw = localStorage.getItem(RULES_TABLE_COL_ORDER_KEY);
    if (!raw) return defaultOrder;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return defaultOrder;
    const valid = new Set(defaultOrder);
    const order = parsed.filter((id) => valid.has(id));
    // 新列按默认相对位置插入（避免永远甩在末尾）
    defaultOrder.forEach((id, idx) => {
      if (order.includes(id)) return;
      let insertAt = order.length;
      for (let i = idx - 1; i >= 0; i -= 1) {
        const at = order.indexOf(defaultOrder[i]);
        if (at >= 0) {
          insertAt = at + 1;
          break;
        }
      }
      order.splice(insertAt, 0, id);
    });
    return order.length === defaultOrder.length ? order : defaultOrder;
  } catch (_) {
    return defaultOrder;
  }
}

function saveRulesTableColumnOrder(order) {
  localStorage.setItem(RULES_TABLE_COL_ORDER_KEY, JSON.stringify(order));
}

function getOrderedRulesColumns() {
  const byId = Object.fromEntries(RULES_TABLE_COLUMNS.map((c) => [c.id, c]));
  return getRulesTableColumnOrder().map((id) => byId[id]).filter(Boolean);
}

function getVisibleRulesColumns() {
  return getOrderedRulesColumns();
}

function renderRulesTableHead() {
  const row = $("rules-table-head-row");
  if (!row) return;
  row.innerHTML = "";
  getVisibleRulesColumns().forEach((col) => {
    const th = document.createElement("th");
    th.className = col.className;
    th.dataset.colId = col.id;
    if (col.width) th.style.width = col.width;
    if (col.draggable !== false) {
      th.draggable = true;
      th.innerHTML = `<span class="th-label">${escapeHtml(col.label)}<span class="th-drag-hint" title="拖拽调整列顺序">⋮⋮</span></span>`;
    } else {
      th.textContent = col.label;
    }
    row.appendChild(th);
  });
  enableTableColumnResize($("rules-table"), { force: true });
}

let rulesTableDragColId = null;

function initRulesTableColumnDrag() {
  const table = $("rules-table");
  if (!table || table.dataset.colDragInit) return;
  table.dataset.colDragInit = "1";
  const thead = table.querySelector("thead");
  if (!thead) return;

  thead.addEventListener("dragstart", (e) => {
    if (e.target.closest(".col-resize-grip")) {
      e.preventDefault();
      return;
    }
    const th = e.target.closest("th[draggable='true']");
    if (!th) return;
    rulesTableDragColId = th.dataset.colId;
    th.classList.add("th-dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", rulesTableDragColId);
  });

  thead.addEventListener("dragend", () => {
    thead.querySelectorAll(".th-dragging, .col-drag-over").forEach((el) => {
      el.classList.remove("th-dragging", "col-drag-over");
    });
    rulesTableDragColId = null;
  });

  thead.addEventListener("dragover", (e) => {
    const th = e.target.closest("th[draggable='true']");
    if (!th || th.dataset.colId === rulesTableDragColId) return;
    e.preventDefault();
    thead.querySelectorAll(".col-drag-over").forEach((el) => el.classList.remove("col-drag-over"));
    th.classList.add("col-drag-over");
  });

  thead.addEventListener("dragleave", (e) => {
    const th = e.target.closest("th");
    if (th) th.classList.remove("col-drag-over");
  });

  thead.addEventListener("drop", (e) => {
    e.preventDefault();
    const targetTh = e.target.closest("th[draggable='true']");
    if (!targetTh || !rulesTableDragColId) return;
    const targetId = targetTh.dataset.colId;
    if (targetId === rulesTableDragColId) return;
    const order = getRulesTableColumnOrder();
    const from = order.indexOf(rulesTableDragColId);
    const to = order.indexOf(targetId);
    if (from < 0 || to < 0) return;
    order.splice(from, 1);
    order.splice(to, 0, rulesTableDragColId);
    saveRulesTableColumnOrder(order);
    thead.querySelectorAll(".col-drag-over, .th-dragging").forEach((el) => {
      el.classList.remove("col-drag-over", "th-dragging");
    });
    renderRulesTableHead();
    renderRules();
  });
}

function ruleExamplesCellHtml(r) {
  // 仅自然语言绘图区有 few-shot；结构化 / 文本显示 —
  if (ruleCategoryOf(r) === "structured" || r.rule_type !== "KNOWN_ANNOTATION") {
    return `<td class="col-examples"><span class="muted sm">—</span></td>`;
  }
  const pos = (r.few_shot_examples?.positive || []).filter((x) => x && x.img_path).slice(0, 5);
  const neg = (r.few_shot_examples?.negative || []).filter((x) => x && x.img_path).slice(0, 5);
  if (!pos.length && !neg.length) {
    return `<td class="col-examples"><span class="muted sm">暂无</span></td>`;
  }
  const row = (items, label, kind) => {
    if (!items.length) return "";
    const imgs = items.map((ex) => {
      const cap = escapeHtml(ex.description || label);
      return `<img class="rule-list-ex-thumb" src="${fileServeUrl(ex.img_path)}" alt="${escapeHtml(label)}" title="${cap}" loading="lazy" />`;
    }).join("");
    return `<div class="rule-ex-row"><span class="rule-ex-label ${kind}">${label}</span>${imgs}</div>`;
  };
  return `<td class="col-examples"><div class="rule-ex-stack">${row(pos, "正", "pos")}${row(neg, "反", "neg")}</div></td>`;
}

function ruleCategoryOf(rule) {
  const cat = String(rule?.rule_category || "").trim();
  if (cat === "structured" || cat === "editor") return "structured";
  return "natural_language";
}

function ruleCategoryLabel(cat) {
  return cat === "structured" ? "结构化" : "自然语言";
}

function supportsStructuredEntry(areaId) {
  return areaId && areaId !== "technical_requirements";
}
window.supportsStructuredEntry = supportsStructuredEntry;

/** 解析回填前挂载 DI 结构化编辑器（供 NlRuleEntry.applyStructuredFill 调用） */
window.prepareDiStructuredEditors = function prepareDiStructuredEditors(card, reviewArea) {
  const area = reviewArea || card?.querySelector(".sel-review-area")?.value || "";
  if (!card || !area) return;
  if ($("rule-review-area") && area) $("rule-review-area").value = area;
  card.querySelector(".rule-structured-body")?.classList.remove("hidden");
  if (isTextStructuredArea(area) && window.TextRuleEditor) {
    card.querySelector(".rule-drawing-body")?.classList.add("hidden");
    window.TextRuleEditor.syncCardVisibility(card);
  } else if (area === "drawing_area" && window.RuleEditorApi?.ensureDrawingRuleBody) {
    card.querySelector(".rule-text-body")?.classList.add("hidden");
    $("rule-drawing-editor-host")?.classList.remove("hidden");
    window.RuleEditorApi.ensureDrawingRuleBody(card);
    window.RuleEditorApi.refreshTargetTypeField?.(card);
    window.FitToleranceRuleEditor?.bindTargetTypeListener?.(card);
    window.FitToleranceRuleEditor?.syncCardVisibility?.(card);
    card.querySelector(".rule-drawing-body")?.classList.remove("hidden");
  }
};

function enhanceDiRuleFormCard() {
  const card = ensureRuleFormCardAliases();
  if (!card || !window.NlRuleEntry?.enhanceRuleCard) return card;
  const entryMode =
    (state.ruleEntryMode || "natural_language") === "structured" ? "structured" : "nl";
  window.NlRuleEntry.enhanceRuleCard(card, { entryMode });
  window.NlRuleEntry.initModal?.();
  if (entryMode === "nl") {
    window.NlRuleEntry.resetNlFlowForForm?.(card, { keepPrompt: true });
  }
  return card;
}

function ruleLogicSummary(rule) {
  if (ruleCategoryOf(rule) === "structured") {
    const conds = rule.conditions || [];
    if (!conds.length) return "（无条件）";
    const parts = conds.map((c) => {
      if (c.natural_language) return String(c.natural_language);
      if (c.condition_kind || c.rule_category_group) {
        return window.TextRuleEditor?.formatNaturalLanguage?.(
          rule.review_area || "",
          c,
        ) || c.condition_kind || "文本结构化条件";
      }
      if (c.area === "drawing_area" || c.dimensionType) {
        if (c.condition_kind === "fit_tolerance" && c.natural_language) {
          return String(c.natural_language);
        }
        const dim = c.dimensionType?.label_zh || c.dimensionType?.id || c.dimensionType || "";
        const item = c.auditItem?.label_zh || c.auditItem?.id || "";
        const op = c.operator?.label_zh || c.operator?.id || c.operator || "";
        return [dim, item, op].filter(Boolean).join(" · ") || "绘图区条件";
      }
      const area = REVIEW_AREA_OPTIONS.find((x) => x.value === c.area)?.label || c.area || "";
      const prop = c.property || "";
      const op = c.operator || "";
      const val = c.value || "";
      return [area, prop, op, val].filter(Boolean).join(" ");
    });
    return parts.filter(Boolean).join("； ") || "结构化条件";
  }
  return rule.audit_prompt || "";
}

function ruleTableCellHtml(colId, r, checked) {
  switch (colId) {
    case "check":
      return `<td class="col-check"><input type="checkbox" data-rule-check="${escapeHtml(r.rule_id)}" ${checked} /></td>`;
    case "name":
      return `<td class="col-name"><strong>${escapeHtml(r.name)}</strong></td>`;
    case "category": {
      const cat = ruleCategoryOf(r);
      const cls = cat === "structured" ? "category-structured" : "category-nl";
      return `<td class="col-category"><span class="badge sm ${cls}">${escapeHtml(ruleCategoryLabel(cat))}</span></td>`;
    }
    case "formats": {
      const formats = (r.drawing_formats || ["PDF"])
        .map((f) => `<span class="tag-chip">${escapeHtml(f)}</span>`)
        .join("");
      return `<td class="col-formats"><div class="tag-chip-row">${formats}</div></td>`;
    }
    case "area": {
      const areaText = reviewAreaDisplayForRule(r);
      return `<td class="col-area" title="${escapeHtml(areaText)}">${escapeHtml(areaText)}</td>`;
    }
    case "source":
      if ((r.rule_source || "") === "standard_management") {
        return ruleStdSourceCellHtml(r);
      }
      return `<td class="col-source">${escapeHtml(ruleSourceLabel(r.rule_source))}</td>`;
    case "package_source":
      return rulePackageBadgesCellHtml(r);
    case "logic": {
      const prompt = ruleLogicSummary(r);
      return `<td class="col-logic" title="${escapeHtml(prompt)}"><span class="logic-text">${escapeHtml(prompt || "—")}</span></td>`;
    }
    case "examples":
      return ruleExamplesCellHtml(r);
    case "enabled":
      return `<td class="col-enabled">
        <label class="switch">
          <input type="checkbox" data-rule-enabled="${escapeHtml(r.rule_id)}" ${r.enabled !== false ? "checked" : ""} />
          <span class="switch-slider"></span>
        </label>
      </td>`;
    default:
      return "";
  }
}

function openRuleFormModal() {
  $("rule-form-modal")?.classList.remove("hidden");
}

function closeRuleFormModal() {
  $("rule-form-modal")?.classList.add("hidden");
}

function scrollToRuleForm() {
  // 兼容旧调用：改为打开弹窗
  openRuleFormModal();
}

function updateRulesTableHeader() {
  const title = $("rules-package-title");
  const count = $("rules-package-count");
  if (title) title.textContent = packageNameById(state.selectedPackageId || "all_rules");
  if (count) {
    const n = getFilteredRules().length;
    count.textContent = `${n} 条`;
  }
}

function clearRuleSelection() {
  state.selectedRuleIds.clear();
}

function selectRulePackage(packageId) {
  const next = String(packageId || "all_rules").trim() || "all_rules";
  if (next !== state.selectedPackageId) {
    clearRuleSelection();
  }
  state.selectedPackageId = next;
  renderRulePackages();
  renderRules();
}

function updateRuleActionButtons() {
  const n = state.selectedRuleIds.size;
  $("btn-rule-copy")?.toggleAttribute("disabled", n === 0);
  $("btn-rule-edit")?.toggleAttribute("disabled", n !== 1);
  $("btn-rule-delete")?.toggleAttribute("disabled", n === 0);
  $("btn-rule-move")?.toggleAttribute("disabled", n === 0);
  const inPkg = (state.selectedPackageId || "all_rules") !== "all_rules";
  $("btn-rule-add-existing")?.classList.toggle("hidden", !inPkg);
  $("btn-rule-remove")?.classList.toggle("hidden", !inPkg);
  $("btn-rule-remove")?.toggleAttribute("disabled", n === 0);
}

function syncFilterSelects(filter, { textSel, annSel, allBtnSelector }) {
  document.querySelectorAll(allBtnSelector).forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.ruleFilter === filter || btn.dataset.jobRuleFilter === filter);
  });
  if (textSel) {
    if (filter.startsWith("TEXT_AREA:")) {
      textSel.value = filter.split(":")[1] || "";
    } else {
      textSel.value = "";
    }
    textSel.classList.toggle("active", filter === "TEXT_AREA" || filter.startsWith("TEXT_AREA:"));
  }
  if (annSel) {
    if (filter.startsWith("KNOWN_ANNOTATION:")) {
      annSel.value = filter.split(":")[1] || "";
    } else {
      annSel.value = "";
    }
    annSel.classList.toggle("active", filter === "KNOWN_ANNOTATION" || filter.startsWith("KNOWN_ANNOTATION:"));
  }
}

function syncRuleFilterUI() {
  syncFilterSelects(state.ruleFilter, {
    textSel: $("rule-filter-text-area"),
    annSel: $("rule-filter-annotation-target"),
    allBtnSelector: "[data-rule-filter]",
  });
}

function setRuleFilter(filter) {
  state.ruleFilter = filter || "all";
  syncRuleFilterUI();
  renderRules();
}

function populateRerunTargetFilter() {
  const sel = $("rerun-filter-target");
  if (!sel) return;
  const prev = sel.value;
  sel.innerHTML = '<option value="">全部</option>';
  annotationAttributeOptions().forEach((a) => {
    const o = document.createElement("option");
    o.value = a.id;
    o.textContent = a.label;
    sel.appendChild(o);
  });
  sel.value = prev && [...sel.options].some((o) => o.value === prev) ? prev : "";
}

function syncRerunFilterUI() {
  const area = $("rerun-filter-area")?.value || "all";
  const wrap = $("rerun-filter-target-wrap");
  const isDrawing = area === "drawing_area";
  wrap?.classList.toggle("hidden", !isDrawing);
  if (!isDrawing && $("rerun-filter-target")) $("rerun-filter-target").value = "";
}

function populateRerunPackageFilter() {
  $("rerun-rule-packages")?._refreshMenu?.();
}

function getRerunFilteredRules() {
  const pkgIds = $("rerun-rule-packages")?._getPackageIds?.() || [];
  const area = $("rerun-filter-area")?.value || "all";
  const target = $("rerun-filter-target")?.value || "";
  let rules = enabledRules();

  if (!pkgIds.length) {
    rules = [];
  } else if (!pkgIds.includes("all_rules")) {
    const allowed = new Set(resolveRuleIdsFromPackages(pkgIds));
    rules = rules.filter((r) => allowed.has(r.rule_id));
  }

  if (area === "drawing_area") {
    rules = rules.filter((r) => r.rule_type === "KNOWN_ANNOTATION");
    if (target) rules = rules.filter((r) => ruleMatchesTargetFilter(r, "KNOWN_ANNOTATION", target));
  } else if (area !== "all") {
    rules = rules.filter((r) => r.rule_type === "TEXT_AREA" && r.target_area_or_class === area);
  }
  return rules;
}

function getRerunRuleIds() {
  return getRerunFilteredRules().map((r) => r.rule_id);
}

function getRerunSelectedRuleIds() {
  if (!state.rerunSelectedRuleIds) state.rerunSelectedRuleIds = new Set();
  return [...state.rerunSelectedRuleIds];
}

function syncRerunSelectedFromCheckboxes() {
  if (!state.rerunSelectedRuleIds) state.rerunSelectedRuleIds = new Set();
  const visible = new Set(getRerunFilteredRules().map((r) => r.rule_id));
  $("rerun-rule-checkboxes")?.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
    if (!visible.has(cb.value)) return;
    if (cb.checked) state.rerunSelectedRuleIds.add(cb.value);
    else state.rerunSelectedRuleIds.delete(cb.value);
  });
}

function renderRerunRuleList(job) {
  if (!state.rerunSelectedRuleIds) {
    state.rerunSelectedRuleIds = new Set(job?.rule_ids || []);
  }
  renderRuleCheckboxList("rerun-rule-checkboxes", {
    selectedIds: getRerunSelectedRuleIds(),
    defaultAll: false,
  });
  syncRuleSelectAllCheckbox("rerun-rule-checkboxes", "rerun-rule-select-all");
  updateRerunRuleHint(job);
}

function updateRerunRuleHint(job) {
  const hint = $("rerun-rule-hint");
  if (!hint) return [];
  const total = getRerunFilteredRules().length;
  const selected = getRerunSelectedRuleIds();
  const visibleChecked = getRerunFilteredRules().filter((r) => state.rerunSelectedRuleIds.has(r.rule_id)).length;
  hint.textContent = total
    ? `当前列表已选 ${visibleChecked} / ${total} 条；本次将审核 ${selected.length} 条（未勾选的规则会从报告中删除）`
    : "当前筛选条件下无可用规则";
  return selected;
}

function populateRerunRuleFilters() {
  populateRerunTargetFilter();
  syncRerunFilterUI();
}

function setRerunRuleFilter(filter) {
  state.rerunRuleFilter = filter || "all";
  populateRerunRuleFilters();
  renderRerunRuleList(state.currentJob);
}

function enabledRules() {
  return state.rules.filter((r) => r.enabled !== false);
}

function rulesForCategoryKey(catKey) {
  const rules = enabledRules();
  if (catKey === "TEXT_AREA") return rules.filter((r) => r.rule_type === "TEXT_AREA");
  if (catKey === "KNOWN_ANNOTATION") return rules.filter((r) => r.rule_type === "KNOWN_ANNOTATION");
  const sep = catKey.indexOf(":");
  if (sep >= 0) {
    const type = catKey.slice(0, sep);
    const target = catKey.slice(sep + 1);
    return rules.filter((r) => ruleMatchesTargetFilter(r, type, target));
  }
  return rules;
}

function getJobVisibleCategoryKeys() {
  const picker = $("job-rule-category-picker");
  if (!picker) return [];
  return Array.from(picker.querySelectorAll('input[type="checkbox"][data-cat-key]'))
    .filter((cb) => cb.checked || cb.indeterminate)
    .map((cb) => cb.dataset.catKey);
}

function setJobRulesCheckedForCategory(catKey, checked) {
  if (!state.jobSelectedRuleIds) state.jobSelectedRuleIds = new Set();
  rulesForCategoryKey(catKey).forEach((r) => {
    if (checked) state.jobSelectedRuleIds.add(r.rule_id);
    else state.jobSelectedRuleIds.delete(r.rule_id);
  });
}

function syncJobCategoryCheckboxes() {
  const picker = $("job-rule-category-picker");
  if (!picker) return;
  if (!state.jobSelectedRuleIds) state.jobSelectedRuleIds = new Set();
  picker.querySelectorAll('input[type="checkbox"][data-cat-key]').forEach((catCb) => {
    const catRules = rulesForCategoryKey(catCb.dataset.catKey);
    if (!catRules.length) {
      catCb.checked = false;
      catCb.indeterminate = false;
      catCb.disabled = true;
      return;
    }
    catCb.disabled = false;
    const n = catRules.filter((r) => state.jobSelectedRuleIds.has(r.rule_id)).length;
    catCb.checked = n === catRules.length;
    catCb.indeterminate = n > 0 && n < catRules.length;
  });
}

function renderJobRuleCategoryPicker() {
  const textBox = $("job-rule-cat-text");
  const annBox = $("job-rule-cat-annotation");
  if (!textBox || !annBox) return;

  const buildItem = (catKey, label) => {
    const count = rulesForCategoryKey(catKey).length;
    const labelEl = document.createElement("label");
    labelEl.className = "job-rule-cat-item";
    labelEl.innerHTML = `
      <input type="checkbox" data-cat-key="${escapeHtml(catKey)}" ${count ? "" : "disabled"} />
      <span>${escapeHtml(label)}</span>
      <span class="job-rule-cat-count">(${count})</span>`;
    labelEl.querySelector("input").addEventListener("change", (e) => {
      setJobRulesCheckedForCategory(catKey, e.target.checked);
      fillJobRuleSelect();
      syncJobCategoryCheckboxes();
    });
    return labelEl;
  };

  textBox.innerHTML = "";
  (state.meta.text_areas || []).forEach((a) => {
    const label = a.id === "technical_requirements" ? "技术要求区域" : a.label;
    textBox.appendChild(buildItem(`TEXT_AREA:${a.id}`, label));
  });

  annBox.innerHTML = "";
  annotationAttributeOptions().forEach((a) => {
    annBox.appendChild(buildItem(`KNOWN_ANNOTATION:${a.id}`, a.label));
  });

  syncJobCategoryCheckboxes();
}

const SEVERITY_LABELS = {
  ERROR: "错误",
  WARNING: "警告",
  INFO: "建议",
};

function severityLabel(severity) {
  const key = (severity || "ERROR").toUpperCase();
  return SEVERITY_LABELS[key] || key;
}

function severityBadge(severity) {
  const key = (severity || "ERROR").toUpperCase();
  const cls = key === "WARNING" ? "warning" : key === "INFO" ? "info" : "error";
  return `<span class="badge severity ${cls}" title="规则严重级别">${escapeHtml(severityLabel(key))}</span>`;
}

const REPORT_SPLIT_STORAGE_KEY = "drawingReviewReportSplitPct";
let ruleTooltipEl = null;
let ruleTooltipHideTimer = null;
let ruleTooltipListenersBound = false;

function rulePromptById(ruleId) {
  const r = state.rules.find((x) => x.rule_id === ruleId);
  if (!r) return "（无审核说明）";
  // 结构化规则：展示 conditions[].natural_language；自然语言：audit_prompt
  const text = (ruleLogicSummary(r) || "").trim();
  return text || "（无审核说明）";
}

function ruleNameTipHtml(ruleId, ruleName) {
  return `<span class="rule-name-tip" data-rule-tip="${escapeHtml(ruleId)}" tabindex="0">${escapeHtml(ruleName)}</span>`;
}

function ensureRuleTooltip() {
  if (ruleTooltipEl) return ruleTooltipEl;
  ruleTooltipEl = document.createElement("div");
  ruleTooltipEl.id = "rule-prompt-tooltip";
  ruleTooltipEl.className = "rule-prompt-tooltip hidden";
  ruleTooltipEl.setAttribute("role", "tooltip");
  document.body.appendChild(ruleTooltipEl);
  if (!ruleTooltipListenersBound) {
    ruleTooltipListenersBound = true;
    ruleTooltipEl.addEventListener("mouseenter", () => clearTimeout(ruleTooltipHideTimer));
    ruleTooltipEl.addEventListener("mouseleave", hideRulePromptTooltip);
  }
  return ruleTooltipEl;
}

function positionRulePromptTooltip(anchor) {
  const tip = ensureRuleTooltip();
  const rect = anchor.getBoundingClientRect();
  const margin = 10;
  let left = rect.left;
  let top = rect.bottom + margin;
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
  requestAnimationFrame(() => {
    const tRect = tip.getBoundingClientRect();
    let l = left;
    let t = top;
    if (tRect.right > window.innerWidth - margin) {
      l = Math.max(margin, window.innerWidth - tRect.width - margin);
    }
    if (tRect.bottom > window.innerHeight - margin) {
      t = Math.max(margin, rect.top - tRect.height - margin);
    }
    tip.style.left = `${l}px`;
    tip.style.top = `${t}px`;
  });
}

function showRulePromptTooltip(anchor, ruleId) {
  clearTimeout(ruleTooltipHideTimer);
  const tip = ensureRuleTooltip();
  tip.textContent = rulePromptById(ruleId);
  tip.classList.remove("hidden");
  positionRulePromptTooltip(anchor);
}

function hideRulePromptTooltip() {
  ruleTooltipHideTimer = setTimeout(() => {
    ensureRuleTooltip().classList.add("hidden");
  }, 100);
}

function bindRulePromptTooltips(root = document) {
  root.querySelectorAll("[data-rule-tip]").forEach((el) => {
    if (el.dataset.tipBound) return;
    el.dataset.tipBound = "1";
    const ruleId = el.dataset.ruleTip;
    el.addEventListener("mouseenter", () => showRulePromptTooltip(el, ruleId));
    el.addEventListener("mouseleave", hideRulePromptTooltip);
    el.addEventListener("focus", () => showRulePromptTooltip(el, ruleId));
    el.addEventListener("blur", hideRulePromptTooltip);
  });
}

function auditEngineLabel(engine) {
  const e = String(engine || "").trim().toLowerCase();
  if (e === "code") return "代码审核";
  if (e === "model" || e === "llm") return "模型审核";
  return "";
}

function auditEngineBadgeHtml(r) {
  const label = auditEngineLabel(r.audit_engine || r.engine);
  if (!label) return "";
  const cls = (r.audit_engine || r.engine) === "code" ? "category-structured" : "category-nl";
  return ` <span class="badge sm ${cls}" title="审核方式">${escapeHtml(label)}</span>`;
}

function resultBlockTitleHtml(r) {
  const severityMark = r.audit_status === "FAIL" ? ` ${severityBadge(r.severity)}` : "";
  return `${ruleNameTipHtml(r.rule_id, r.rule_name)}${auditEngineBadgeHtml(r)} — ${r.audit_status}${severityMark}`;
}

function targetDisplayLabel(rule) {
  if (ruleCategoryOf(rule) === "structured") {
    return structuredTargetLabel(rule);
  }
  if (rule.rule_type === "TEXT_AREA") {
    const a = state.meta.text_areas.find((x) => x.id === rule.target_area_or_class);
    return a?.label || rule.target_area_or_class;
  }
  const legacy = legacyAliasLabel(rule.target_area_or_class);
  if (legacy) return legacy;
  const a = annotationAttributeOptions().find((x) => x.id === rule.target_area_or_class);
  return a?.label || rule.target_area_or_class || "";
}

function revokeExampleThumb(row) {
  const url = row?.dataset?.objectUrl;
  if (url) {
    URL.revokeObjectURL(url);
    delete row.dataset.objectUrl;
  }
}

function bindExampleFilePreview(row) {
  const fileInput = row.querySelector(".ex-file");
  const thumbWrap = row.querySelector(".ex-thumb-wrap");
  const thumbImg = row.querySelector(".ex-thumb");
  if (!fileInput || !thumbWrap || !thumbImg) return;

  fileInput.addEventListener("change", () => {
    revokeExampleThumb(row);
    const file = fileInput.files?.[0];
    if (!file || !file.type.startsWith("image/")) {
      thumbWrap.classList.add("hidden");
      thumbImg.removeAttribute("src");
      return;
    }
    const url = URL.createObjectURL(file);
    row.dataset.objectUrl = url;
    thumbImg.src = url;
    thumbImg.alt = file.name;
    thumbWrap.classList.remove("hidden");
    bindThumbLightbox(thumbImg, file.name);
  });
}

function exampleKindLabel(kind) {
  if (kind === "reference") return "说明";
  if (kind === "positive") return "正例";
  return "反例";
}

function exampleKindBadgeClass(kind) {
  if (kind === "reference") return "info";
  if (kind === "positive") return "pass";
  return "fail";
}

function createExampleRow({
  readonly = false,
  example = null,
  kind = "positive",
  ruleId = null,
  exampleIndex = null,
} = {}) {
  const row = document.createElement("div");
  row.className = `example-row${readonly ? " readonly" : ""}`;
  if (readonly && example) {
    const kindLabel = exampleKindLabel(kind);
    const thumbHtml = example.img_path
      ? `<a href="/api/files?path=${encodeURIComponent(example.img_path)}" target="_blank" class="ex-thumb-link" title="点击放大">
           <img class="ex-thumb" src="/api/files?path=${encodeURIComponent(example.img_path)}" alt="${kindLabel}" />
         </a>`
      : `<span class="ex-thumb-placeholder muted">无图</span>`;
    row.dataset.exampleKind = kind;
    row.dataset.exampleIndex = String(exampleIndex ?? "");
    row.dataset.originalDesc = example.description || "";
    row.innerHTML = `
      <span class="badge ${exampleKindBadgeClass(kind)}">${kindLabel}</span>
      <div class="ex-thumb-wrap">${thumbHtml}</div>
      <input type="text" class="ex-desc ex-desc-saved" placeholder="示例说明（可选）" />
      <button type="button" class="btn ghost sm btn-remove-saved-ex">删除</button>`;
    const descInput = row.querySelector(".ex-desc-saved");
    if (descInput) descInput.value = example.description || "";
    const thumb = row.querySelector(".ex-thumb");
    if (thumb) bindThumbLightbox(thumb, example.description || kindLabel);
    row.querySelector(".btn-remove-saved-ex")?.addEventListener("click", async () => {
      if (!ruleId || exampleIndex == null) return;
      if (!(await showConfirm(`确定删除该${kindLabel}？`, { title: "删除示例", danger: true }))) return;
      try {
        const updated = await api(
          `/api/rules/${ruleId}/examples?kind=${encodeURIComponent(kind)}&index=${exampleIndex}`,
          { method: "DELETE" },
        );
        const idx = state.rules.findIndex((r) => r.rule_id === ruleId);
        if (idx >= 0) state.rules[idx] = updated;
        renderExistingReference(updated);
        renderExistingExamples(updated);
        renderRules();
      } catch (e) {
        alert(e.message || "删除失败");
      }
    });
    return row;
  }
  row.innerHTML = `
    <div class="ex-thumb-wrap hidden">
      <img class="ex-thumb" alt="预览" />
    </div>
    <div class="example-row-fields">
      <label class="btn ghost sm file-picker-btn">
        选择文件
        <input type="file" class="hidden-input ex-file" accept="image/*" />
      </label>
      <input type="text" class="ex-desc" placeholder="示例说明（可选）" />
    </div>
    <button type="button" class="btn ghost sm btn-remove-ex">删除</button>`;
  row.querySelector(".btn-remove-ex").addEventListener("click", () => {
    revokeExampleThumb(row);
    row.remove();
  });
  bindExampleFilePreview(row);
  return row;
}

function addExampleRow(kind) {
  const map = {
    reference: "reference-example-rows",
    positive: "positive-example-rows",
    negative: "negative-example-rows",
  };
  const container = $(map[kind] || map.positive);
  container?.appendChild(createExampleRow({ kind }));
}

function resetReferenceRows() {
  $("reference-example-rows")?.querySelectorAll(".example-row:not(.readonly)").forEach(revokeExampleThumb);
  const box = $("reference-example-rows");
  if (!box) return;
  box.innerHTML = "";
  addExampleRow("reference");
}

function resetExampleRows() {
  const pos = $("positive-example-rows");
  const neg = $("negative-example-rows");
  if (!pos || !neg) return;
  pos.querySelectorAll(".example-row:not(.readonly)").forEach(revokeExampleThumb);
  neg.querySelectorAll(".example-row:not(.readonly)").forEach(revokeExampleThumb);
  pos.innerHTML = "";
  neg.innerHTML = "";
  addExampleRow("positive");
  addExampleRow("negative");
}

function renderExistingReference(rule) {
  const box = $("existing-reference-block");
  if (!box) return;
  const refs = rule?.few_shot_examples?.reference || [];
  if (!rule || !refs.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = "<p class=\"muted sm\">已保存的说明图像（可修改说明或删除；下方可追加新行上传）</p>";
  const list = document.createElement("div");
  list.className = "example-rows readonly-list";
  refs.forEach((ex, i) =>
    list.appendChild(
      createExampleRow({ readonly: true, example: ex, kind: "reference", ruleId: rule.rule_id, exampleIndex: i }),
    ),
  );
  box.appendChild(list);
}

function renderExistingExamples(rule) {
  const box = $("existing-examples-block");
  if (!rule || rule.rule_type !== "KNOWN_ANNOTATION") {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const pos = rule.few_shot_examples?.positive || [];
  const neg = rule.few_shot_examples?.negative || [];
  if (!pos.length && !neg.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = "<p class=\"muted sm\">已保存的示例（可修改说明或删除；下方可追加新行上传）</p>";
  const list = document.createElement("div");
  list.className = "example-rows readonly-list";
  pos.forEach((ex, i) =>
    list.appendChild(
      createExampleRow({ readonly: true, example: ex, kind: "positive", ruleId: rule.rule_id, exampleIndex: i }),
    ),
  );
  neg.forEach((ex, i) =>
    list.appendChild(
      createExampleRow({ readonly: true, example: ex, kind: "negative", ruleId: rule.rule_id, exampleIndex: i }),
    ),
  );
  box.appendChild(list);
}

async function saveSavedExampleDescriptions(ruleId) {
  const blocks = ["existing-examples-block", "existing-reference-block"];
  for (const blockId of blocks) {
    const box = $(blockId);
    if (!box || box.classList.contains("hidden")) continue;
    for (const row of box.querySelectorAll(".example-row.readonly")) {
      const input = row.querySelector(".ex-desc-saved");
      if (!input) continue;
      const kind = row.dataset.exampleKind;
      const index = Number(row.dataset.exampleIndex);
      if (!kind || Number.isNaN(index)) continue;
      const original = row.dataset.originalDesc || "";
      const current = input.value.trim();
      if (current === original) continue;
      await api(`/api/rules/${ruleId}/examples`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, index, description: current }),
      });
      row.dataset.originalDesc = current;
    }
  }
}

async function replaceRotatedSavedExamples(ruleId) {
  const rows = [...document.querySelectorAll(".example-row.readonly[data-pending-rotation-replace='1']")];
  rows.sort((a, b) => {
    const kindCmp = String(a.dataset.exampleKind || "").localeCompare(String(b.dataset.exampleKind || ""));
    if (kindCmp) return kindCmp;
    return Number(b.dataset.exampleIndex) - Number(a.dataset.exampleIndex);
  });
  for (const row of rows) {
    const kind = row.dataset.exampleKind;
    const index = Number(row.dataset.exampleIndex);
    const file = row._pendingRotatedFile;
    if (!kind || Number.isNaN(index) || !file) continue;
    const desc = row.querySelector(".ex-desc-saved")?.value?.trim() || "";
    await api(`/api/rules/${ruleId}/examples?kind=${encodeURIComponent(kind)}&index=${index}`, { method: "DELETE" });
    const fd = new FormData();
    fd.append("kind", kind);
    fd.append("description", desc);
    fd.append("file", file);
    const res = await fetch(`/api/rules/${ruleId}/examples`, { method: "POST", body: fd });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || err.error || "旋转后的示例图片保存失败");
    }
    delete row._pendingRotatedFile;
    delete row.dataset.pendingRotationReplace;
  }
}

async function uploadExampleRows(containerId, kind, ruleId) {
  const container = $(containerId);
  if (!container) return;
  const rows = container.querySelectorAll(".example-row:not(.readonly)");
  for (const row of rows) {
    const file = row.querySelector(".ex-file")?.files?.[0];
    if (!file) continue;
    const desc = row.querySelector(".ex-desc")?.value?.trim() || "";
    const fd = new FormData();
    fd.append("kind", kind);
    fd.append("description", desc);
    fd.append("file", file);
    const res = await fetch(`/api/rules/${ruleId}/examples`, { method: "POST", body: fd });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "示例图片上传失败");
    }
  }
}

function populateRuleTargetTypeSelect(preserveId = "") {
  const sel = $("rule-target-type");
  if (!sel) return;
  const selected = preserveId || sel.value || "";
  sel.innerHTML = '<option value="">请选择</option>';
  annotationAttributeOptions().forEach((a) => {
    const o = document.createElement("option");
    o.value = a.id;
    o.textContent = a.label;
    sel.appendChild(o);
  });
  if (selected && [...sel.options].some((o) => o.value === selected)) {
    sel.value = selected;
  }
}

function setRuleEntryMode(mode, { lock = false } = {}) {
  const normalized = mode === "structured" ? "structured" : "natural_language";
  state.ruleEntryMode = normalized;
  if ($("rule-entry-mode")) $("rule-entry-mode").value = normalized;
  ensureRuleFormCardAliases();
  // 录入方式由列表上的两个「新建」按钮决定，弹窗内不再二次选择
  syncRuleEntryModeUI();
}

function syncRuleEntryModeUI() {
  const mode = state.ruleEntryMode || "natural_language";
  const isStructured = mode === "structured";
  const card = $("rule-form-card");
  const nlShell = card?.querySelector(".rule-entry-shell.is-di-form");
  if (isStructured) {
    window.NlRuleEntry?.teardownDiNaturalLanguageShell?.(card);
    $("rule-nl-body")?.classList.add("hidden");
    $("rule-structured-body")?.classList.remove("hidden");
  } else if (nlShell && window.NlRuleEntry?.getActiveEntryTab) {
    // NL 流程壳已挂载：可见性由流程 Tab 管理，避免盖掉「结构化结果」视图
    const tab = window.NlRuleEntry.getActiveEntryTab(card) || "nl";
    $("rule-nl-body")?.classList.toggle("hidden", tab !== "nl");
    $("rule-structured-body")?.classList.toggle("hidden", tab !== "structured");
  } else {
    $("rule-nl-body")?.classList.toggle("hidden", isStructured);
    $("rule-structured-body")?.classList.toggle("hidden", !isStructured);
  }
  $("reference-block")?.classList.toggle("hidden", isStructured);
  const area = $("rule-review-area")?.value || "";
  const techOpt = $("rule-review-area")?.querySelector('option[value="technical_requirements"]');
  if (techOpt) techOpt.disabled = isStructured;
  if (isStructured && area === "technical_requirements") {
    $("rule-review-area").value = "";
  }
  // few-shot 仅自然语言绘图区
  syncRuleReviewAreaUI();
}

function syncRuleReviewAreaUI() {
  const area = $("rule-review-area")?.value || "";
  const isDrawing = area === "drawing_area";
  const isStructured = (state.ruleEntryMode || "natural_language") === "structured";
  const targetField = $("rule-target-type-field");
  const fewShot = $("few-shot-block");
  const grainField = $("rule-text-grain-field");
  const propField = $("rule-text-property-field");
  // 审核层级：自然语言下标题栏/明细栏/变更栏；结构化规则不展示
  const showGrain = !isStructured && (area === "title_block" || area === "bom" || area === "revisions" || area === "additional_block");
  grainField?.classList.toggle("hidden", !showGrain);
  if (!showGrain && $("rule-text-audit-grain") && !$("rule-edit-id")?.value) {
    $("rule-text-audit-grain").value = "area";
  }
  const grain = $("rule-text-audit-grain")?.value || "area";
  const showProp = !isStructured && isPropertySelectableArea(area) && grain === "item";
  propField?.classList.toggle("hidden", !showProp);
  if (showProp) {
    const sel = $("rule-text-property");
    // 编辑回填时优先 desiredProperty；此处不删除，由 fillNlPropertySelect 成功应用后再清
    const cur = sel?.dataset?.desiredProperty || sel?.value || "__all__";
    window.TextRuleEditor?.fillNlPropertySelect?.(sel, area, cur);
  } else if ($("rule-text-property")?.dataset) {
    delete $("rule-text-property").dataset.desiredProperty;
    const hint = $("rule-text-property-load-hint");
    if (hint) {
      hint.textContent = "";
      hint.classList.add("hidden");
      hint.classList.remove("fail-text");
    }
  }
  if ($("rule-text-audit-grain") && !$("rule-text-audit-grain")._nlGrainWired) {
    $("rule-text-audit-grain")._nlGrainWired = true;
    $("rule-text-audit-grain").addEventListener("change", () => syncRuleReviewAreaUI());
  }
  // 绘图区显示目标类型（NL / 结构化均必填）；结构化用规则编辑器选项源
  targetField?.classList.toggle("hidden", !isDrawing);
  if (isDrawing) {
    if ($("rule-type")) $("rule-type").value = "KNOWN_ANNOTATION";
    if (isStructured && window.RuleEditorApi?.refreshTargetTypeField) {
      // 目标类型选项由 syncStructuredTextEditor → refreshTargetTypeField 填充
    } else {
      const prev = $("rule-target-type")?.value || "";
      populateRuleTargetTypeSelect(prev);
    }
    const target = ($("rule-target-type")?.value || "").trim();
    if ($("rule-target")) $("rule-target").value = target;
    fewShot?.classList.toggle("hidden", isStructured);
    if (isStructured) {
      resetExampleRows();
      if ($("positive-example-rows")) $("positive-example-rows").innerHTML = "";
      if ($("negative-example-rows")) $("negative-example-rows").innerHTML = "";
      $("existing-examples-block")?.classList.add("hidden");
    }
    const card = ensureRuleFormCardAliases();
    if (!isStructured) {
      window.RuleEditorApi?.syncNlSubtypeField?.(card);
    } else {
      $("rule-annotation-subtype-field")?.classList.add("hidden");
      card?.querySelector(".rule-meta-grid")?.classList.remove("has-annotation-subtype");
    }
  } else if (area) {
    if ($("rule-type")) $("rule-type").value = "TEXT_AREA";
    if ($("rule-target")) $("rule-target").value = area;
    fewShot?.classList.add("hidden");
    resetExampleRows();
    if ($("positive-example-rows")) $("positive-example-rows").innerHTML = "";
    if ($("negative-example-rows")) $("negative-example-rows").innerHTML = "";
    $("existing-examples-block")?.classList.add("hidden");
    $("rule-annotation-subtype-field")?.classList.add("hidden");
    ensureRuleFormCardAliases()?.querySelector(".rule-meta-grid")?.classList.remove("has-annotation-subtype");
  } else {
    if ($("rule-type")) $("rule-type").value = "TEXT_AREA";
    if ($("rule-target")) $("rule-target").value = "";
    fewShot?.classList.add("hidden");
    $("rule-annotation-subtype-field")?.classList.add("hidden");
    ensureRuleFormCardAliases()?.querySelector(".rule-meta-grid")?.classList.remove("has-annotation-subtype");
  }
  if ($("rule-edit-id") && !$("rule-edit-id").value) {
    resetReferenceRows();
  }
  syncStructuredTextEditor();
}
window.syncRuleReviewAreaUI = syncRuleReviewAreaUI;

/** 结构化：文本区 TextRuleEditor；绘图区规则编辑器 drawing body。 */
function ensureRuleFormCardAliases() {
  const card = $("rule-form-card");
  if (!card) return null;
  card.dataset.entryMode =
    (state.ruleEntryMode || "natural_language") === "structured" ? "structured" : "nl";
  $("rule-name")?.classList.add("inp-rule-name");
  $("rule-review-area")?.classList.add("sel-review-area", "control");
  $("rule-source")?.classList.add("sel-rule-source", "control");
  $("rule-severity")?.classList.add("sel-rule-severity", "control");
  $("rule-text-audit-grain")?.classList.add("sel-text-audit-grain", "control");
  $("rule-target-type")?.classList.add("sel-target-type", "control");
  $("rule-annotation-subtype")?.classList.add("sel-annotation-subtype", "control");
  $("rule-modification-suggestion")?.classList.add("txt-suggestion");
  $("rule-drawing-formats")?.classList.add("rule-format-select");
  $("rule-target-type-field")?.classList.add("col-target-type");
  $("rule-annotation-subtype-field")?.classList.add("col-annotation-subtype");
  $("rule-text-grain-field")?.classList.add("col-text-grain");
  return card;
}

function isTextStructuredArea(area) {
  return area === "title_block" || area === "bom" || area === "revisions" || area === "additional_block";
}

function syncStructuredTextEditor() {
  const isStructured = (state.ruleEntryMode || "natural_language") === "structured";
  const area = $("rule-review-area")?.value || "";
  const drawHost = $("rule-drawing-editor-host");
  const list = $("rule-conditions-list");
  const addBtn = $("btn-add-rule-condition");
  const hint = $("rule-area-hint");
  const card = ensureRuleFormCardAliases();
  const metaGrid = card?.querySelector(".rule-meta-grid");

  if (!isStructured) {
    drawHost?.classList.add("hidden");
    card?.querySelector(".rule-text-body")?.classList.add("hidden");
    card?.querySelector(".rule-drawing-body")?.classList.add("hidden");
    metaGrid?.classList.remove("has-target-type");
    if (hint) {
      hint.textContent = "";
      hint.classList.add("hidden");
    }
    return;
  }

  list?.classList.add("hidden");
  addBtn?.classList.add("hidden");

  if (isTextStructuredArea(area) && window.TextRuleEditor) {
    drawHost?.classList.add("hidden");
    metaGrid?.classList.remove("has-target-type");
    if (hint) {
      hint.textContent = "直接结构化录入：填写条件后保存即可。";
      hint.classList.remove("hidden");
      hint.classList.add("is-info");
    }
    card?.querySelector(".rule-drawing-body")?.classList.add("hidden");
    window.TextRuleEditor.syncCardVisibility(card);
  } else if (area === "drawing_area" && window.RuleEditorApi?.ensureDrawingRuleBody) {
    drawHost?.classList.remove("hidden");
    metaGrid?.classList.add("has-target-type");
    if (hint) {
      hint.textContent = "直接结构化录入：填写条件后保存即可。";
      hint.classList.remove("hidden");
      hint.classList.add("is-info");
    }
    card?.querySelector(".rule-text-body")?.classList.add("hidden");
    window.RuleEditorApi.ensureDrawingRuleBody(card);
    window.RuleEditorApi.refreshTargetTypeField?.(card);
    window.FitToleranceRuleEditor?.bindTargetTypeListener?.(card);
    window.FitToleranceRuleEditor?.syncCardVisibility?.(card);
    card.querySelector(".rule-drawing-body")?.classList.remove("hidden");
  } else {
    drawHost?.classList.add("hidden");
    metaGrid?.classList.remove("has-target-type");
    card?.querySelector(".rule-text-body")?.classList.add("hidden");
    card?.querySelector(".rule-drawing-body")?.classList.add("hidden");
    if (hint) {
      if (!area) {
        hint.textContent = "";
        hint.classList.add("hidden");
        hint.classList.remove("is-info");
      } else if (area === "technical_requirements") {
        hint.textContent = "技术要求暂不支持结构化录入，请改用自然语言规则。";
        hint.classList.remove("hidden");
        hint.classList.remove("is-info");
      } else {
        hint.textContent = "";
        hint.classList.add("hidden");
        hint.classList.remove("is-info");
      }
    }
  }
}

function applyStructuredConditionsToTextEditor(conditions) {
  const c0 = (conditions || []).find((c) => c && (c.condition_kind || c.rule_category_group));
  if (!c0 || !window.TextRuleEditor) return;
  const card = ensureRuleFormCardAliases();
  window.TextRuleEditor.syncCardVisibility(card);
  window.TextRuleEditor.applyTextCondition(card, c0);
}

function applyStructuredConditionsToDrawingEditor(conditions) {
  const c0 = (conditions || []).find(
    (c) =>
      c &&
      (c.dimensionType ||
        c.auditItem ||
        c.drawing_payload ||
        c.condition_kind === "fit_tolerance" ||
        c.condition_kind === "symmetric_tolerance" ||
        c.condition_kind === "asymmetric_tolerance"),
  );
  if (!c0) return;
  const card = ensureRuleFormCardAliases();
  const payload =
    c0.drawing_payload && typeof c0.drawing_payload === "object" ? c0.drawing_payload : c0;

  if (
    (c0.condition_kind === "fit_tolerance" ||
      c0.condition_kind === "symmetric_tolerance" ||
      c0.condition_kind === "asymmetric_tolerance") &&
    window.FitToleranceRuleEditor
  ) {
    window.RuleEditorApi?.ensureDrawingRuleBody?.(card);
    window.RuleEditorApi?.refreshTargetTypeField?.(card);
    window.FitToleranceRuleEditor.bindTargetTypeListener?.(card);
    if ($("rule-target-type")) {
      $("rule-target-type").value = window.FitToleranceRuleEditor.DIMENSION_TOLERANCE;
    }
    window.FitToleranceRuleEditor.syncCardVisibility(card);
    window.FitToleranceRuleEditor.applyFitToleranceCondition(card, payload);
    return;
  }

  if (!window.RuleEditorApi?.applyDrawingCondition) return;
  window.RuleEditorApi.ensureDrawingRuleBody?.(card);
  window.RuleEditorApi.refreshTargetTypeField?.(card);
  // 目标类型与 dimensionType 同源
  const dimId =
    typeof payload.dimensionType === "object"
      ? payload.dimensionType?.id
      : payload.dimensionType;
  if (dimId && $("rule-target-type")) {
    const sel = $("rule-target-type");
    if (![...sel.options].some((o) => o.value === dimId)) {
      // refresh 后再设
      window.RuleEditorApi.refreshTargetTypeField?.(card);
    }
    if ([...sel.options].some((o) => o.value === dimId)) sel.value = dimId;
  }
  window.RuleEditorApi.applyDrawingCondition(card, payload);
}

function ruleReviewAreaFromRule(rule) {
  if (rule.review_area) return rule.review_area;
  if (rule.rule_type === "KNOWN_ANNOTATION") return "drawing_area";
  return rule.target_area_or_class;
}

function syncConditionDefaults(_cond) {
  /* 条件字段不自动填充默认值，由用户手动选择 */
}

function newRuleCondition(overrides = {}) {
  return {
    id: `rc_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    area: "",
    property: "",
    operator: "",
    param_desc: "",
    value: "",
    schema_version: 1,
    drawing_payload: null,
    natural_language: "",
    ...overrides,
  };
}

function extractDrawingPayload(c) {
  if (c.drawing_payload && typeof c.drawing_payload === "object") return c.drawing_payload;
  if (!c.dimensionType) return null;
  return {
    area: c.area?.id ? c.area : { id: "drawing_area", label_zh: "绘图区" },
    dimensionType: c.dimensionType,
    auditItem: c.auditItem,
    annotationType: c.annotationType,
    operator: c.operator,
    value: c.value,
    valueLabels: c.valueLabels,
    valueConstraints: c.valueConstraints,
    natural_language: c.natural_language,
  };
}

function isDrawingAreaConditionV2(c) {
  if (c.dimensionType) return true;
  return c.area === "drawing_area" && (c.schema_version === 2 || Boolean(c.dimensionType));
}

function templateFieldsForArea(area) {
  return ((state.templateConfig?.fields || {})[area] || []).filter(Boolean);
}

function opsForConditionArea(area) {
  if (area === "technical_requirements") return RULE_COND_OPS_TECH;
  if (area === "drawing_area") return RULE_COND_OPS_DRAWING;
  return RULE_COND_OPS_FIELD;
}

function defaultOperatorForArea(area) {
  return opsForConditionArea(area)[0]?.value || "eq";
}

function setRuleConditions(conditions) {
  state.ruleConditions = (conditions || []).map((c) => {
    if (isDrawingAreaConditionV2(c)) {
      const payload = extractDrawingPayload(c);
      return newRuleCondition({
        id: c.id || undefined,
        area: "drawing_area",
        schema_version: 2,
        drawing_payload: payload,
        natural_language: c.natural_language || payload?.natural_language || "",
      });
    }
    return newRuleCondition({
      id: c.id || undefined,
      area: c.area || "",
      property: c.property || "",
      operator: c.operator || "",
      param_desc: c.param_desc || "",
      value: c.value || "",
      schema_version: 1,
      natural_language: c.natural_language || "",
    });
  });
  renderRuleConditions();
}

function syncAddConditionButton() {
  const btn = $("btn-add-rule-condition");
  if (!btn) return;
  // 结构化已改用规则编辑器表单，旧「添加条件」入口永久隐藏
  btn.classList.add("hidden");
  btn.disabled = true;
}

function clearRuleConditions() {
  state.ruleConditions = [];
  renderRuleConditions();
}

function addRuleCondition() {
  if (state.ruleConditions.length >= 1) return;
  const area = $("rule-review-area")?.value || "";
  const overrides = {};
  if (area && supportsStructuredEntry(area)) {
    overrides.area = area;
    overrides.schema_version = area === "drawing_area" ? 2 : 1;
  }
  state.ruleConditions.push(newRuleCondition(overrides));
  renderRuleConditions();
}

function removeRuleCondition(id) {
  state.ruleConditions = state.ruleConditions.filter((c) => c.id !== id);
  renderRuleConditions();
}

function onRuleConditionAreaChange(id, area) {
  const cond = state.ruleConditions.find((c) => c.id === id);
  if (!cond) return;
  cond.area = area;
  cond.property = "";
  cond.param_desc = "";
  cond.operator = "";
  cond.value = "";
  cond.schema_version = area === "drawing_area" ? 2 : 1;
  cond.drawing_payload = null;
  cond.natural_language = "";
  renderRuleConditions();
}

function readRuleConditionsFromState() {
  return state.ruleConditions.map((cond) => {
    if (cond.area === "drawing_area") {
      const row = document.querySelector(`[data-condition-id="${cond.id}"].rule-editor-drawing`);
      const inner = row && globalThis.RuleEditorConditions?.getInnerCard?.(row);
      if (inner) {
        const live = globalThis.RuleEditorConditions.buildRulePayload(inner);
        if (live) {
          return { id: cond.id, area: "drawing_area", schema_version: 2, ...live };
        }
      }
      if (cond.schema_version === 2 && cond.drawing_payload) {
        return { id: cond.id, area: "drawing_area", schema_version: 2, ...cond.drawing_payload };
      }
      return { id: cond.id, area: "drawing_area", schema_version: 2 };
    }
    syncConditionValueFromDom(cond);
    return {
      id: cond.id,
      area: cond.area,
      property: cond.property || "",
      operator: cond.operator || "",
      param_desc: cond.param_desc || "",
      value: cond.value || "",
      schema_version: 1,
    };
  });
}

function buildConditionPropertySelect(cond) {
  if (cond.area === "technical_requirements") return "";
  const fieldLabel = cond.area === "drawing_area" ? "目标类别" : "属性";
  let options = '<option value="">请选择</option>';
  if (cond.area === "drawing_area") {
    annotationAttributeOptions().forEach((a) => {
      options += `<option value="${escapeHtml(a.id)}"${cond.property === a.id ? " selected" : ""}>${escapeHtml(a.label)}</option>`;
    });
  } else if (RULE_COND_FIELD_AREAS.has(cond.area)) {
    const fields = templateFieldsForArea(cond.area);
    options += `<optgroup label="范围"><option value="__all__" class="option-all-properties"${cond.property === "__all__" ? " selected" : ""}>全部属性</option></optgroup>`;
    options += '<optgroup label="字段">';
    if (!fields.length) {
      options += '<option value="" disabled>暂无字段</option>';
    } else {
      fields.forEach((name) => {
        options += `<option value="${escapeHtml(name)}"${cond.property === name ? " selected" : ""}>${escapeHtml(name)}</option>`;
      });
    }
    options += "</optgroup>";
  }
  return `
    <label class="field sm">
      <span>${escapeHtml(fieldLabel)}</span>
      <select class="sel-property-field" data-cond-field="property" data-cond-id="${escapeHtml(cond.id)}">${options}</select>
    </label>`;
}

function buildConditionOperatorSelect(cond) {
  const ops = opsForConditionArea(cond.area);
  let options = '<option value="">请选择</option>';
  options += ops.map((o) =>
    `<option value="${escapeHtml(o.value)}"${cond.operator === o.value ? " selected" : ""}>${escapeHtml(o.label)}</option>`,
  ).join("");
  return `
    <label class="field sm">
      <span>条件</span>
      <select data-cond-field="operator" data-cond-id="${escapeHtml(cond.id)}">${options}</select>
    </label>`;
}

function operatorLabelForCondition(operator) {
  const all = [...RULE_COND_OPS_FIELD, ...RULE_COND_OPS_TECH, ...RULE_COND_OPS_DRAWING];
  return all.find((o) => o.value === operator)?.label || operator;
}

function propertyLabelForCondition(cond) {
  if (cond.area === "drawing_area") {
    const a = annotationAttributeOptions().find((x) => x.id === cond.property);
    return a?.label || cond.property || "";
  }
  return cond.property || "";
}

function formatConditionLineForPrompt(cond) {
  const areaLabel = REVIEW_AREA_LABELS[cond.area] || cond.area;
  const op = operatorLabelForCondition(cond.operator);
  const value = (cond.value || "").trim();
  const valuePart = value ? `「${value}」` : "";

  if (cond.area === "technical_requirements") {
    return `${areaLabel} · ${op}${valuePart}`;
  }
  if (cond.area === "drawing_area") {
    const target = propertyLabelForCondition(cond);
    const param = (cond.param_desc || "").trim();
    const paramPart = param ? ` · 参数「${param}」` : "";
    return `${areaLabel} · ${target}${paramPart} · ${op}${valuePart}`;
  }
  const prop = propertyLabelForCondition(cond) || "（未指定字段）";
  return `${areaLabel} · ${prop} · ${op}${valuePart}`;
}

function syncConditionValueFromDom(cond) {
  if (!cond || cond.area === "drawing_area") return;
  const row = document.querySelector(
    `.rule-condition-row[data-condition-id="${cond.id}"]:not(.rule-editor-drawing)`,
  );
  if (!row) return;
  if (isCharTypeOperator(cond.operator)) {
    const picker = row.querySelector(".cond-char-type-picker");
    if (picker?.getValues) cond.value = picker.getValues().join("；");
  } else if (!RULE_COND_NO_VALUE_OPS.has(cond.operator)) {
    const inp = row.querySelector('[data-cond-field="value"]');
    if (inp) cond.value = inp.value;
  }
}

function validateRuleCondition(cond) {
  if (!cond.area) return "请选择区域";
  if (cond.area === "drawing_area") {
    const row = document.querySelector(`[data-condition-id="${cond.id}"].rule-editor-drawing`);
    const inner = row && globalThis.RuleEditorConditions?.getInnerCard?.(row);
    if (inner) {
      const result = globalThis.RuleEditorConditions.validateAndBuildPayload(inner);
      return result.ok ? "" : result.message;
    }
    if (cond.drawing_payload?.natural_language) return "";
    return "请完整填写绘图区条件";
  }
  if (RULE_COND_FIELD_AREAS.has(cond.area) && !cond.property) {
    return "请选择属性字段";
  }
  if (!cond.operator) return "请选择条件";
  syncConditionValueFromDom(cond);
  if (RULE_COND_NO_VALUE_OPS.has(cond.operator)) return "";
  if (isCharTypeOperator(cond.operator)) {
    if (!parseCharTypeValue(cond.value).length) return "请选择期望值";
    return "";
  }
  if (!(cond.value || "").trim()) return "请填写期望值";
  return "";
}

function appendLineToRulePrompt(line) {
  const ta = $("rule-prompt");
  if (!ta || !line) return;
  const prev = ta.value.replace(/\s+$/, "");
  ta.value = prev ? `${prev}\n${line}` : line;
}

function saveRuleConditionToPrompt(id) {
  const cond = state.ruleConditions.find((c) => c.id === id);
  if (!cond) return;

  if (cond.area === "drawing_area") {
    const row = document.querySelector(`[data-condition-id="${id}"].rule-editor-drawing`);
    const inner = row && globalThis.RuleEditorConditions?.getInnerCard?.(row);
    if (!inner) {
      alert("规则编辑器 Schema 未加载，请刷新页面后重试");
      return;
    }
    const result = globalThis.RuleEditorConditions.validateAndBuildPayload(inner);
    if (!result.ok) {
      alert(result.message);
      return;
    }
    cond.schema_version = 2;
    cond.drawing_payload = result.payload;
    cond.natural_language = result.payload.natural_language || "";
    appendLineToRulePrompt(result.payload.natural_language);
    return;
  }

  const err = validateRuleCondition(cond);
  if (err) {
    alert(err);
    return;
  }
  appendLineToRulePrompt(formatConditionLineForPrompt(cond));
}

function mountConditionValueWidget(mount, cond) {
  mount.innerHTML = "";
  const op = cond.operator || "";
  if (RULE_COND_NO_VALUE_OPS.has(op)) return;

  const label = document.createElement("label");
  label.className = "field sm cond-value cond-value-mount-field";
  const span = document.createElement("span");
  span.textContent = "期望值";
  label.appendChild(span);

  if (isCharTypeOperator(op)) {
    const options = CHAR_TYPE_VALUE_OPTIONS.map((t) => ({ value: t, label_zh: t }));
    const selected = parseCharTypeValue(cond.value);
    const factory = globalThis.RuleEditorConditions?.createEnumPicker;
    if (factory) {
      const picker = factory(options, selected, {
        placeholder: "请选择",
        onChange: (vals) => {
          cond.value = (vals || []).join("；");
        },
      });
      picker.classList.add("cond-char-type-picker");
      picker.dataset.condId = cond.id;
      label.appendChild(picker);
    } else {
      const inp = document.createElement("input");
      inp.type = "text";
      inp.dataset.condField = "value";
      inp.dataset.condId = cond.id;
      inp.placeholder = "请选择";
      inp.value = cond.value || "";
      label.appendChild(inp);
    }
  } else {
    const inp = document.createElement("input");
    inp.type = "text";
    inp.dataset.condField = "value";
    inp.dataset.condId = cond.id;
    inp.placeholder = "请输入";
    inp.value = cond.value || "";
    label.appendChild(inp);
  }
  mount.appendChild(label);
}

function renderDrawingAreaConditionRow(cond) {
  const row = document.createElement("div");
  row.className = "rule-condition-row rule-editor-drawing";
  row.dataset.conditionId = cond.id;

  const areaOptions = `<option value="">请选择</option>${REVIEW_AREA_OPTIONS.map((a) =>
    `<option value="${escapeHtml(a.value)}"${cond.area === a.value ? " selected" : ""}>${escapeHtml(a.label)}</option>`,
  ).join("")}`;

  row.innerHTML = `
    <label class="field sm re-area-field">
      <span>区域</span>
      <select data-cond-field="area" data-cond-id="${escapeHtml(cond.id)}">${areaOptions}</select>
    </label>
    <div class="re-drawing-mount"></div>
    <button type="button" class="btn primary sm rule-condition-save" data-cond-save="${escapeHtml(cond.id)}">保存</button>
    <button type="button" class="rule-condition-remove" data-cond-remove="${escapeHtml(cond.id)}" title="删除条件">×</button>`;

  const mount = row.querySelector(".re-drawing-mount");
  const types = state.ruleEditorSchema?.dimensionTypes;
  const hasTypes = Array.isArray(types) && types.length > 0;
  if (globalThis.RuleEditorConditions && hasTypes) {
    globalThis.RuleEditorConditions.setSchema(state.ruleEditorSchema);
    mount.appendChild(
      globalThis.RuleEditorConditions.createDrawingGrid(cond.drawing_payload || null),
    );
  } else if (state.ruleEditorSchemaStatus === "loading" || state.ruleEditorSchemaStatus === "idle") {
    mount.innerHTML = '<p class="muted sm re-schema-empty">规则编辑器 Schema 加载中…</p>';
  } else {
    mount.innerHTML =
      '<p class="muted sm re-schema-empty">规则编辑器 Schema 不可用，请确认 dimension 服务（与标注检测同机）可访问后重启审核服务</p>';
  }
  return row;
}

function renderRuleConditionRow(cond) {
  if (cond.area === "drawing_area") {
    return renderDrawingAreaConditionRow(cond);
  }

  const row = document.createElement("div");
  row.className = "rule-condition-row";
  row.dataset.conditionId = cond.id;
  const areaOptions = `<option value="">请选择</option>${REVIEW_AREA_OPTIONS.map((a) =>
    `<option value="${escapeHtml(a.value)}"${cond.area === a.value ? " selected" : ""}>${escapeHtml(a.label)}</option>`,
  ).join("")}`;
  let inner = `
    <label class="field sm">
      <span>区域</span>
      <select data-cond-field="area" data-cond-id="${escapeHtml(cond.id)}">${areaOptions}</select>
    </label>`;
  if (cond.area !== "technical_requirements") {
    inner += buildConditionPropertySelect(cond);
  }
  inner += buildConditionOperatorSelect(cond);
  inner += `<div class="cond-value-mount" data-cond-id="${escapeHtml(cond.id)}"></div>`;
  inner += `<button type="button" class="btn primary sm rule-condition-save" data-cond-save="${escapeHtml(cond.id)}">保存</button>`;
  inner += `<button type="button" class="rule-condition-remove" data-cond-remove="${escapeHtml(cond.id)}" title="删除条件">×</button>`;
  row.innerHTML = inner;
  const valueMount = row.querySelector(".cond-value-mount");
  if (valueMount) mountConditionValueWidget(valueMount, cond);
  return row;
}

function renderRuleConditions() {
  const box = $("rule-conditions-list");
  if (!box) return;
  box.innerHTML = "";
  state.ruleConditions.forEach((cond) => box.appendChild(renderRuleConditionRow(cond)));
  syncAddConditionButton();
}

function setupRuleConditionsEditor() {
  $("btn-add-rule-condition")?.addEventListener("click", () => addRuleCondition());
  $("rule-conditions-list")?.addEventListener("change", (e) => {
    const el = e.target;
    const id = el.dataset?.condId;
    const field = el.dataset?.condField;
    if (!id || !field) return;
    if (field === "area") {
      onRuleConditionAreaChange(id, el.value);
      return;
    }
    const cond = state.ruleConditions.find((c) => c.id === id);
    if (!cond) return;
    if (field === "operator") {
      const prevOp = cond.operator;
      cond.operator = el.value;
      if (RULE_COND_NO_VALUE_OPS.has(cond.operator)) cond.value = "";
      else if (isCharTypeOperator(cond.operator) !== isCharTypeOperator(prevOp)) cond.value = "";
      renderRuleConditions();
      return;
    }
    cond[field === "param_desc" ? "param_desc" : field] = el.value;
  });
  $("rule-conditions-list")?.addEventListener("input", (e) => {
    const el = e.target;
    const id = el.dataset?.condId;
    const field = el.dataset?.condField;
    if (!id || !field) return;
    const cond = state.ruleConditions.find((c) => c.id === id);
    if (!cond) return;
    cond[field === "param_desc" ? "param_desc" : field] = el.value;
  });
  $("rule-conditions-list")?.addEventListener("click", (e) => {
    const saveBtn = e.target.closest("[data-cond-save]");
    if (saveBtn) {
      saveRuleConditionToPrompt(saveBtn.dataset.condSave);
      return;
    }
    const btn = e.target.closest("[data-cond-remove]");
    if (!btn) return;
    removeRuleCondition(btn.dataset.condRemove);
  });
}

function normalizeStructuredConditions(rawConds, reviewArea) {
  return (rawConds || []).map((c) => {
    const out = { ...c };
    delete out.id;
    if (reviewArea === "drawing_area" || out.area === "drawing_area" || out.dimensionType) {
      out.schema_version = out.schema_version || 2;
      if (!out.area) out.area = "drawing_area";
      return out;
    }
    out.schema_version = out.schema_version || 1;
    out.area = out.area || reviewArea;
    if (!out.natural_language) {
      const areaLabel = REVIEW_AREA_OPTIONS.find((x) => x.value === out.area)?.label || out.area || "";
      const bits = [areaLabel, out.property, out.operator, out.value].filter(Boolean);
      out.natural_language = bits.join(" ");
    }
    return out;
  });
}

function readRuleNameFromForm() {
  const card = ensureRuleFormCardAliases();
  const fromMain = $("rule-name")?.value?.trim() || "";
  if (fromMain) return fromMain;
  if (!card) return "";
  const inputs = [...card.querySelectorAll(".inp-rule-name")];
  for (const inp of inputs) {
    const v = inp.value?.trim();
    if (v) return v;
  }
  return "";
}

function readRuleFormPayload() {
  const mode = state.ruleEntryMode || $("rule-entry-mode")?.value || "natural_language";
  const card = ensureRuleFormCardAliases();
  // NL 预检解析成功后切到「结构化结果」Tab：按结构化落库
  const entryTab =
    mode === "structured"
      ? "structured"
      : window.NlRuleEntry?.getActiveEntryTab?.(card) || "nl";
  const saveAsStructured = mode === "structured" || entryTab === "structured";
  const area = $("rule-review-area").value;
  const isDrawing = area === "drawing_area";
  const grainRaw = ($("rule-text-audit-grain")?.value || "area").trim();
  const text_audit_grain =
    saveAsStructured
      ? "area"
      : (area === "title_block" || area === "bom" || area === "revisions" || area === "additional_block")
        ? grainRaw
        : "area";
  let property = "";
  if (!saveAsStructured && isPropertySelectableArea(area) && text_audit_grain === "item") {
    property = ($("rule-text-property")?.value || "__all__").trim() || "__all__";
  }

  const editId = $("rule-edit-id")?.value?.trim() || "";
  const existingRule = editId ? state.rules.find((r) => r.rule_id === editId) : null;
  const base = {
    name: readRuleNameFromForm(),
    modification_suggestion: $("rule-modification-suggestion").value.trim(),
    severity: $("rule-severity").value,
    drawing_formats: readDrawingFormatsFromForm(),
    rule_source: $("rule-source")?.value || "",
    package_id: existingRule?.package_id || state.selectedPackageId || "all_rules",
    package_ids: existingRule ? rulePackageIds(existingRule) : rulePackageIds({ package_ids: [state.selectedPackageId || "all_rules"] }),
    enabled: true,
    review_area: area,
    text_audit_grain,
    property,
    rule_category: saveAsStructured ? "structured" : "natural_language",
  };

  if (saveAsStructured) {
    let conditions = [];
    let builtName = "";
    if (isTextStructuredArea(area) && window.TextRuleEditor) {
      const card = ensureRuleFormCardAliases();
      const built = window.TextRuleEditor.buildPayload(card, {
        name: base.name,
        review_area: area,
        drawing_formats: base.drawing_formats,
        rule_source: base.rule_source,
        severity: base.severity,
        text_audit_grain,
      });
      if (!built?.payload?.conditions?.length) {
        throw new Error("请完整填写结构化条件");
      }
      conditions = built.payload.conditions;
      builtName = built.name?.trim() || "";
      if (built.modification_suggestion && !base.modification_suggestion) {
        base.modification_suggestion = built.modification_suggestion;
      }
    } else if (area === "drawing_area") {
      const card = ensureRuleFormCardAliases();
      if (!$("rule-target-type")?.value) {
        throw new Error("请选择目标类型");
      }
      window.RuleEditorApi?.ensureDrawingRuleBody?.(card);
      window.FitToleranceRuleEditor?.bindTargetTypeListener?.(card);
      window.FitToleranceRuleEditor?.syncCardVisibility?.(card);
      let built = null;
      if (window.FitToleranceRuleEditor?.isFitToleranceTarget?.(card)) {
        built = window.FitToleranceRuleEditor.buildPayload(card, {
          name: base.name,
          review_area: area,
          drawing_formats: base.drawing_formats,
          rule_source: base.rule_source,
          severity: base.severity,
          modification_suggestion: base.modification_suggestion,
        });
        if (built?.error) {
          throw new Error(built.error);
        }
      } else if (window.RuleEditorApi?.buildRulePayload) {
        built = window.RuleEditorApi.buildRulePayload(card);
      }
      if (!built?.payload?.conditions?.length) {
        throw new Error("请完整填写结构化条件");
      }
      conditions = built.payload.conditions.map((c) => ({
        ...c,
        area: "drawing_area",
        schema_version: c.schema_version || 1,
      }));
      builtName = built.name?.trim() || "";
      if (built.modification_suggestion && !base.modification_suggestion) {
        base.modification_suggestion = built.modification_suggestion;
      }
      const dimId = conditions[0]?.dimensionType;
      if (dimId && typeof dimId === "string") {
        base.target_area_or_class = dimId;
      }
    } else {
      conditions = normalizeStructuredConditions(readRuleConditionsFromState(), area);
    }
    const resolvedName = readRuleNameFromForm() || builtName;
    return {
      ...base,
      name: resolvedName,
      conditions,
      audit_prompt: "",
      rule_type: isDrawing ? "KNOWN_ANNOTATION" : "TEXT_AREA",
      target_area_or_class: isDrawing
        ? (base.target_area_or_class ||
            inferDrawingTargetFromConditions(conditions) ||
            $("rule-target-type")?.value ||
            area)
        : area,
    };
  }

  const target = isDrawing ? readDrawingTargetFromForm([]) : area;
  const annotationType = isDrawing
    ? window.RuleEditorApi?.readAnnotationTypeFromCard?.(ensureRuleFormCardAliases())
    : null;
  return {
    ...base,
    rule_type: isDrawing ? "KNOWN_ANNOTATION" : "TEXT_AREA",
    target_area_or_class: target,
    audit_prompt: $("rule-prompt").value.trim(),
    ...(annotationType?.value ? { annotation_type: annotationType } : { annotation_type: null }),
  };
}

function validateRuleFormMetaFields() {
  if (!readRuleNameFromForm()) {
    throw new Error("请填写规则名称");
  }
  if (!readDrawingFormatsFromForm().length) {
    throw new Error("请至少选择一种适用图纸格式");
  }
  if (!$("rule-severity")?.value?.trim()) {
    throw new Error("请选择严重度");
  }
  if (!$("rule-review-area")?.value?.trim()) {
    throw new Error("请选择审查图纸区域");
  }
}

function validateRuleFormPayload(body) {
  if (body.rule_category === "structured") {
    const area = body.review_area || body.target_area_or_class;
    if (!supportsStructuredEntry(area)) {
      throw new Error("该区域不支持结构化录入，请改用自然语言规则");
    }
    if (!body.conditions?.length) {
      throw new Error("请至少添加一条结构化条件");
    }
    return;
  }
  if (!body.audit_prompt?.trim()) {
    throw new Error("请填写判定逻辑");
  }
  if (body.rule_type === "KNOWN_ANNOTATION") {
    const target = String(body.target_area_or_class || "").trim();
    if (!target) {
      throw new Error("绘图区规则请选择「目标类型」");
    }
    if (target === "drawing_area" || TEXT_AREA_TABS.has(target)) {
      throw new Error("绘图区规则的目标类型须从「目标类型」下拉中选择具体标注类别");
    }
    if (!validDrawingTargetIds().has(target)) {
      throw new Error(`无效的目标类型「${target}」，请重新选择`);
    }
  }
}

function validDrawingTargetIds() {
  const ids = new Set(annotationAttributeOptions().map((a) => a.id));
  (state.meta.legacy_detection_aliases || []).forEach((x) => ids.add(x.id));
  return ids;
}

function readDrawingTargetFromForm(conditions) {
  const fromSelect = ($("rule-target-type")?.value || "").trim();
  if (fromSelect) return fromSelect;
  return inferDrawingTargetFromConditions(conditions);
}

function inferDrawingTargetFromConditions(conditions) {
  for (const cond of conditions || []) {
    if (cond.area !== "drawing_area") continue;
    const property = String(cond.property || "").trim();
    if (property) return property;
    const payload = cond.drawing_payload && typeof cond.drawing_payload === "object"
      ? cond.drawing_payload
      : cond;
    const annotationId = String(
      payload.annotationType?.id || cond.annotationType?.id || "",
    ).trim();
    if (annotationId) return annotationId;
  }
  return "";
}

function packageNameById(packageId) {
  const pkg = state.rulePackages.find((p) => p.package_id === packageId);
  return pkg?.name || packageId;
}

function rulePackageIds(rule) {
  if (Array.isArray(rule?.package_ids) && rule.package_ids.length) {
    return rule.package_ids.map((x) => String(x || "").trim()).filter(Boolean);
  }
  const pid = String(rule?.package_id || "all_rules").trim() || "all_rules";
  return [pid];
}

function ruleInPackage(rule, packageId) {
  const pkg = String(packageId || "all_rules").trim() || "all_rules";
  if (pkg === "all_rules") return true;
  return rulePackageIds(rule).includes(pkg);
}

function packageNamesForRule(rule) {
  return rulePackageIds(rule).map((id) => packageNameById(id));
}

window.rulePackageIds = rulePackageIds;
window.packageNameById = packageNameById;

const RULE_PACKAGE_PREVIEW_MAX = 3;

function rulePackageDisplayItems(rule) {
  const ids = rulePackageIds(rule).filter((id) => id && id !== "all_rules");
  if (!ids.length) {
    return [{ id: "all_rules", name: packageNameById("all_rules") }];
  }
  return ids.map((id) => ({ id, name: packageNameById(id) }));
}

function formatRulePackagesPreview(rule, max = RULE_PACKAGE_PREVIEW_MAX) {
  const items = rulePackageDisplayItems(rule);
  const visible = items.slice(0, max);
  const hiddenCount = Math.max(0, items.length - visible.length);
  return { items, visible, hiddenCount, hasMore: hiddenCount > 0 };
}

function rulePackageBadgesCellHtml(rule) {
  const preview = formatRulePackagesPreview(rule);
  const badges = preview.visible
    .map(
      (item) =>
        `<span class="rule-pkg-badge" title="${escapeHtml(item.id)}">${escapeHtml(item.name)}</span>`,
    )
    .join("");
  const more =
    preview.hiddenCount > 0
      ? `<span class="rule-pkg-badge is-more" title="还有 ${preview.hiddenCount} 个规则包">…</span>`
      : "";
  const tip = preview.hasMore
    ? `共 ${preview.items.length} 个规则包，点击查看全部`
    : "点击查看关联规则包";
  return `<td class="col-package-source">
    <button type="button" class="rule-package-badges-btn" data-rule-packages="${escapeHtml(rule.rule_id)}" title="${escapeHtml(tip)}">
      <span class="rule-package-badges">${badges}${more}</span>
    </button>
  </td>`;
}

function openRulePackagesModal(rule) {
  const modal = $("rule-packages-modal");
  if (!modal || !rule) return;
  const title = $("rule-packages-modal-title");
  const list = $("rule-packages-modal-list");
  const name = String(rule.name || rule.rule_id || "未命名规则").trim();
  if (title) title.textContent = `关联规则包 · ${name}`;
  const items = rulePackageDisplayItems(rule);
  if (list) {
    list.innerHTML = items
      .map(
        (item) =>
          `<span class="nl-overlap-badge is-pkg" title="${escapeHtml(item.id)}">${escapeHtml(item.name)}</span>`,
      )
      .join("");
  }
  modal.classList.remove("hidden");
}

function closeRulePackagesModal() {
  $("rule-packages-modal")?.classList.add("hidden");
}

function isEditableRulePackage(pkg) {
  return !!(pkg && pkg.package_id !== "all_rules");
}

function isReportRerunEnabled() {
  return state.meta?.ui?.report_rerun_enabled === true;
}

async function loadRulePackages() {
  state.rulePackages = await api("/api/rule-packages");
  if (!state.rulePackages.some((p) => p.package_id === state.selectedPackageId)) {
    state.selectedPackageId = "all_rules";
  }
  renderRulePackages();
  fillStdPublishPackageSelect();
  $("job-rule-packages")?._refreshMenu?.();
  populateRerunPackageFilter();
  populateJobFilterSelects();
  if (state.jobs.length) renderJobs();
}

function renderRulePackages() {
  const box = $("rule-package-list");
  if (!box) return;
  box.innerHTML = "";
  state.rulePackages.forEach((pkg) => {
    const row = document.createElement("div");
    const pinned = pkg.package_id === "all_rules";
    row.className = `rule-package-item${pkg.package_id === state.selectedPackageId ? " active" : ""}${pinned ? " is-pinned" : " is-draggable"}`;
    row.dataset.packageId = pkg.package_id;
    if (!pinned) row.draggable = true;
    const icon = PACKAGE_ICONS[pkg.icon] || PACKAGE_ICONS.folder;
    const editable = isEditableRulePackage(pkg);
    row.innerHTML = `
      <button type="button" class="rule-package-select">
        <span class="rule-package-icon">${icon}</span>
        <span class="rule-package-name">${escapeHtml(pkg.name)}</span>
        ${pkg.builtin && pkg.package_id === "all_rules" ? '<span class="badge sm info">系统</span>' : ""}
      </button>
      ${pkg.package_id !== "all_rules" ? `
        <div class="rule-package-actions">
          <button type="button" class="rule-package-action" data-export="${escapeHtml(pkg.package_id)}" title="导出规则包">⇩</button>
          ${editable ? `
          <button type="button" class="rule-package-action" data-rename="${escapeHtml(pkg.package_id)}" title="重命名">✎</button>
          <button type="button" class="rule-package-action danger" data-delete="${escapeHtml(pkg.package_id)}" title="删除">×</button>` : ""}
        </div>` : ""}`;
    row.querySelector(".rule-package-select")?.addEventListener("click", () => {
      selectRulePackage(pkg.package_id);
    });
    row.querySelector("[data-export]")?.addEventListener("click", (e) => {
      e.stopPropagation();
      exportRulePackage(pkg).catch((err) => alert(err.message || "导出失败"));
    });
    row.querySelector("[data-rename]")?.addEventListener("click", (e) => {
      e.stopPropagation();
      renameRulePackage(pkg).catch((err) => alert(err.message));
    });
    row.querySelector("[data-delete]")?.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteRulePackage(pkg).catch((err) => alert(err.message));
    });
    if (!pinned) bindRulePackageDrag(row);
    else bindRulePackageDropTarget(row, { pinTop: true });
    box.appendChild(row);
  });
}

let _pkgDragId = "";

function clearRulePackageDragIndicators() {
  document.querySelectorAll(".rule-package-item.drag-over-above, .rule-package-item.drag-over-below, .rule-package-item.is-dragging")
    .forEach((el) => el.classList.remove("drag-over-above", "drag-over-below", "is-dragging"));
}

function bindRulePackageDropTarget(row, { pinTop = false } = {}) {
  row.addEventListener("dragover", (e) => {
    if (!_pkgDragId || _pkgDragId === row.dataset.packageId) return;
    e.preventDefault();
    if (pinTop) {
      row.classList.add("drag-over-below");
      row.classList.remove("drag-over-above");
      return;
    }
    const rect = row.getBoundingClientRect();
    const before = e.clientY < rect.top + rect.height / 2;
    row.classList.toggle("drag-over-above", before);
    row.classList.toggle("drag-over-below", !before);
  });
  row.addEventListener("dragleave", () => {
    row.classList.remove("drag-over-above", "drag-over-below");
  });
  row.addEventListener("drop", (e) => {
    e.preventDefault();
    const fromId = _pkgDragId || e.dataTransfer?.getData("text/plain") || "";
    const toId = row.dataset.packageId || "";
    const before = pinTop ? false : row.classList.contains("drag-over-above");
    clearRulePackageDragIndicators();
    if (!fromId || fromId === toId) return;
    if (pinTop || toId === "all_rules") {
      // 拖到「全部规则」下方 = 移到可排序列表最前
      const pkgs = (state.rulePackages || []).filter((p) => p.package_id !== "all_rules");
      const fromIdx = pkgs.findIndex((p) => p.package_id === fromId);
      if (fromIdx < 0) return;
      const [moved] = pkgs.splice(fromIdx, 1);
      pkgs.unshift(moved);
      const all = state.rulePackages.find((p) => p.package_id === "all_rules");
      state.rulePackages = all ? [all, ...pkgs] : pkgs;
      renderRulePackages();
      persistRulePackageOrder().catch((err) => alert(err.message || "保存规则包顺序失败"));
      return;
    }
    reorderRulePackagesLocal(fromId, toId, before);
  });
}

function bindRulePackageDrag(row) {
  row.addEventListener("dragstart", (e) => {
    if (e.target?.closest?.(".rule-package-actions")) {
      e.preventDefault();
      return;
    }
    _pkgDragId = row.dataset.packageId || "";
    row.classList.add("is-dragging");
    try {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", _pkgDragId);
    } catch (_) { /* ignore */ }
  });
  row.addEventListener("dragend", () => {
    _pkgDragId = "";
    clearRulePackageDragIndicators();
  });
  bindRulePackageDropTarget(row);
}

function reorderRulePackagesLocal(fromId, toId, placeBefore) {
  const pkgs = (state.rulePackages || []).filter((p) => p.package_id !== "all_rules");
  const fromIdx = pkgs.findIndex((p) => p.package_id === fromId);
  const toIdx = pkgs.findIndex((p) => p.package_id === toId);
  if (fromIdx < 0 || toIdx < 0) return;
  const [moved] = pkgs.splice(fromIdx, 1);
  let insertAt = pkgs.findIndex((p) => p.package_id === toId);
  if (insertAt < 0) return;
  if (!placeBefore) insertAt += 1;
  pkgs.splice(insertAt, 0, moved);
  const all = state.rulePackages.find((p) => p.package_id === "all_rules");
  state.rulePackages = all ? [all, ...pkgs] : pkgs;
  renderRulePackages();
  persistRulePackageOrder().catch((err) => alert(err.message || "保存规则包顺序失败"));
}

async function persistRulePackageOrder() {
  const ids = (state.rulePackages || [])
    .map((p) => p.package_id)
    .filter((id) => id && id !== "all_rules");
  state.rulePackages = await api("/api/rule-packages/reorder", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ package_ids: ids }),
  });
  renderRulePackages();
  fillStdPublishPackageSelect();
  $("job-rule-packages")?._refreshMenu?.();
  populateRerunPackageFilter();
  populateJobFilterSelects();
}

const RULE_PACKAGE_SIDEBAR_WIDTH_KEY = "di-rule-package-sidebar-width";
const RULE_PACKAGE_SIDEBAR_MIN = 180;
const RULE_PACKAGE_SIDEBAR_MAX = 480;

function applyRulePackageSidebarWidth(px) {
  const layout = $("rules-layout");
  if (!layout) return;
  const w = Math.max(RULE_PACKAGE_SIDEBAR_MIN, Math.min(RULE_PACKAGE_SIDEBAR_MAX, Math.round(px)));
  layout.style.setProperty("--rule-package-sidebar-width", `${w}px`);
  return w;
}

function initRulePackageSidebarResize() {
  const layout = $("rules-layout");
  const handle = $("rule-package-resizer");
  if (!layout || !handle || handle._resizeWired) return;
  handle._resizeWired = true;
  try {
    const saved = Number(localStorage.getItem(RULE_PACKAGE_SIDEBAR_WIDTH_KEY));
    if (Number.isFinite(saved) && saved > 0) applyRulePackageSidebarWidth(saved);
  } catch (_) { /* ignore */ }

  let startX = 0;
  let startW = 240;

  const onMove = (e) => {
    const dx = e.clientX - startX;
    applyRulePackageSidebarWidth(startW + dx);
  };
  const onUp = (e) => {
    layout.classList.remove("is-resizing-packages");
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    const w = applyRulePackageSidebarWidth(
      startW + (e.clientX - startX),
    );
    try {
      if (w) localStorage.setItem(RULE_PACKAGE_SIDEBAR_WIDTH_KEY, String(w));
    } catch (_) { /* ignore */ }
  };

  handle.addEventListener("pointerdown", (e) => {
    if (e.button != null && e.button !== 0) return;
    e.preventDefault();
    const cs = getComputedStyle(layout);
    const raw = cs.getPropertyValue("--rule-package-sidebar-width").trim() || "240px";
    startW = parseFloat(raw) || 240;
    startX = e.clientX;
    layout.classList.add("is-resizing-packages");
    try { handle.setPointerCapture?.(e.pointerId); } catch (_) { /* ignore */ }
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  });
}

async function renameRulePackage(pkg) {
  const name = await showPrompt("请输入新的规则包名称：", {
    title: "重命名规则包",
    defaultValue: pkg.name,
  });
  if (!name) return;
  await api(`/api/rule-packages/${encodeURIComponent(pkg.package_id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: name.trim() }),
  });
  await loadRulePackages();
  renderRulePackages();
  renderRules();
}

async function deleteRulePackage(pkg) {
  const rulesInPkg = state.rules.filter((r) => ruleInPackage(r, pkg.package_id));
  const hint = rulesInPkg.length
    ? `删除后，包内 ${rulesInPkg.length} 条规则将移至「全部规则」。`
    : "该规则包内暂无规则。";
  if (!(await showConfirm(`确认删除规则包「${truncateDisplayName(pkg.name)}」？${hint}`, { title: "删除规则包", danger: true, hint: pkg.name }))) {
    return;
  }
  await api(`/api/rule-packages/${encodeURIComponent(pkg.package_id)}`, { method: "DELETE" });
  if (state.selectedPackageId === pkg.package_id) {
    clearRuleSelection();
    state.selectedPackageId = "all_rules";
  }
  await loadRulePackages();
  await loadRules();
  renderRulePackages();
  renderRules();
}

async function createRulePackage() {
  const name = ($("rule-package-name")?.value || "").trim();
  if (!name) {
    alert("请输入规则包名称");
    return;
  }
  try {
    const pkg = await api("/api/rule-packages", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    $("rule-package-name").value = "";
    await loadRulePackages();
    selectRulePackage(pkg.package_id);
  } catch (e) {
    alert(e.message || "创建规则包失败");
  }
}

async function exportRulePackage(pkg) {
  if (!pkg?.package_id || pkg.package_id === "all_rules") {
    alert("请选择具体规则包再导出");
    return;
  }
  const res = await fetch(`/api/rule-packages/${encodeURIComponent(pkg.package_id)}/export`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "导出失败");
  }
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") || "";
  let filename = `${pkg.name || "rule-package"}.rules.zip`;
  const utfMatch = cd.match(/filename\*=UTF-8''([^;]+)/i);
  if (utfMatch) {
    try {
      filename = decodeURIComponent(utfMatch[1]);
    } catch {
      /* keep default */
    }
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function setupRulePackageImport() {
  const btn = $("btn-import-package");
  const input = $("rule-package-import-input");
  if (!btn || !input) return;
  btn.addEventListener("click", () => input.click());
  input.addEventListener("change", () => {
    const file = input.files?.[0];
    input.value = "";
    if (!file) return;
    importRulePackageFile(file).catch((err) => alert(err.message || "导入失败"));
  });
}

async function importRulePackageFile(file) {
  const fdPreview = new FormData();
  fdPreview.append("file", file, file.name);
  fdPreview.append("on_rule_id_conflict", "link");
  const previewRes = await fetch("/api/rule-packages/import/preview", { method: "POST", body: fdPreview });
  const preview = await previewRes.json().catch(() => ({}));
  if (!previewRes.ok) throw new Error(preview.detail || "预检失败");

  const s = preview.summary || {};
  const finalName = preview.package?.final_name || preview.package?.name || "导入包";
  const renamed =
    preview.package_action?.action === "rename"
      ? `\n包名冲突，将导入为「${finalName}」。`
      : "";
  const msg =
    `将导入规则包「${finalName}」共 ${preview.package?.rule_count ?? 0} 条规则。` +
    renamed +
    `\n新建 ${s.create || 0} · 重新挂接 ${s.link || 0} · 复制 ${s.copy || 0} · 跳过 ${s.skip || 0}` +
    `\n\n说明：已存在的规则默认重新挂到本包（适合删包后再导入）；出厂规则不会被覆盖。`;
  if (!(await showConfirm(msg, { title: "导入规则包" }))) return;

  const fd = new FormData();
  fd.append("file", file, file.name);
  fd.append("on_rule_id_conflict", "link");
  const res = await fetch("/api/rule-packages/import", { method: "POST", body: fd });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "导入失败");

  await loadRulePackages();
  await loadRules();
  const newId = data.package?.package_id;
  if (newId) selectRulePackage(newId);
  else {
    renderRulePackages();
    renderRules();
  }
  alert(`已导入规则包「${data.package?.name || finalName}」`);
}

function fillTargetSelect() {
  syncRuleReviewAreaUI();
}

function resetRuleForm() {
  if ($("rule-edit-id")) $("rule-edit-id").value = "";
  if ($("rule-form-title")) $("rule-form-title").textContent = "新建规则";
  if ($("rule-name")) $("rule-name").value = "";
  if ($("rule-review-area")) $("rule-review-area").value = "";
  if ($("rule-text-audit-grain")) $("rule-text-audit-grain").value = "area";
  if ($("rule-text-property")) {
    delete $("rule-text-property").dataset.desiredProperty;
    $("rule-text-property").innerHTML = '<option value="__all__">全部属性</option>';
    $("rule-text-property").value = "__all__";
  }
  try { setDrawingFormatsOnForm([...FORMAT_OPTIONS]); } catch (_) { /* ignore */ }
  if ($("rule-source")) $("rule-source").value = "";
  if ($("rule-prompt")) $("rule-prompt").value = "";
  try { clearRuleConditions(); } catch (_) { /* ignore */ }
  if ($("rule-modification-suggestion")) $("rule-modification-suggestion").value = "";
  if ($("rule-severity")) $("rule-severity").value = "";
  try {
    renderExistingReference(null);
    renderExistingExamples(null);
    resetReferenceRows();
    resetExampleRows();
  } catch (_) { /* ignore */ }
  const card = $("rule-form-card");
  // 先拆 NL 壳并清解析残留，避免下次「新建结构化」仍看到上次回填
  window.NlRuleEntry?.teardownDiNaturalLanguageShell?.(card);
  window.NlRuleEntry?.clearDiStructuredResiduals?.(card);
  setRuleEntryMode(state.ruleEntryMode || "natural_language", { lock: false });
}

function startEditRule(rule) {
  $("rule-edit-id").value = rule.rule_id;
  $("rule-form-title").textContent = "编辑规则";
  $("rule-name").value = rule.name;
  $("rule-prompt").value = rule.audit_prompt || "";
  const cat = ruleCategoryOf(rule);
  setRuleEntryMode(cat, { lock: true });
  if (cat === "structured") {
    // 条件回填在 syncStructured 之后由 Text/Drawing editor 处理
    clearRuleConditions();
  } else {
    clearRuleConditions();
  }
  $("rule-modification-suggestion").value = rule.modification_suggestion || "";
  $("rule-severity").value = rule.severity || "";
  setDrawingFormatsOnForm(rule.drawing_formats || ["PDF"]);
  if ($("rule-source")) $("rule-source").value = rule.rule_source || "industry_standard";
  const reviewArea = ruleReviewAreaFromRule(rule);
  $("rule-review-area").value = reviewArea;
  if ($("rule-text-audit-grain")) {
    const g = (rule.text_audit_grain === "item") ? "item" : "area";
    $("rule-text-audit-grain").value = g;
  }
  // 须在 syncRuleEntryModeUI 之前写入，避免其内部 sync 用上一条残留值发起异步填充
  if ($("rule-text-property")) {
    if (isPropertySelectableArea(reviewArea) && rule.text_audit_grain === "item") {
      $("rule-text-property").dataset.desiredProperty = rule.property || "__all__";
    } else {
      delete $("rule-text-property").dataset.desiredProperty;
      $("rule-text-property").innerHTML = '<option value="__all__">全部属性</option>';
      $("rule-text-property").value = "__all__";
    }
  }
  syncRuleEntryModeUI();
  if (reviewArea === "drawing_area") {
    const dimFromCond = (rule.conditions || []).find((c) => c?.dimensionType)?.dimensionType;
    const targetId =
      (typeof dimFromCond === "object" ? dimFromCond?.id : dimFromCond) ||
      rule.target_area_or_class ||
      "";
    if (cat !== "structured") {
      populateRuleTargetTypeSelect(targetId);
      $("rule-target-type").value = targetId;
    }
    $("rule-target").value = targetId || rule.target_area_or_class || "";
    if (cat !== "structured") {
      ensureLegacyTargetOption($("rule-target-type"), rule.target_area_or_class);
      const card = ensureRuleFormCardAliases();
      const subtypeValue =
        rule.annotation_type?.value ||
        rule.annotationType?.value ||
        "";
      window.RuleEditorApi?.syncNlSubtypeField?.(card, subtypeValue);
    }
  } else {
    $("rule-target").value = rule.target_area_or_class || reviewArea;
  }
  const editPkgs = rulePackageIds(rule);
  if (editPkgs.length) {
    state.selectedPackageId = editPkgs[0];
    renderRulePackages();
  }
  renderExistingReference(rule);
  renderExistingExamples(rule);
  resetReferenceRows();
  resetExampleRows();
  document.querySelector('[data-tab="rules"]')?.click();
  $("rule-form-title").textContent = `编辑规则 · ${packageNameById(rule.package_id || state.selectedPackageId || "all_rules")}`;
  openRuleFormModal();
  syncStructuredTextEditor();
  if (cat === "structured") {
    if (isTextStructuredArea(reviewArea)) {
      applyStructuredConditionsToTextEditor(rule.conditions || []);
    } else if (reviewArea === "drawing_area") {
      applyStructuredConditionsToDrawingEditor(rule.conditions || []);
    }
  } else {
    enhanceDiRuleFormCard();
  }
  // 壳层挂载后再强制回填一次，避免中间多次 sync 把审核字段冲成「全部属性」
  if (
    $("rule-text-property") &&
    isPropertySelectableArea(reviewArea) &&
    rule.text_audit_grain === "item"
  ) {
    const want = rule.property || "__all__";
    $("rule-text-property").dataset.desiredProperty = want;
    window.TextRuleEditor?.fillNlPropertySelect?.(
      $("rule-text-property"),
      reviewArea,
      want,
    );
  }
}

function ruleMatchesTargetFilter(rule, type, target) {
  if (rule.rule_type !== type) return false;
  if (rule.target_area_or_class === target) return true;
  const alias = (state.meta.legacy_detection_aliases || []).find((x) => x.id === rule.target_area_or_class);
  return !!(alias && alias.attribute_id === target);
}

function getFilteredRulesByFilter(rules, filter) {
  const f = filter || "all";
  if (f === "all") return rules;
  const sep = f.indexOf(":");
  if (sep >= 0) {
    const type = f.slice(0, sep);
    const target = f.slice(sep + 1);
    return rules.filter((r) => ruleMatchesTargetFilter(r, type, target));
  }
  return rules.filter((r) => r.rule_type === f);
}

function sortFilteredRules(rules) {
  const sort = state.ruleListSort || "default";
  const list = [...rules];
  if (sort === "default") {
    const pkg = state.selectedPackageId || "all_rules";
    const available = list.map((r) => r.rule_id);
    const order = mergeRuleOrder(state.ruleOrders?.[pkg] || [], available);
    const idx = new Map(order.map((id, i) => [id, i]));
    list.sort((a, b) => (idx.get(a.rule_id) ?? 0) - (idx.get(b.rule_id) ?? 0));
    return list;
  }
  const cmpStr = (a, b) => String(a || "").localeCompare(String(b || ""), "zh-CN");
  if (sort === "name_asc") list.sort((a, b) => cmpStr(a.name, b.name));
  else if (sort === "name_desc") list.sort((a, b) => cmpStr(b.name, a.name));
  else if (sort === "source_asc") {
    list.sort((a, b) => cmpStr(ruleSourceLabel(a.rule_source), ruleSourceLabel(b.rule_source)));
  } else if (sort === "enabled_desc") {
    list.sort((a, b) => Number(b.enabled !== false) - Number(a.enabled !== false));
  } else if (sort === "enabled_asc") {
    list.sort((a, b) => Number(a.enabled !== false) - Number(b.enabled !== false));
  }
  return list;
}

function getFilteredRules() {
  let rules = [...state.rules];
  const pkg = state.selectedPackageId || "all_rules";
  if (pkg !== "all_rules") {
    rules = rules.filter((r) => ruleInPackage(r, pkg));
  }
  const area = state.ruleAreaFilter || "all";
  if (area !== "all") {
    if (area === "drawing_area") {
      rules = rules.filter((r) => {
        const ra = r.review_area || (r.rule_type === "KNOWN_ANNOTATION" ? "drawing_area" : "");
        return ra === "drawing_area" || r.rule_type === "KNOWN_ANNOTATION";
      });
      const target = state.ruleTargetFilter;
      if (target) {
        rules = rules.filter((r) => {
          if (ruleCategoryOf(r) === "structured") {
            return (r.conditions || []).some((c) => {
              const dim = c.dimensionType?.id || c.dimensionType || "";
              return dim === target || c.property === target;
            });
          }
          return ruleMatchesTargetFilter(r, "KNOWN_ANNOTATION", target);
        });
      }
    } else {
      rules = rules.filter((r) => {
        const ra = r.review_area || r.target_area_or_class;
        return ra === area || (r.rule_type === "TEXT_AREA" && r.target_area_or_class === area);
      });
    }
  }
  const format = state.ruleFormatFilter || "all";
  if (format !== "all") {
    rules = rules.filter((r) => (r.drawing_formats || []).includes(format));
  }
  const enabled = state.ruleEnabledFilter || "all";
  if (enabled === "enabled") {
    rules = rules.filter((r) => r.enabled !== false);
  } else if (enabled === "disabled") {
    rules = rules.filter((r) => r.enabled === false);
  }
  const source = state.ruleSourceFilter || "all";
  if (source !== "all") {
    rules = rules.filter((r) => (r.rule_source || "") === source);
  }
  const category = state.ruleCategoryFilter || "all";
  if (category !== "all") {
    rules = rules.filter((r) => ruleCategoryOf(r) === category);
  }
  return sortFilteredRules(rules);
}

function updateRulesBatchDeleteBtn() {
  updateRuleActionButtons();
}

function syncRuleListSelectAllCheckbox() {
  const all = $("rule-list-select-all");
  if (!all) return;
  const filtered = getFilteredRules();
  if (!filtered.length) {
    all.checked = false;
    all.indeterminate = false;
    return;
  }
  const n = filtered.filter((r) => state.selectedRuleIds.has(r.rule_id)).length;
  all.checked = n === filtered.length;
  all.indeterminate = n > 0 && n < filtered.length;
}

function buildRuleDeleteConfirmExtraHtml(ruleIds) {
  const rules = ruleIds
    .map((id) => state.rules.find((r) => r.rule_id === id))
    .filter(Boolean);
  if (!rules.length) return "";
  const items = rules
    .map((rule) => {
      const name = escapeHtml(String(rule.name || rule.rule_id || "未命名规则").trim());
      const badges = rulePackageDisplayItems(rule)
        .map(
          (item) =>
            `<span class="nl-overlap-badge is-pkg" title="${escapeHtml(item.id)}">${escapeHtml(item.name)}</span>`,
        )
        .join("");
      return `<div class="rule-delete-confirm-item">
        <div class="rule-delete-confirm-name">${name}</div>
        <div class="rule-delete-confirm-packages">${badges || '<span class="muted sm">（无关联规则包）</span>'}</div>
      </div>`;
    })
    .join("");
  return `<div class="rule-delete-confirm-list">${items}</div>`;
}

async function batchDeleteRules() {
  const ids = [...state.selectedRuleIds];
  if (!ids.length) return;
  const msg =
    `确认从系统中彻底删除选中的 ${ids.length} 条规则？\n`
    + "该操作会同时从所有规则包中移除这些规则，且不可恢复。";
  const extraHtml = buildRuleDeleteConfirmExtraHtml(ids);
  if (!(await showConfirm(msg, { title: "删除规则", danger: true, confirmText: "删除规则", extraHtml }))) return;
  await api("/api/rules/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rule_ids: ids }),
  });
  ids.forEach((id) => state.selectedRuleIds.delete(id));
  if (ids.includes($("rule-edit-id").value)) resetRuleForm();
  await loadRules();
}

async function batchRemoveRulesFromPackage() {
  const ids = [...state.selectedRuleIds];
  const pkg = state.selectedPackageId || "all_rules";
  if (!ids.length || pkg === "all_rules") return;
  const msg =
    `确认从「${packageNameById(pkg)}」移除选中的 ${ids.length} 条规则？\n`
    + "规则仍保留在系统中及其他规则包内。";
  if (!(await showConfirm(msg, { title: "移除规则", confirmText: "移除规则" }))) return;
  await api("/api/rules/remove-from-package", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rule_ids: ids, package_id: pkg }),
  });
  ids.forEach((id) => state.selectedRuleIds.delete(id));
  await loadRules();
}

async function toggleRuleEnabled(ruleId, enabled) {
  await api(`/api/rules/${ruleId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
  const idx = state.rules.findIndex((r) => r.rule_id === ruleId);
  if (idx >= 0) state.rules[idx].enabled = enabled;
  renderRules();
  fillJobRuleSelect();
}

function fillRulePackageSelect(selectId, { preferPackageId } = {}) {
  const sel = $(selectId);
  if (!sel) return null;
  sel.innerHTML = "";
  state.rulePackages
    .filter((p) => p.package_id !== "all_rules")
    .forEach((p) => {
      const o = document.createElement("option");
      o.value = p.package_id;
      o.textContent = p.name;
      sel.appendChild(o);
    });
  if (!sel.options.length) return sel;
  const prefer = preferPackageId || state.selectedPackageId || "";
  if (prefer && prefer !== "all_rules" && [...sel.options].some((o) => o.value === prefer)) {
    sel.value = prefer;
  }
  return sel;
}

function collectRuleMoveSelection() {
  const ids = [...state.selectedRuleIds];
  const packageIds = Array.from(
    document.querySelectorAll("#rule-move-target-packages [data-move-pkg-check]:checked"),
  ).map((el) => el.value);
  const cur = state.selectedPackageId || "all_rules";
  const keep = $("rule-move-keep-current")?.checked !== false;
  return { ids, packageIds, cur, keep };
}

function analyzeRuleMoveDuplicates(ruleIds, packageIds) {
  const overlaps = [];
  (ruleIds || []).forEach((rid) => {
    const rule = state.rules.find((r) => r.rule_id === rid);
    if (!rule) return;
    const dupPkgIds = (packageIds || []).filter((pid) => ruleInPackage(rule, pid));
    if (dupPkgIds.length) {
      overlaps.push({ rule, packageIds: dupPkgIds });
    }
  });
  return overlaps;
}

function updateRuleMoveModalHint() {
  const hint = $("rule-move-hint");
  if (!hint) return;
  const { ids, packageIds, cur, keep } = collectRuleMoveSelection();
  if (!packageIds.length) {
    hint.classList.add("hidden");
    hint.innerHTML = "";
    return;
  }
  const overlaps = analyzeRuleMoveDuplicates(ids, packageIds);
  if (!overlaps.length) {
    hint.classList.add("hidden");
    hint.innerHTML = "";
    return;
  }
  const pairCount = overlaps.reduce((n, item) => n + item.packageIds.length, 0);
  const lines = overlaps.slice(0, 6).map(({ rule, packageIds: pids }) => {
    const pkgNames = pids.map((id) => packageNameById(id)).join("、");
    return `<li>「${escapeHtml(rule.name || rule.rule_id)}」已在：${escapeHtml(pkgNames)}</li>`;
  });
  const more =
    overlaps.length > 6
      ? `<li class="muted">… 另有 ${overlaps.length - 6} 条规则存在相同情况</li>`
      : "";
  const removeNote =
    !keep && cur !== "all_rules"
      ? `<div class="rule-move-hint-foot">未勾选「保留在当前规则包」时，仍会从「${escapeHtml(packageNameById(cur))}」移除。</div>`
      : "";
  hint.innerHTML = `
    <div class="rule-move-hint-title">部分目标包已包含所选规则（${pairCount} 组重复关联）</div>
    <ul class="rule-move-hint-list">${lines.join("")}${more}</ul>
    <div class="rule-move-hint-foot">重复存入不会新建规则，也不会改变已有规则内容；确认后将跳过上述重复关联。</div>
    ${removeNote}`;
  hint.classList.remove("hidden");
}

function renderRuleMovePackageChecklist() {
  const box = $("rule-move-target-packages");
  if (!box) return;
  box.innerHTML = "";
  const pkgs = (state.rulePackages || []).filter((p) => p.package_id !== "all_rules");
  if (!pkgs.length) {
    box.innerHTML = `<p class="muted sm">暂无可选规则包，请先新建规则包</p>`;
    return;
  }
  pkgs.forEach((p) => {
    const label = document.createElement("label");
    label.className = "rule-package-check-item";
    label.innerHTML = `<input type="checkbox" value="${escapeHtml(p.package_id)}" data-move-pkg-check /> ${escapeHtml(p.name || p.package_id)}`;
    box.appendChild(label);
  });
  box.querySelectorAll("[data-move-pkg-check]").forEach((cb) => {
    cb.addEventListener("change", updateRuleMoveModalHint);
  });
}

function openRuleMoveModal() {
  const ids = [...state.selectedRuleIds];
  if (!ids.length) return;
  renderRuleMovePackageChecklist();
  const keepWrap = $("rule-move-keep-wrap");
  const cur = state.selectedPackageId || "all_rules";
  if (keepWrap) keepWrap.classList.toggle("hidden", cur === "all_rules");
  const keep = $("rule-move-keep-current");
  if (keep) keep.checked = cur !== "all_rules";
  if (!$("rule-move-target-packages")?.querySelector("[data-move-pkg-check]")) {
    alert("暂无可选规则包，请先新建规则包");
    return;
  }
  updateRuleMoveModalHint();
  $("rule-move-modal")?.classList.remove("hidden");
}

function closeRuleMoveModal() {
  $("rule-move-modal")?.classList.add("hidden");
  $("rule-move-hint")?.classList.add("hidden");
}

async function confirmRuleMove() {
  const { ids, packageIds, cur, keep } = collectRuleMoveSelection();
  if (!ids.length || !packageIds.length) {
    alert("请至少选择一个目标规则包");
    return;
  }
  const overlaps = analyzeRuleMoveDuplicates(ids, packageIds);
  const allDup =
    ids.length > 0
    && ids.every((rid) => {
      const rule = state.rules.find((r) => r.rule_id === rid);
      return rule && packageIds.every((pid) => ruleInPackage(rule, pid));
    });
  const willRemoveFromCurrent = !keep && cur !== "all_rules";
  if (allDup && !willRemoveFromCurrent) {
    const names = packageIds.map((id) => packageNameById(id)).join("、");
    const ok = await showConfirm(
      `所选 ${ids.length} 条规则已全部存在于目标包（${names}）中。\n重复存入不会产生新变化，是否仍要确认？`,
      { title: "目标包已包含规则", confirmText: "仍要确认" },
    );
    if (!ok) return;
  }
  await api("/api/rules/add-to-packages", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      rule_ids: ids,
      package_ids: packageIds,
      keep_in_current_packages: keep,
      current_package_id: cur !== "all_rules" ? cur : null,
    }),
  });
  closeRuleMoveModal();
  state.selectedRuleIds.clear();
  await loadRules();
  const names = packageIds.map((id) => packageNameById(id)).join("、");
  const dupCount = overlaps.reduce((n, item) => n + item.packageIds.length, 0);
  if (dupCount > 0) {
    alert(`操作已完成。${dupCount} 组目标包关联已存在并已跳过；其余变更已应用到：${names}`);
  } else {
    alert(`已将 ${ids.length} 条规则存入：${names}`);
  }
}

function openRuleCopyModal() {
  const ids = [...state.selectedRuleIds];
  if (!ids.length) return;
  const sel = fillRulePackageSelect("rule-copy-target-package", {
    preferPackageId: state.selectedPackageId,
  });
  if (!sel?.options?.length) {
    alert("暂无可选规则包，请先新建规则包");
    return;
  }
  $("rule-copy-modal")?.classList.remove("hidden");
}

function closeRuleCopyModal() {
  $("rule-copy-modal")?.classList.add("hidden");
}

async function confirmRuleCopy() {
  const ids = [...state.selectedRuleIds];
  const packageId = $("rule-copy-target-package")?.value;
  if (!ids.length || !packageId) return;
  const result = await api("/api/rules/copy-to-package", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rule_ids: ids, package_id: packageId }),
  });
  closeRuleCopyModal();
  state.selectedRuleIds.clear();
  await loadRules();
  const n = Number(result?.copied ?? ids.length) || ids.length;
  alert(`已复制 ${n} 条规则到「${packageNameById(packageId)}」`);
}

function fillAddExistingPackageSelect() {
  const sel = $("rule-add-existing-source-package");
  if (!sel) return null;
  const targetPkg = state.selectedPackageId || "all_rules";
  sel.innerHTML = "";
  state.rulePackages
    .filter((p) => p.package_id !== targetPkg)
    .forEach((p) => {
      const o = document.createElement("option");
      o.value = p.package_id;
      o.textContent = p.name;
      sel.appendChild(o);
    });
  return sel;
}

function renderAddExistingRuleList() {
  const box = $("rule-add-existing-list");
  if (!box) return;
  const sourcePkg = $("rule-add-existing-source-package")?.value || "";
  const q = ($("rule-add-existing-search")?.value || "").trim().toLowerCase();
  box.innerHTML = "";
  if (!sourcePkg) {
    box.innerHTML = `<p class="muted sm">请先选择来源规则包</p>`;
    syncAddExistingConfirmEnabled();
    return;
  }
  let rules = state.rules.filter((r) => ruleInPackage(r, sourcePkg));
  if (q) {
    rules = rules.filter((r) => {
      const name = String(r.name || "").toLowerCase();
      const logic = String(ruleLogicSummary(r) || "").toLowerCase();
      return name.includes(q) || logic.includes(q);
    });
  }
  if (!rules.length) {
    box.innerHTML = `<p class="muted sm">该规则包下暂无匹配规则</p>`;
    syncAddExistingConfirmEnabled();
    return;
  }
  rules.forEach((r) => {
    const cat = ruleCategoryOf(r);
    const catLabel = ruleCategoryLabel(cat);
    const logic = ruleLogicSummary(r) || "—";
    const row = document.createElement("label");
    row.className = "rule-add-existing-item";
    row.innerHTML = `
      <input type="checkbox" value="${escapeHtml(r.rule_id)}" data-add-existing-check />
      <span class="rule-add-existing-body">
        <span class="rule-add-existing-name">
          <strong>${escapeHtml(r.name || r.rule_id)}</strong>
          <span class="badge sm ${cat === "structured" ? "category-structured" : "category-nl"}">${escapeHtml(catLabel)}</span>
        </span>
        <span class="rule-add-existing-logic muted sm" title="${escapeHtml(logic)}">${escapeHtml(logic)}</span>
      </span>`;
    box.appendChild(row);
  });
  box.querySelectorAll("[data-add-existing-check]").forEach((cb) => {
    cb.addEventListener("change", syncAddExistingConfirmEnabled);
  });
  syncAddExistingConfirmEnabled();
}

function syncAddExistingConfirmEnabled() {
  const n = document.querySelectorAll("#rule-add-existing-list [data-add-existing-check]:checked").length;
  $("btn-rule-add-existing-confirm")?.toggleAttribute("disabled", n === 0);
  const tip = $("rule-add-existing-selected-tip");
  if (tip) tip.textContent = n ? `已选 ${n} 条` : "";
}

function openRuleAddExistingModal() {
  const targetPkg = state.selectedPackageId || "all_rules";
  if (targetPkg === "all_rules") {
    alert("请先进入某个规则包，再添加已有规则");
    return;
  }
  const sel = fillAddExistingPackageSelect();
  if (!sel?.options?.length) {
    alert("暂无其他规则包可供选择");
    return;
  }
  const title = $("rule-add-existing-title");
  if (title) title.textContent = `添加已有规则 · ${packageNameById(targetPkg)}`;
  if ($("rule-add-existing-search")) $("rule-add-existing-search").value = "";
  renderAddExistingRuleList();
  $("rule-add-existing-modal")?.classList.remove("hidden");
}

function closeRuleAddExistingModal() {
  $("rule-add-existing-modal")?.classList.add("hidden");
}

async function confirmRuleAddExisting() {
  const targetPkg = state.selectedPackageId || "all_rules";
  if (targetPkg === "all_rules") return;
  const ids = Array.from(
    document.querySelectorAll("#rule-add-existing-list [data-add-existing-check]:checked"),
  ).map((cb) => cb.value);
  if (!ids.length) return;
  const toLink = ids.filter((rid) => {
    const rule = state.rules.find((r) => r.rule_id === rid);
    return rule && !ruleInPackage(rule, targetPkg);
  });
  if (!toLink.length) {
    alert("所选规则已在当前规则包中");
    return;
  }
  await api("/api/rules/add-to-packages", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      rule_ids: toLink,
      package_ids: [targetPkg],
      keep_in_current_packages: true,
      current_package_id: targetPkg,
    }),
  });
  closeRuleAddExistingModal();
  await loadRules();
  alert(`已将 ${toLink.length} 条规则关联到「${packageNameById(targetPkg)}」`);
}

function startNewRuleInPackage(entryMode = "natural_language") {
  state.ruleEntryMode = entryMode === "structured" ? "structured" : "natural_language";
  resetRuleForm();
  setRuleEntryMode(state.ruleEntryMode, { lock: false });
  const label = state.ruleEntryMode === "structured" ? "新建结构化规则" : "新建自然语言规则";
  $("rule-form-title").textContent = `${label} · ${packageNameById(state.selectedPackageId || "all_rules")}`;
  openRuleFormModal();
  syncStructuredTextEditor();
  enhanceDiRuleFormCard();
}

function startEditSelectedRule() {
  const ids = [...state.selectedRuleIds];
  if (ids.length !== 1) {
    alert("请选中一条规则后再修改");
    return;
  }
  const rule = state.rules.find((r) => r.rule_id === ids[0]);
  if (rule) startEditRule(rule);
}

function renderRules() {
  const tbody = $("rule-list");
  if (!tbody) return;
  tbody.innerHTML = "";
  const filtered = getFilteredRules();
  const columns = getVisibleRulesColumns();
  const canDragRows = (state.ruleListSort || "default") === "default";
  renderRulesTableHead();
  updateRulesTableHeader();
  if (!filtered.length) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td colspan="${columns.length}" class="muted rules-empty">暂无规则</td>`;
    tbody.appendChild(tr);
    updateRuleActionButtons();
    syncRuleListSelectAllCheckbox();
    return;
  }
  filtered.forEach((r) => {
    const tr = document.createElement("tr");
    tr.className =
      "rule-row" +
      (state.selectedRuleIds.has(r.rule_id) ? " is-selected" : "") +
      (canDragRows ? " is-draggable" : "");
    tr.dataset.ruleId = r.rule_id;
    if (canDragRows) {
      tr.draggable = true;
      tr.title = "拖拽可调整规则顺序（排序需为「默认」）";
    }
    const checked = state.selectedRuleIds.has(r.rule_id) ? "checked" : "";
    tr.innerHTML = columns.map((col) => ruleTableCellHtml(col.id, r, checked)).join("");
    tbody.appendChild(tr);
  });
  const setRuleSelected = (id, selected) => {
    if (!id) return;
    if (selected) state.selectedRuleIds.add(id);
    else state.selectedRuleIds.delete(id);
    const row = tbody.querySelector(`tr.rule-row[data-rule-id="${CSS.escape(id)}"]`);
    if (row) {
      row.classList.toggle("is-selected", selected);
      const cb = row.querySelector("[data-rule-check]");
      if (cb) cb.checked = selected;
    }
    updateRuleActionButtons();
    syncRuleListSelectAllCheckbox();
  };
  tbody.querySelectorAll("[data-rule-check]").forEach((cb) => {
    cb.addEventListener("click", (e) => e.stopPropagation());
    cb.addEventListener("change", () => {
      setRuleSelected(cb.dataset.ruleCheck, cb.checked);
    });
  });
  tbody.querySelectorAll("tr.rule-row").forEach((tr) => {
    tr.addEventListener("click", (e) => {
      if (tr._ruleRowDidDrag) {
        tr._ruleRowDidDrag = false;
        return;
      }
      // 启用开关 / 缩略图灯箱等交互控件不触发行选中
      if (
        e.target.closest(
          "label.switch, [data-rule-enabled], .rule-list-ex-thumb, .rule-package-badges-btn, a, button, input",
        )
      ) {
        return;
      }
      const id = tr.dataset.ruleId;
      if (!id) return;
      setRuleSelected(id, !state.selectedRuleIds.has(id));
    });
  });
  tbody.querySelectorAll("[data-rule-enabled]").forEach((cb) => {
    cb.addEventListener("click", (e) => e.stopPropagation());
    cb.addEventListener("change", () => {
      toggleRuleEnabled(cb.dataset.ruleEnabled, cb.checked).catch((e) => {
        cb.checked = !cb.checked;
        alert(e.message || "更新失败");
      });
    });
  });
  if (canDragRows) bindRuleRowDrag(tbody);
  updateRuleActionButtons();
  syncRuleListSelectAllCheckbox();
  tbody.querySelectorAll(".rule-list-ex-thumb").forEach((img) => {
    bindThumbLightbox(img, img.title || img.alt || "");
  });
  tbody.querySelectorAll(".rule-std-source-thumb").forEach((img) => {
    bindThumbLightbox(img, img.title || img.alt || "");
  });
  tbody.querySelectorAll("[data-rule-packages]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const rule = state.rules.find((r) => r.rule_id === btn.dataset.rulePackages);
      if (rule) openRulePackagesModal(rule);
    });
  });
  renderJobRuleCategoryPicker();
  fillJobRuleSelect();
  populateRerunRuleFilters();
}

let _ruleRowDragId = "";

function clearRuleRowDragIndicators(root) {
  const scope = root || document;
  scope.querySelectorAll(".rule-row.drag-over-above, .rule-row.drag-over-below, .rule-row.is-dragging")
    .forEach((el) => el.classList.remove("drag-over-above", "drag-over-below", "is-dragging"));
}

function bindRuleRowDrag(tbody) {
  if (!tbody || tbody._ruleRowDragWired) return;
  tbody._ruleRowDragWired = true;

  tbody.addEventListener("dragstart", (e) => {
    const tr = e.target?.closest?.("tr.rule-row");
    if (!tr || !tbody.contains(tr) || !tr.draggable) return;
    if (e.target.closest("input, button, a, label.switch, .rule-list-ex-thumb")) {
      e.preventDefault();
      return;
    }
    _ruleRowDragId = tr.dataset.ruleId || "";
    tr.classList.add("is-dragging");
    tr._ruleRowDidDrag = false;
    try {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", _ruleRowDragId);
    } catch (_) { /* ignore */ }
  });

  tbody.addEventListener("dragend", () => {
    _ruleRowDragId = "";
    clearRuleRowDragIndicators(tbody);
  });

  tbody.addEventListener("dragover", (e) => {
    const tr = e.target?.closest?.("tr.rule-row");
    if (!tr || !tbody.contains(tr) || !_ruleRowDragId) return;
    if (_ruleRowDragId === tr.dataset.ruleId) return;
    e.preventDefault();
    const rect = tr.getBoundingClientRect();
    const before = e.clientY < rect.top + rect.height / 2;
    tbody.querySelectorAll("tr.rule-row").forEach((row) => {
      row.classList.toggle("drag-over-above", row === tr && before);
      row.classList.toggle("drag-over-below", row === tr && !before);
    });
  });

  tbody.addEventListener("drop", (e) => {
    const tr = e.target?.closest?.("tr.rule-row");
    if (!tr || !tbody.contains(tr)) return;
    e.preventDefault();
    const fromId = _ruleRowDragId || e.dataTransfer?.getData("text/plain") || "";
    const toId = tr.dataset.ruleId || "";
    const before = tr.classList.contains("drag-over-above");
    const dragged = tbody.querySelector(`tr.rule-row[data-rule-id="${CSS.escape(fromId)}"]`);
    if (dragged) dragged._ruleRowDidDrag = true;
    clearRuleRowDragIndicators(tbody);
    _ruleRowDragId = "";
    if (!fromId || !toId || fromId === toId) return;
    reorderRulesLocal(fromId, toId, before);
  });
}

function packageRuleIdsForOrder(packageId) {
  const pkg = packageId || "all_rules";
  if (pkg === "all_rules") return (state.rules || []).map((r) => r.rule_id);
  return (state.rules || [])
    .filter((r) => ruleInPackage(r, pkg))
    .map((r) => r.rule_id);
}

function mergeRuleOrder(preferred, available) {
  const avail = new Set(available);
  const out = [];
  const seen = new Set();
  (preferred || []).forEach((id) => {
    if (!id || seen.has(id) || !avail.has(id)) return;
    out.push(id);
    seen.add(id);
  });
  available.forEach((id) => {
    if (!id || seen.has(id)) return;
    out.push(id);
    seen.add(id);
  });
  return out;
}

function reorderRulesLocal(fromId, toId, placeBefore) {
  const pkg = state.selectedPackageId || "all_rules";
  const available = packageRuleIdsForOrder(pkg);
  let order = mergeRuleOrder(state.ruleOrders?.[pkg] || [], available);
  const fromIdx = order.indexOf(fromId);
  const toIdx = order.indexOf(toId);
  if (fromIdx < 0 || toIdx < 0) return;
  const [moved] = order.splice(fromIdx, 1);
  let insertAt = order.indexOf(toId);
  if (insertAt < 0) return;
  if (!placeBefore) insertAt += 1;
  order.splice(insertAt, 0, moved);
  if (!state.ruleOrders) state.ruleOrders = {};
  state.ruleOrders[pkg] = order;
  // 同步 state.rules 中 all_rules 视图顺序，便于其它列表即时反映
  if (pkg === "all_rules") {
    const byId = new Map((state.rules || []).map((r) => [r.rule_id, r]));
    state.rules = order.map((id) => byId.get(id)).filter(Boolean)
      .concat((state.rules || []).filter((r) => !order.includes(r.rule_id)));
  }
  renderRules();
  persistRuleOrder(pkg, order).catch((err) => alert(err.message || "保存规则顺序失败"));
}

async function persistRuleOrder(packageId, ruleIds) {
  const res = await api("/api/rules/reorder", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      package_id: packageId || "all_rules",
      rule_ids: ruleIds,
    }),
  });
  state.ruleOrders = res?.by_package || state.ruleOrders || {};
}

function renderRuleCheckboxList(containerId, { selectedIds = null, defaultAll = true } = {}) {
  const box = $(containerId);
  if (!box) return;
  box.innerHTML = "";
  let enabled = enabledRules();
  if (containerId === "job-rule-checkboxes") {
    const catKeys = getJobVisibleCategoryKeys();
    if (catKeys.length) {
      const idSet = new Set();
      catKeys.forEach((key) => rulesForCategoryKey(key).forEach((r) => idSet.add(r.rule_id)));
      enabled = enabled.filter((r) => idSet.has(r.rule_id));
    }
  } else if (containerId === "rerun-rule-checkboxes") {
    enabled = getRerunFilteredRules();
  }
  const selected = selectedIds ? new Set(selectedIds) : null;
  if (!enabled.length) {
    const p = document.createElement("p");
    p.className = "muted sm";
    p.textContent =
      containerId === "job-rule-checkboxes" && !getJobVisibleCategoryKeys().length
        ? "请在上方勾选类别，将自动选中并展示对应规则"
        : containerId === "rerun-rule-checkboxes"
          ? "当前筛选条件下无可用规则"
          : "无可用规则";
    box.appendChild(p);
    return;
  }
  enabled.forEach((r) => {
    const label = document.createElement("label");
    label.className = "rule-check-item";
    const checked = selected ? selected.has(r.rule_id) : defaultAll;
    const showTarget = containerId === "job-rule-checkboxes" || containerId === "rerun-rule-checkboxes";
    const targetNote = showTarget ? ` · ${targetDisplayLabel(r)}` : "";
    const packageNote = containerId === "rerun-rule-checkboxes"
      ? ` · ${packageNameById(r.package_id || "all_rules")}`
      : "";
    label.innerHTML = `
      <input type="checkbox" value="${escapeHtml(r.rule_id)}" ${checked ? "checked" : ""} />
      <span class="rule-check-text">${ruleNameTipHtml(r.rule_id, r.name)} <span class="muted">(${ruleTypeLabel(r.rule_type, r)}${escapeHtml(targetNote)}${escapeHtml(packageNote)})</span></span>`;
    bindRulePromptTooltips(label);
    box.appendChild(label);
  });
  if (containerId === "job-rule-checkboxes") {
    syncJobCategoryCheckboxes();
  }
}

function getCheckedRuleIds(containerId) {
  if (containerId === "job-rule-checkboxes") {
    if (!state.jobSelectedRuleIds) state.jobSelectedRuleIds = new Set();
    return [...state.jobSelectedRuleIds];
  }
  const box = $(containerId);
  if (!box) return [];
  return Array.from(box.querySelectorAll('input[type="checkbox"]:checked')).map((cb) => cb.value);
}

function setRuleCheckboxAll(containerId, checked) {
  const box = $(containerId);
  if (!box) return;
  box.querySelectorAll('input[type="checkbox"]').forEach((cb) => { cb.checked = checked; });
}

function setRuleCheckboxByType(containerId, ruleType, checked) {
  const box = $(containerId);
  if (!box) return;
  state.rules.filter((r) => r.enabled !== false && r.rule_type === ruleType).forEach((r) => {
    const cb = box.querySelector(`input[type="checkbox"][value="${r.rule_id}"]`);
    if (cb) cb.checked = checked;
  });
}

function syncRuleSelectAllCheckbox(containerId, selectAllId) {
  const box = $(containerId);
  const all = $(selectAllId);
  if (!box || !all) return;
  const boxes = box.querySelectorAll('input[type="checkbox"]');
  if (!boxes.length) {
    all.checked = false;
    all.indeterminate = false;
    return;
  }
  const n = Array.from(boxes).filter((cb) => cb.checked).length;
  all.checked = n === boxes.length;
  all.indeterminate = n > 0 && n < boxes.length;
}

function fillJobRuleSelect() {
  if (!state.jobSelectedRuleIds) state.jobSelectedRuleIds = new Set();
  renderRuleCheckboxList("job-rule-checkboxes", {
    defaultAll: false,
    selectedIds: [...state.jobSelectedRuleIds],
  });
}

function fillRerunRuleSelect(job) {
  state.rerunSelectedRuleIds = new Set(job?.rule_ids || []);
  populateRerunPackageFilter();
  $("rerun-rule-packages")?._setPackageIds?.(defaultRerunPackageIds(job));
  if ($("rerun-filter-area")) $("rerun-filter-area").value = "all";
  populateRerunTargetFilter();
  syncRerunFilterUI();
  renderRerunRuleList(job);
}

function lookupPackageIdForRule(ruleId, job) {
  const rule = state.rules.find((r) => r.rule_id === ruleId);
  if (rule?.package_id) return rule.package_id;
  if (job?.package_ids?.length === 1) return job.package_ids[0];
  return "all_rules";
}

function groupResultsByPackage(job, results) {
  const groups = new Map();
  (results || []).forEach((r) => {
    const pkgId = r.package_id || lookupPackageIdForRule(r.rule_id, job);
    if (!groups.has(pkgId)) groups.set(pkgId, []);
    groups.get(pkgId).push(r);
  });
  const ordered = [];
  const seen = new Set();
  const pkgOrder = job?.package_ids?.length ? job.package_ids : [];
  pkgOrder.forEach((id) => {
    if (groups.has(id)) {
      const first = groups.get(id)[0];
      ordered.push({
        packageId: id,
        packageName: first?.package_name || packageNameById(id),
        results: groups.get(id),
      });
      seen.add(id);
    }
  });
  groups.forEach((res, id) => {
    if (seen.has(id)) return;
    ordered.push({
      packageId: id,
      packageName: res[0]?.package_name || packageNameById(id),
      results: res,
    });
  });
  return ordered;
}

/** 报告严重度：与规则表单一致 —— 警告 / 错误 / 建议 */
const REPORT_SEVERITY_UI = {
  WARNING: { key: "warning", label: "警告", cls: "sev-important" },
  ERROR: { key: "error", label: "错误", cls: "sev-core" },
  INFO: { key: "info", label: "建议", cls: "sev-general" },
};
const REPORT_SEVERITY_ORDER = ["WARNING", "ERROR", "INFO"];
const REPORT_STATUS_UI = {
  FAIL: { label: "不通过项", cls: "is-fail", chip: "is-fail" },
  PASS: { label: "通过项", cls: "is-pass", chip: "is-pass" },
  SKIP: { label: "跳过项", cls: "is-skip", chip: "is-skip" },
};
const REPORT_STATUS_ORDER = ["FAIL", "PASS", "SKIP"];

function normalizeReportStatus(st) {
  const k = String(st || "").toUpperCase();
  if (k === "PASS" || k === "FAIL" || k === "SKIP") return k;
  return "FAIL";
}

function normalizeReportSeverity(sev) {
  const k = String(sev || "ERROR").toUpperCase();
  if (k === "WARNING" || k === "INFO" || k === "ERROR") return k;
  return "ERROR";
}

function resultPackageId(r, job) {
  return r.package_id || lookupPackageIdForRule(r.rule_id, job) || "all_rules";
}

function resultPackageName(r, job) {
  return r.package_name || packageNameById(resultPackageId(r, job)) || "未分组规则包";
}

/** 结果所属审核区域（用于筛选/分组） */
function resultReviewAreaKey(r) {
  const rule = state.rules.find((x) => x.rule_id === r.rule_id);
  if (rule?.review_area) return rule.review_area;
  const target = String(r.target || "").trim();
  if (target && REVIEW_AREA_LABELS[target]) return target;
  if (r.rule_type === "TEXT_AREA" && target) return target;
  if (
    r.rule_type === "KNOWN_ANNOTATION"
    || rule?.rule_type === "KNOWN_ANNOTATION"
    || (target && target.includes(","))
  ) {
    return "drawing_area";
  }
  if (target && !REVIEW_AREA_LABELS[target]) return "drawing_area";
  return "drawing_area";
}

function resultReviewAreaLabel(r) {
  const key = resultReviewAreaKey(r);
  return REVIEW_AREA_LABELS[key] || textAreaFilterLabel(key) || key || "—";
}

function emptyReportFilter() {
  return { status: "", severity: "", packageId: "", area: "" };
}

function reportFilterMatches(r, job) {
  const f = state.reportResultFilter || emptyReportFilter();
  const st = normalizeReportStatus(r.audit_status);
  const sev = normalizeReportSeverity(r.severity);
  if (f.status && st !== f.status) return false;
  if (f.severity && sev !== f.severity) return false;
  if (f.packageId && resultPackageId(r, job) !== f.packageId) return false;
  if (f.area && resultReviewAreaKey(r) !== f.area) return false;
  return true;
}

function refreshReportFilterViews() {
  const job = state.currentJob;
  const rep = job?.report;
  if (!job || !rep) return;
  const annotationIds = getJobAnnotationIds(job);
  renderReportResultsPanel(job, rep.results || [], annotationIds);
  renderReportSummaryFilters(job, rep);
}

function setReportResultFilter(patch = {}, { toggleStatus = true } = {}) {
  const cur = { ...emptyReportFilter(), ...(state.reportResultFilter || {}) };
  let next = { ...cur, ...patch };
  if (toggleStatus && Object.prototype.hasOwnProperty.call(patch, "status")) {
    const status = patch.status || "";
    const severity = Object.prototype.hasOwnProperty.call(patch, "severity")
      ? (patch.severity || "")
      : "";
    if (status && !severity && cur.status === status && !cur.severity) {
      next.status = "";
      next.severity = "";
    } else if (status && severity && cur.status === status && cur.severity === severity) {
      next.status = status;
      next.severity = "";
    } else {
      next.status = status;
      next.severity = severity;
    }
  }
  state.reportResultFilter = {
    status: next.status || "",
    severity: next.severity || "",
    packageId: next.packageId || "",
    area: next.area || "",
  };
  refreshReportFilterViews();
}

function countReportByStatusSeverity(results) {
  const counts = {
    FAIL: { total: 0, ERROR: 0, WARNING: 0, INFO: 0 },
    PASS: { total: 0, ERROR: 0, WARNING: 0, INFO: 0 },
    SKIP: { total: 0, ERROR: 0, WARNING: 0, INFO: 0 },
  };
  (results || []).forEach((r) => {
    const st = normalizeReportStatus(r.audit_status);
    const sev = normalizeReportSeverity(r.severity);
    if (!counts[st]) return;
    counts[st].total += 1;
    counts[st][sev] += 1;
  });
  return counts;
}

function collectReportPackageOptions(job, results) {
  const map = new Map();
  (results || []).forEach((r) => {
    const id = resultPackageId(r, job);
    if (!map.has(id)) map.set(id, resultPackageName(r, job));
  });
  return [...map.entries()].map(([id, name]) => ({ id, name }));
}

function collectReportAreaOptions(results) {
  const set = new Set();
  (results || []).forEach((r) => set.add(resultReviewAreaKey(r)));
  return REVIEW_AREA_OPTIONS
    .map((x) => x.value)
    .filter((v) => set.has(v))
    .concat([...set].filter((v) => !REVIEW_AREA_LABELS[v]));
}

const FRIENDLY_REMINDER_CAT_LABEL = {
  residual_line: "残留线",
  hand_slip: "疑似手滑",
  observation: "观察",
  other: "其它",
};

function renderFriendlyReminderBlock(job) {
  const box = $("report-friendly-reminder");
  if (!box) return;
  const fr = job?.friendly_reminder;
  const status = String(fr?.status || "skipped").toLowerCase();
  if (!fr || status === "skipped") {
    box.className = "report-friendly-reminder hidden";
    box.innerHTML = "";
    return;
  }

  box.classList.remove("hidden");
  if (status === "pending" || status === "running") {
    box.className = "report-friendly-reminder is-loading";
    box.innerHTML = `
      <div class="fr-head">
        <strong>友情提醒</strong>
        <span class="badge info">加载中</span>
      </div>
      <p class="muted sm">整图观察进行中，不阻塞主审核结果；完成后自动刷新。</p>`;
    ensureInProgressJobsPoll();
    return;
  }
  if (status === "failed") {
    box.className = "report-friendly-reminder is-failed";
    box.innerHTML = `
      <div class="fr-head">
        <strong>友情提醒</strong>
        <span class="badge severity warning">失败</span>
      </div>
      <p class="muted sm">${escapeHtml(fr.error || "整图观察未完成（不影响主审核结论）")}</p>`;
    return;
  }

  const items = Array.isArray(fr.items) ? fr.items : [];
  const elapsed = Number(fr.elapsed_sec || 0);
  const elapsedHint = elapsed > 0 ? ` · 耗时 ${elapsed.toFixed(1)}s` : "";
  if (!items.length) {
    box.className = "report-friendly-reminder is-empty";
    box.innerHTML = `
      <div class="fr-head">
        <strong>友情提醒</strong>
        <span class="badge pass">审核完成</span>
      </div>
      <p class="muted sm">暂无观察项${escapeHtml(elapsedHint)}。此项仅供参考，不计入 PASS/FAIL。</p>`;
    return;
  }

  const lis = items.map((it) => {
    const cat = FRIENDLY_REMINDER_CAT_LABEL[it.category] || FRIENDLY_REMINDER_CAT_LABEL.observation;
    const loc = it.location_hint ? `<span class="fr-loc">${escapeHtml(it.location_hint)}</span>` : "";
    return `<li><span class="fr-cat">${escapeHtml(cat)}</span>${loc}<span class="fr-sum">${escapeHtml(it.summary || "")}</span></li>`;
  }).join("");

  box.className = "report-friendly-reminder is-done";
  box.innerHTML = `
    <div class="fr-head">
      <strong>友情提醒</strong>
      <span class="badge pass">审核完成</span>
      <span class="muted sm">${items.length} 条观察项${escapeHtml(elapsedHint)} · 仅供参考，不算 FAIL</span>
    </div>
    <ul class="fr-list">${lis}</ul>`;
}

function renderReportSummaryFilters(job, rep) {
  const sum = $("report-summary");
  if (!sum || !rep) return;
  const title = reportJobTitle(job);
  const results = rep.results || [];
  const counts = countReportByStatusSeverity(results);
  const pkgOpts = collectReportPackageOptions(job, results);
  const areaOpts = collectReportAreaOptions(results);
  const pkgText = pkgOpts.map((p) => p.name).filter(Boolean).join("、") || "—";
  const f = { ...emptyReportFilter(), ...(state.reportResultFilter || {}) };
  const failBits = REPORT_SEVERITY_ORDER.map((sev) => {
    const ui = REPORT_SEVERITY_UI[sev];
    const n = counts.FAIL[sev] || 0;
    const active = f.status === "FAIL" && f.severity === sev ? " is-active" : "";
    return `<button type="button" class="report-sev-bit ${ui.cls}${active}" data-report-filter-status="FAIL" data-report-filter-severity="${sev}" title="${ui.label}">${n}</button>`;
  }).join("<span class=\"muted\">/</span>");

  const chip = (status) => {
    const ui = REPORT_STATUS_UI[status];
    const n = counts[status]?.total || 0;
    const active = f.status === status && !f.severity ? " is-active" : "";
    const sevActive = f.status === status && f.severity ? " is-active" : "";
    return `<button type="button" class="report-filter-chip ${ui.chip}${active}${sevActive}" data-report-filter-status="${status}" title="点击筛选${ui.label}">
      ${ui.label} <span class="chip-count">${n}</span>
    </button>`;
  };

  const pkgOptionsHtml = [
    `<option value="">全部规则包</option>`,
    ...pkgOpts.map((p) =>
      `<option value="${escapeHtml(p.id)}"${f.packageId === p.id ? " selected" : ""}>${escapeHtml(p.name)}</option>`),
  ].join("");
  const areaOptionsHtml = [
    `<option value="">全部审核区域</option>`,
    ...areaOpts.map((a) => {
      const label = REVIEW_AREA_LABELS[a] || textAreaFilterLabel(a) || a;
      return `<option value="${escapeHtml(a)}"${f.area === a ? " selected" : ""}>${escapeHtml(label)}</option>`;
    }),
  ].join("");

  const hintParts = [];
  if (f.status) hintParts.push(REPORT_STATUS_UI[f.status]?.label || f.status);
  if (f.severity) hintParts.push(REPORT_SEVERITY_UI[f.severity]?.label || f.severity);
  if (f.packageId) {
    hintParts.push(pkgOpts.find((p) => p.id === f.packageId)?.name || "规则包");
  }
  if (f.area) hintParts.push(REVIEW_AREA_LABELS[f.area] || f.area);
  const filterHint = hintParts.length
    ? `<div class="report-filter-hint">当前筛选：${escapeHtml(hintParts.join(" · "))}（点结论可取消结论筛选；下拉选「全部」可清空对应层）</div>`
    : `<div class="report-filter-hint">编排：结论 → 规则包 → 审核区域 → 严重度（警告/错误/建议）。上方可点选结论/严重度，下拉筛选规则包与审核区域。</div>`;

  sum.innerHTML = `
    <div class="report-summary-meta">
      <div><span class="meta-k">审查文件</span><strong>${escapeHtml(title)}</strong></div>
      <div><span class="meta-k">规则包</span>${escapeHtml(pkgText)}</div>
      <div><span class="meta-k">总体</span><strong>${escapeHtml(rep.overall_status || "—")}</strong>
        <span class="muted sm">（通过 ${rep.summary?.passed ?? "—"}/${rep.summary?.total_rules ?? results.length}）</span>
      </div>
    </div>
    <div class="report-conclusion-row">
      <span class="report-conclusion-label">审查结论</span>
      ${chip("FAIL")}
      <span class="report-sev-bits" title="不通过 · 警告/错误/建议">${failBits}</span>
      ${chip("PASS")}
      ${chip("SKIP")}
    </div>
    <div class="report-extra-filters">
      <label class="report-filter-select-wrap">
        <span class="meta-k">规则包</span>
        <select id="report-filter-package" class="report-filter-select sm">${pkgOptionsHtml}</select>
      </label>
      <label class="report-filter-select-wrap">
        <span class="meta-k">审核区域</span>
        <select id="report-filter-area" class="report-filter-select sm">${areaOptionsHtml}</select>
      </label>
    </div>
    ${filterHint}`;
}

function buildReportResultCard(r, annotationIds, indexInGroup) {
  const st = normalizeReportStatus(r.audit_status);
  const suggestion = (r.modification_suggestion || "").trim();
  const suggestBtn = st === "FAIL" && suggestion
    ? `<button type="button" class="report-suggest-link" data-suggest-toggle="1">查看修改建议</button>`
    : "";
  const suggestPanel = st === "FAIL" && suggestion
    ? `<div class="report-suggest-panel hidden" data-suggest-panel="1">${escapeHtml(suggestion)}</div>`
    : "";
  const sev = normalizeReportSeverity(r.severity);
  const sevUi = REPORT_SEVERITY_UI[sev];
  const metaBits = [
    sevUi?.label ? `严重度：${sevUi.label}` : "",
    ruleTypeLabel(r.rule_type, state.rules.find((x) => x.rule_id === r.rule_id)),
    resultReviewAreaLabel(r),
    r.elapsed_sec != null ? `${Number(r.elapsed_sec).toFixed(1)}s` : "",
  ].filter(Boolean);
  const titleInner = `${ruleNameTipHtml(r.rule_id, r.rule_name)}${auditEngineBadgeHtml(r)}`;
  const body = renderAuditDetailList(r, annotationIds);
  return `
    <div class="result-block ${st.toLowerCase()}" data-rule-id="${escapeHtml(r.rule_id || "")}">
      <h4 class="result-block-title">规则${indexInGroup}：${titleInner}${suggestBtn}</h4>
      <p class="muted sm">${metaBits.map((x) => escapeHtml(String(x))).join(" · ")}</p>
      ${suggestPanel}
      ${body}
    </div>`;
}

/** 列表分组：结论 → 规则包 → 审核区域 → 严重度（仅一类时自动收层） */
function renderReportNestHtml(items, job, annotationIds, pathPrefix, depthLevels) {
  if (!items.length) return "";
  const level = depthLevels[0];
  const rest = depthLevels.slice(1);
  if (!level) {
    return items.map((r, i) => buildReportResultCard(r, annotationIds, i + 1)).join("");
  }

  const buckets = new Map();
  items.forEach((r) => {
    let key;
    let label;
    let extraCls = "";
    if (level === "package") {
      key = resultPackageId(r, job);
      label = resultPackageName(r, job);
    } else if (level === "area") {
      key = resultReviewAreaKey(r);
      label = resultReviewAreaLabel(r);
    } else if (level === "severity") {
      key = normalizeReportSeverity(r.severity);
      const ui = REPORT_SEVERITY_UI[key];
      label = ui?.label || key;
      extraCls = ui?.cls || "";
    } else {
      key = "_";
      label = "";
    }
    if (!buckets.has(key)) buckets.set(key, { key, label, extraCls, items: [] });
    buckets.get(key).items.push(r);
  });

  // 该层只有一组：直接下钻，不渲染多余折叠头
  if (buckets.size <= 1) {
    return renderReportNestHtml(items, job, annotationIds, pathPrefix, rest);
  }

  const orderKeys = level === "severity"
    ? REPORT_SEVERITY_ORDER.filter((k) => buckets.has(k))
    : level === "area"
      ? [
          ...REVIEW_AREA_OPTIONS.map((x) => x.value).filter((v) => buckets.has(v)),
          ...[...buckets.keys()].filter((k) => !REVIEW_AREA_LABELS[k]),
        ]
      : [...buckets.keys()];

  const collapsedNest = state.reportCollapsed?.nest || {};
  return orderKeys.map((key) => {
    const bucket = buckets.get(key);
    if (!bucket) return "";
    const nestKey = `${pathPrefix}/${level}:${key}`;
    const collapsed = !!collapsedNest[nestKey];
    const inner = renderReportNestHtml(bucket.items, job, annotationIds, nestKey, rest);
    const dot = level === "severity"
      ? `<span class="sev-dot ${bucket.extraCls}"></span>`
      : "";
    const titlePrefix = level === "package" ? "规则包 · " : level === "area" ? "区域 · " : "";
    return `
      <div class="report-sev-group${collapsed ? " is-collapsed" : ""}" data-report-nest-key="${escapeHtml(nestKey)}">
        <button type="button" class="report-sev-toggle" data-report-nest-toggle="${escapeHtml(nestKey)}">
          <span class="report-caret">${collapsed ? "▸" : "▾"}</span>
          ${dot}
          ${titlePrefix}${escapeHtml(bucket.label)}（${bucket.items.length}）
        </button>
        <div class="report-sev-body">${inner}</div>
      </div>`;
  }).join("");
}

function renderReportResultsPanel(job, results, annotationIds) {
  const box = $("report-results");
  if (!box) return;
  box.innerHTML = "";
  const filtered = (results || []).filter((r) => reportFilterMatches(r, job));
  if (!filtered.length) {
    box.innerHTML = '<p class="muted">当前筛选下暂无结果，可调整上方结论 / 规则包 / 审核区域</p>';
    return;
  }

  const byStatus = { FAIL: [], PASS: [], SKIP: [] };
  filtered.forEach((r) => {
    const st = normalizeReportStatus(r.audit_status);
    (byStatus[st] || byStatus.FAIL).push(r);
  });

  const collapsedStatus = state.reportCollapsed?.status || {};
  const filterStatus = state.reportResultFilter?.status || "";
  // 编排：结论 → 规则包 → 审核区域 → 严重度
  const nestLevels = ["package", "area", "severity"];

  REPORT_STATUS_ORDER.forEach((status) => {
    const list = byStatus[status] || [];
    if (!list.length) return;
    const ui = REPORT_STATUS_UI[status];
    let statusCollapsed = !!collapsedStatus[status];
    if (collapsedStatus[status] === undefined) {
      statusCollapsed = filterStatus ? status !== filterStatus : status !== "FAIL";
      collapsedStatus[status] = statusCollapsed;
    }
    const section = document.createElement("div");
    section.className = `report-status-group ${ui.cls}${statusCollapsed ? " is-collapsed" : ""}`;
    section.dataset.reportStatus = status;
    const bodyHtml = renderReportNestHtml(list, job, annotationIds, status, nestLevels);
    section.innerHTML = `
      <button type="button" class="report-status-toggle" data-report-status-toggle="${status}">
        <span class="report-caret">${statusCollapsed ? "▸" : "▾"}</span>
        ${ui.label}（${list.length}）
      </button>
      <div class="report-status-body">${bodyHtml}</div>`;
    bindRulePromptTooltips(section);
    box.appendChild(section);
  });
}

function buildJobGroups(jobs) {
  const batchMap = new Map();
  jobs.forEach((j) => {
    if (j.batch_id) {
      if (!batchMap.has(j.batch_id)) batchMap.set(j.batch_id, []);
      batchMap.get(j.batch_id).push(j);
    }
  });
  const emitted = new Set();
  const groups = [];
  jobs.forEach((j) => {
    if (j.batch_id && (batchMap.get(j.batch_id)?.length || 0) > 1) {
      if (!emitted.has(j.batch_id)) {
        groups.push({ type: "batch", batchId: j.batch_id, jobs: batchMap.get(j.batch_id) });
        emitted.add(j.batch_id);
      }
    } else {
      groups.push({ type: "single", jobs: [j] });
    }
  });
  return groups;
}

function batchGroupTitle(jobs) {
  const j0 = jobs[0];
  let name = j0.task_name || `批次 ${(j0.batch_id || "").slice(0, 8)}`;
  if (jobs.length > 1 && name.includes(" · ")) {
    const suffix = ` · ${j0.source_filename}`;
    if (name.endsWith(suffix)) name = name.slice(0, -suffix.length);
    else {
      const base = name.replace(/ · [^·]+$/, "");
      if (jobs.every((j) => (j.task_name || "").startsWith(base))) name = base;
    }
  }
  return name;
}

function batchGroupSummary(jobs) {
  const fail = jobs.filter((j) => j.overall_status === "FAIL").length;
  const pass = jobs.filter((j) => j.overall_status === "PASS").length;
  if (fail && pass) return `${fail} 未通过 · ${pass} 通过`;
  if (fail) return `${fail} 未通过`;
  if (pass) return `${pass} 通过`;
  return `${jobs.length} 个`;
}

function jobSubLabel(j) {
  if (j.media_type === "pdf" && j.total_pages > 1) {
    const fn = j.source_filename || "";
    return `${fn} · 第 ${j.page_1based}/${j.total_pages} 页`;
  }
  return j.source_filename || j.job_id.slice(0, 8);
}

function reportJobTitle(job) {
  if (job.batch_id) {
    const peers = state.jobs.filter((j) => j.batch_id === job.batch_id);
    if (peers.length > 1) {
      const base = job.task_name || "批量任务";
      return `${base} · ${jobSubLabel(job)}`;
    }
  }
  return job.display_name || job.task_name || job.source_filename;
}

function jobStatusBadge(j) {
  if (isJobAuditStillRunning(j)) {
    return '<span class="badge info">审核中</span>';
  }
  if (String(j.status || "").toUpperCase() === "FAILED" && !j.overall_status) {
    return '<span class="badge fail" title="解析或流程异常，未产生审核结论">出错</span>';
  }
  if (j.overall_status) {
    return `<span class="badge ${j.overall_status === "PASS" ? "pass" : "fail"}">${j.overall_status}</span>`;
  }
  return `<span class="badge">${j.status}</span>`;
}

function jobPackageBadgesHtml(j) {
  const ids = jobPackageIdsForFilter(j).filter((id) => id && id !== "all_rules");
  if (!ids.length) return "";
  return ids.map((id) => {
    const name = packageNameById(id);
    return `<span class="badge package" title="审核规则包">${escapeHtml(name)}</span>`;
  }).join("");
}

function jobStatusAndPackagesHtml(j) {
  const pkgHtml = jobPackageBadgesHtml(j);
  return `<div class="job-actions-status-row">${jobStatusBadge(j)}${pkgHtml}</div>`;
}

function isBatchExpanded(batchId) {
  return !state.collapsedBatchGroups.has(batchId);
}

function toggleBatchGroup(batchId) {
  if (state.collapsedBatchGroups.has(batchId)) state.collapsedBatchGroups.delete(batchId);
  else state.collapsedBatchGroups.add(batchId);
}

function formatJobDateYmd(job) {
  const iso = job?.created_at || "";
  if (!iso) return "";
  const d = new Date(iso);
  if (!Number.isNaN(d.getTime())) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }
  const match = String(iso).match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : "";
}

function formatJobDateTime(iso) {
  if (!iso) return "";
  const s = String(iso).trim();
  const match = s.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)/);
  if (match) {
    const time = match[2].length === 5 ? `${match[2]}:00` : match[2];
    return `${match[1]} ${time}`;
  }
  const d = new Date(s);
  if (!Number.isNaN(d.getTime())) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    const h = String(d.getHours()).padStart(2, "0");
    const mi = String(d.getMinutes()).padStart(2, "0");
    const sec = String(d.getSeconds()).padStart(2, "0");
    return `${y}-${m}-${day} ${h}:${mi}:${sec}`;
  }
  return s.replace("T", " ").replace(/(?:[+-]\d{2}:\d{2}|Z)$/i, "").trim();
}

function formatJobCreatedAt(job) {
  return formatJobDateTime(job?.created_at || "");
}

function taskPickerMetaText(j, { sub = false } = {}) {
  if (sub) return "";
  return j.source_filename || "";
}

function buildTaskPickerDateSections(jobs) {
  const sections = new Map();
  const order = [];
  buildJobGroups(jobs).forEach((g) => {
    const date = formatJobDateYmd(g.jobs[0]) || "未知日期";
    if (!sections.has(date)) {
      sections.set(date, []);
      order.push(date);
    }
    sections.get(date).push(g);
  });
  const sortedDates = order.sort((a, b) => {
    if (a === "未知日期") return 1;
    if (b === "未知日期") return -1;
    return b.localeCompare(a);
  });
  return sortedDates.map((date) => ({ date, groups: sections.get(date) || [] }));
}

function appendTaskPickerGroup(container, g, activeJobId, onSelect, containerId) {
  if (g.type === "single") {
    container.appendChild(createTaskPickerButton(g.jobs[0], activeJobId, onSelect));
    return;
  }
  const wrap = document.createElement("div");
  wrap.className = "task-picker-group";
  const expanded = isBatchExpanded(g.batchId);
  const activeInGroup = g.jobs.some((j) => j.job_id === activeJobId);
  const head = document.createElement("div");
  head.className = `task-picker-group-head${activeInGroup ? " active" : ""}`;
  const info = document.createElement("div");
  info.className = "task-picker-group-info";
  info.innerHTML = `
    <span class="task-picker-name">${escapeHtml(batchGroupTitle(g.jobs))}</span>
    <span class="task-picker-meta muted">${g.jobs.length} 个文件 · ${batchGroupSummary(g.jobs)}</span>`;
  const chevron = document.createElement("button");
  chevron.type = "button";
  chevron.className = "task-picker-chevron";
  chevron.setAttribute("aria-label", expanded ? "收起列表" : "展开列表");
  chevron.textContent = expanded ? "▼" : "▶";
  chevron.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    toggleBatchGroup(g.batchId);
    renderTaskPickerList(containerId, activeJobId, onSelect);
  });
  head.appendChild(info);
  head.appendChild(chevron);
  wrap.appendChild(head);
  const items = document.createElement("div");
  items.className = `task-picker-group-items${expanded ? "" : " hidden"}`;
  g.jobs.forEach((j) => items.appendChild(createTaskPickerButton(j, activeJobId, onSelect, { sub: true })));
  wrap.appendChild(items);
  container.appendChild(wrap);
}

function createTaskPickerButton(j, activeJobId, onSelect, { sub = false } = {}) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = `task-picker-item${sub ? " sub" : ""}${j.job_id === activeJobId ? " active" : ""}`;
  const meta = taskPickerMetaText(j, { sub });
  btn.innerHTML = `
    <span class="task-picker-name">${escapeHtml(sub ? jobSubLabel(j) : jobDisplayName(j))}</span>
    ${meta ? `<span class="task-picker-meta muted">${escapeHtml(meta)}</span>` : ""}
    ${jobStatusBadge(j)}`;
  btn.addEventListener("click", () => onSelect(j.job_id));
  return btn;
}

function renderTaskPickerList(containerId, activeJobId, onSelect) {
  const box = $(containerId);
  if (!box) return;
  if (!state.jobs.length) {
    box.innerHTML = '<p class="muted sm">暂无历史任务</p>';
    return;
  }
  const prevScrollTop = box.scrollTop;
  box.innerHTML = "";
  buildTaskPickerDateSections(state.jobs).forEach(({ date, groups }) => {
    const section = document.createElement("div");
    section.className = "task-picker-date-section";
    const label = document.createElement("div");
    label.className = "task-picker-date-label";
    label.textContent = date;
    section.appendChild(label);
    const items = document.createElement("div");
    items.className = "task-picker-date-items";
    groups.forEach((g) => appendTaskPickerGroup(items, g, activeJobId, onSelect, containerId));
    section.appendChild(items);
    box.appendChild(section);
  });
  box.scrollTop = prevScrollTop;
}

function renderJobPickers() {
  renderTaskPickerList("parse-job-picker", state.currentParseJobId, (id) => {
    loadParseResult(id);
  });
  renderTaskPickerList("report-job-picker", state.currentReportJobId, (id) => {
    loadJobReport(id);
  });
}

function jobDisplayName(j) {
  if (j.display_name) return j.display_name;
  if (j.task_name) return j.task_name;
  const name = j.source_filename || j.image_path.split("/").pop();
  if (j.media_type === "pdf" && j.total_pages > 1) {
    return `${name} · 第 ${j.page_1based}/${j.total_pages} 页`;
  }
  return name;
}

function formatTrackElapsed(sec) {
  const n = Number(sec);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 60) return n < 10 ? `${n.toFixed(1)}s` : `${Math.round(n)}s`;
  const m = n / 60;
  return m < 10 ? `${m.toFixed(1)}min` : `${Math.round(m)}min`;
}

function formatElapsedSuffix(sec, cadSec) {
  const a = formatTrackElapsed(sec);
  if (!a) return "";
  const c = formatTrackElapsed(cadSec);
  return c ? ` ${a}（CAD耗时 ${c}）` : ` ${a}`;
}

function parseStatusLabel(ps) {
  if (!ps) return "";
  const map = { pending: "等待", running: "提取中", done: "完成", failed: "失败", skipped: "未启用" };
  const parts = [];
  if (ps.text && ps.text !== "skipped") {
    parts.push(`文本 ${map[ps.text] || ps.text}${formatElapsedSuffix(ps.text_elapsed_sec, ps.text_cad_elapsed_sec)}`);
  }
  if (ps.annotations && ps.annotations !== "skipped") {
    parts.push(
      `${UI.specialAnnotationExtract} ${map[ps.annotations] || ps.annotations}${formatElapsedSuffix(ps.annotations_elapsed_sec, ps.annotations_cad_elapsed_sec)}`,
    );
  }
  return parts.join(" · ");
}

function auditElapsedSec(aus) {
  if (!aus) return 0;
  return Math.max(Number(aus.text_elapsed_sec || 0) || 0, Number(aus.annotations_elapsed_sec || 0) || 0);
}

function auditHistoryHint(aus) {
  if (!aus) return "";
  const states = [aus.text, aus.annotations].filter((s) => s && s !== "skipped");
  if (!states.length) return "";
  const map = { pending: "等待", running: "进行中", done: "完成", failed: "失败" };
  let st = "done";
  if (states.some((s) => s === "failed")) st = "failed";
  else if (states.some((s) => s === "running")) st = "running";
  else if (states.some((s) => s === "pending")) st = "pending";
  return `审核 ${map[st] || st}${st === "done" || st === "failed" ? formatElapsedSuffix(auditElapsedSec(aus), 0) : ""}`;
}

function auditStatusLabel(aus) {
  if (!aus) return "";
  const map = { pending: "等待", running: "进行中", done: "完成", failed: "失败", skipped: "未启用" };
  const parts = [];
  const t = formatElapsedSuffix(auditElapsedSec(aus), 0);
  if (aus.text && aus.text !== "skipped") parts.push(`文本审核 ${map[aus.text] || aus.text}${aus.text === "done" || aus.text === "failed" ? t : ""}`);
  if (aus.annotations && aus.annotations !== "skipped") {
    parts.push(`标注审核 ${map[aus.annotations] || aus.annotations}${aus.annotations === "done" || aus.annotations === "failed" ? t : ""}`);
  }
  return parts.join(" · ");
}

function isJobTerminal(job) {
  const st = String(job?.status || "").toUpperCase();
  return st === "FAILED" || st === "DONE";
}

function isJobAuditStillRunning(job) {
  if (!job || isJobTerminal(job)) return false;
  const st = String(job.status || "").toUpperCase();
  if (st === "AUDITING" || st === "PARSING") return true;
  const aus = job.audit_status || {};
  return aus.text === "running" || aus.text === "pending"
    || aus.annotations === "running" || aus.annotations === "pending";
}

function isFriendlyReminderPending(job) {
  const st = String(job?.friendly_reminder?.status || "").toLowerCase();
  return st === "pending" || st === "running";
}

function isJobInProgress(job) {
  if (!job) return false;
  // 主轨已结束时，友情提醒旁路仍可能在跑，需继续轮询报告页
  if (isFriendlyReminderPending(job)) return true;
  if (isJobTerminal(job)) return false;
  if (isJobAuditStillRunning(job)) return true;
  const st = String(job.status || "").toUpperCase();
  if (st === "PARSING" || st === "PENDING") return true;
  return isParseStillRunning(job.parse_status);
}

function stopInProgressJobsPoll() {
  if (state.inProgressJobsPollTimer) {
    clearInterval(state.inProgressJobsPollTimer);
    state.inProgressJobsPollTimer = null;
  }
  state.auditPollTimer = null;
}

function snapshotJobProgress(job) {
  if (!job) return { inProgress: false, auditing: false, friendlyReminder: "" };
  return {
    inProgress: isJobInProgress(job),
    auditing: isJobAuditStillRunning(job),
    friendlyReminder: String(job?.friendly_reminder?.status || ""),
  };
}

function mergeJobListRow(existing, detail) {
  if (!detail) return existing;
  return {
    ...existing,
    status: detail.status,
    parse_status: detail.parse_status,
    audit_status: detail.audit_status,
    friendly_reminder: detail.friendly_reminder ?? existing?.friendly_reminder,
    overall_status: detail.report?.overall_status ?? existing?.overall_status ?? null,
    error_message: detail.error_message ?? existing?.error_message ?? "",
    has_parse: detail.drawing != null || existing?.has_parse,
  };
}

async function refreshJobsInList(jobIds) {
  const ids = [...new Set((jobIds || []).filter(Boolean))];
  if (!ids.length) return;
  await Promise.all(
    ids.map(async (jobId) => {
      const detail = await api(`/api/jobs/${jobId}`);
      const idx = state.jobs.findIndex((j) => j.job_id === jobId);
      if (idx < 0) return;
      state.jobs[idx] = mergeJobListRow(state.jobs[idx], detail);
      state.jobProgressSnapshots[jobId] = snapshotJobProgress(state.jobs[idx]);
    }),
  );
  renderJobsListIfChanged(state.jobs);
}

/** 批量进度专用：一次拉齐多任务的轻量状态（避免 N 次完整 job 详情）。 */
async function refreshBatchJobProgress(jobIds) {
  const ids = [...new Set((jobIds || []).filter(Boolean))];
  if (!ids.length) return [];
  const qs = encodeURIComponent(ids.join(","));
  let rows = [];
  try {
    rows = await api(`/api/jobs/progress?ids=${qs}`);
  } catch (e) {
    // 旧后端无此接口时回退列表接口（仍比逐个详情轻）
    console.warn("[batch-progress] fallback loadJobs", e);
    await loadJobs();
    return ids.map((id) => state.jobs.find((j) => j.job_id === id)).filter(Boolean);
  }
  const byId = new Map((rows || []).map((r) => [r.job_id, r]));
  ids.forEach((id) => {
    const patch = byId.get(id);
    if (!patch) return;
    const idx = state.jobs.findIndex((j) => j.job_id === id);
    if (idx >= 0) {
      state.jobs[idx] = {
        ...state.jobs[idx],
        status: patch.status,
        parse_status: patch.parse_status,
        audit_status: patch.audit_status,
        friendly_reminder: patch.friendly_reminder ?? state.jobs[idx].friendly_reminder,
        overall_status: patch.overall_status ?? state.jobs[idx].overall_status,
        error_message: patch.error_message ?? state.jobs[idx].error_message,
        source_filename: patch.source_filename || state.jobs[idx].source_filename,
      };
      state.jobProgressSnapshots[id] = snapshotJobProgress(state.jobs[idx]);
    } else {
      state.jobs.unshift(patch);
      state.jobProgressSnapshots[id] = snapshotJobProgress(patch);
    }
  });
  return ids.map((id) => state.jobs.find((j) => j.job_id === id)).filter(Boolean);
}

function inProgressJobIds() {
  const ids = state.jobs.filter(isJobInProgress).map((j) => j.job_id);
  if (state.currentJob?.job_id && isJobInProgress(state.currentJob)) {
    ids.push(state.currentJob.job_id);
  }
  return [...new Set(ids)];
}

function ensureInProgressJobsPoll() {
  const hasInProgress = inProgressJobIds().length > 0;
  if (!hasInProgress) {
    stopInProgressJobsPoll();
    return;
  }
  if (state.inProgressJobsPollTimer) return;

  state.inProgressJobsPollTimer = setInterval(async () => {
    const reportId = state.currentReportJobId;
    const prevSnapshots = { ...state.jobProgressSnapshots };
    const pollIds = inProgressJobIds();
    if (!pollIds.length) {
      stopInProgressJobsPoll();
      return;
    }
    try {
      await refreshJobsInList(pollIds);

      if (reportId && reportId === state.currentReportJobId) {
        const listed = state.jobs.find((j) => j.job_id === reportId);
        if (listed) {
          const snap = snapshotJobProgress(listed);
          const prev = prevSnapshots[reportId];
          const justFinished = prev && (prev.inProgress || prev.auditing)
            && !snap.inProgress && !snap.auditing;
          const frChanged = prev && prev.friendlyReminder !== snap.friendlyReminder;
          const needsRefresh = snap.inProgress || snap.auditing || justFinished || frChanged;
          if (needsRefresh) {
            await loadJobReport(reportId, { switchTab: false, silent: true });
            if (justFinished) {
              const statusEl = $("rerun-status");
              if (statusEl && statusEl.textContent.includes("审核")) {
                statusEl.textContent = listed.status === "FAILED"
                  ? `失败：${listed.error_message || "审核未完成"}`
                  : `完成：${listed.overall_status || listed.status}`;
              }
            }
          }
        }
      }

      if (!inProgressJobIds().length) {
        stopInProgressJobsPoll();
      }
    } catch (e) {
      console.error("[jobs-poll]", e);
    }
  }, 3000);
  state.auditPollTimer = state.inProgressJobsPollTimer;
}

function stopAuditPoll() {
  stopInProgressJobsPoll();
}

function startAuditPoll(jobId) {
  if (state.currentReportJobId !== jobId) return;
  ensureInProgressJobsPoll();
}

function updateBatchDeleteBtn() {
  const btn = $("btn-batch-delete");
  btn.disabled = state.selectedJobIds.size === 0;
  btn.textContent = state.selectedJobIds.size
    ? `删除所选 (${state.selectedJobIds.size})`
    : "删除所选";
}

function bindJobListActions(box) {
  box.querySelectorAll("[data-job-check]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const id = cb.dataset.jobCheck;
      if (cb.checked) state.selectedJobIds.add(id);
      else state.selectedJobIds.delete(id);
      updateBatchDeleteBtn();
      syncSelectAllCheckbox();
    });
  });
  box.querySelectorAll("[data-batch-check]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const ids = (cb.dataset.batchCheck || "").split(",").filter(Boolean);
      ids.forEach((id) => {
        if (cb.checked) state.selectedJobIds.add(id);
        else state.selectedJobIds.delete(id);
      });
      renderJobs();
    });
  });
  box.querySelectorAll("[data-batch-del]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const ids = (btn.dataset.batchDel || "").split(",").filter(Boolean);
      if (!ids.length) return;
      if (!(await showConfirm(`确认删除该任务组内全部 ${ids.length} 个文件？`, { title: "删除任务", danger: true }))) return;
      await api("/api/jobs/batch-delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_ids: ids }),
      });
      ids.forEach((id) => {
        state.selectedJobIds.delete(id);
        if (state.currentJob?.job_id === id) state.currentJob = null;
        if (state.currentParseJobId === id) stopParsePoll();
      });
      await loadJobs();
    });
  });
  box.querySelectorAll("[data-batch-toggle]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      toggleBatchGroup(btn.dataset.batchToggle);
      renderJobs();
    });
  });
  box.querySelectorAll("[data-export-full]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      exportTaskFull(btn.dataset.exportFull).catch((err) => alert(err.message));
    });
  });
  box.querySelectorAll("[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => loadJobReport(btn.dataset.view));
  });
  box.querySelectorAll("[data-rerun]").forEach((btn) => {
    btn.addEventListener("click", () => openRerunForJob(btn.dataset.rerun));
  });
  box.querySelectorAll("[data-parse]").forEach((btn) => {
    btn.addEventListener("click", () => loadParseResult(btn.dataset.parse));
  });
  box.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!(await showConfirm("确认删除该任务及全部解析/报告数据？", { title: "删除任务", danger: true }))) return;
      await api(`/api/jobs/${btn.dataset.del}`, { method: "DELETE" });
      state.selectedJobIds.delete(btn.dataset.del);
      if (state.currentJob?.job_id === btn.dataset.del) state.currentJob = null;
      if (state.currentParseJobId === btn.dataset.del) stopParsePoll();
      if (state.currentReportJobId === btn.dataset.del) stopAuditPoll();
      await loadJobs();
    });
  });
}

function renderSingleJobCard(j) {
  const div = document.createElement("div");
  div.className = "job-item";
  const checked = state.selectedJobIds.has(j.job_id) ? "checked" : "";
  const parseHint = parseStatusLabel(j.parse_status);
  const auditHint = auditHistoryHint(j.audit_status);
  div.innerHTML = `
    <label class="job-check"><input type="checkbox" data-job-check="${j.job_id}" ${checked} /></label>
    <div class="job-main">
      <h4>${escapeHtml(jobDisplayName(j))}</h4>
      <p class="muted">${escapeHtml(j.source_filename || "")} · ${j.job_id.slice(0, 8)}…</p>
      <p class="muted">${escapeHtml(formatJobCreatedAt(j))}${parseHint ? ` · ${parseHint}` : ""}${auditHint ? ` · ${auditHint}` : ""}</p>
    </div>
    <div class="job-actions">
      <div class="job-actions-status">${jobStatusAndPackagesHtml(j)}</div>
      <div class="job-actions-buttons">
        <button class="btn ghost" data-parse="${j.job_id}">查看解析</button>
        <button class="btn ghost" data-view="${j.job_id}">审核报告</button>
        <button class="btn ghost" data-export-full="${j.job_id}">导出 Excel</button>
        ${j.has_parse_cache && isReportRerunEnabled() ? `<button class="btn ghost" data-rerun="${j.job_id}">重新审核</button>` : ""}
        <button class="btn ghost danger" data-del="${j.job_id}">删除</button>
      </div>
    </div>`;
  return div;
}

function renderBatchJobGroup(group) {
  const batchId = group.batchId;
  const expanded = isBatchExpanded(batchId);
  const ids = group.jobs.map((j) => j.job_id);
  const allSelected = ids.every((id) => state.selectedJobIds.has(id));
  const someSelected = ids.some((id) => state.selectedJobIds.has(id));
  const div = document.createElement("div");
  div.className = "job-group";
  div.innerHTML = `
    <div class="job-group-header${expanded ? " expanded" : ""}">
      <label class="job-check">
        <input type="checkbox" data-batch-check="${ids.join(",")}" ${allSelected ? "checked" : ""} />
      </label>
      <button type="button" class="job-group-chevron" data-batch-toggle="${batchId}" aria-label="${expanded ? "收起列表" : "展开列表"}">${expanded ? "▼" : "▶"}</button>
      <div class="job-group-title-wrap">
        <span class="job-group-title">${escapeHtml(batchGroupTitle(group.jobs))}</span>
        <span class="muted sm">${group.jobs.length} 个文件 · ${batchGroupSummary(group.jobs)}</span>
      </div>
      <div class="job-group-actions job-actions">
        <div class="job-actions-status">${jobStatusAndPackagesHtml(group.jobs.find((j) => j.overall_status === "FAIL") || group.jobs[0])}</div>
        <div class="job-actions-buttons">
          <button type="button" class="btn ghost" data-export-full="${group.jobs[0].job_id}">导出 Excel</button>
          <button type="button" class="btn ghost danger" data-batch-del="${ids.join(",")}">删除</button>
        </div>
      </div>
    </div>
    <div class="job-group-items${expanded ? "" : " hidden"}"></div>`;
  if (someSelected && !allSelected) {
    const cb = div.querySelector("[data-batch-check]");
    if (cb) cb.indeterminate = true;
  }
  const itemsBox = div.querySelector(".job-group-items");
  group.jobs.forEach((j) => {
    const row = document.createElement("div");
    row.className = `job-group-item${state.currentReportJobId === j.job_id || state.currentParseJobId === j.job_id ? " active" : ""}`;
    const checked = state.selectedJobIds.has(j.job_id) ? "checked" : "";
    const parseHint = parseStatusLabel(j.parse_status);
    const auditHint = auditHistoryHint(j.audit_status);
    row.innerHTML = `
      <label class="job-check"><input type="checkbox" data-job-check="${j.job_id}" ${checked} /></label>
      <div class="job-group-item-main">
        <h5>${escapeHtml(jobSubLabel(j))}</h5>
        <p class="muted sm">${escapeHtml(formatJobCreatedAt(j))}${parseHint ? ` · ${parseHint}` : ""}${auditHint ? ` · ${auditHint}` : ""}</p>
      </div>
      <div class="job-group-item-actions">
        <div class="job-actions-status">${jobStatusAndPackagesHtml(j)}</div>
        <div class="job-actions-buttons">
          <button class="btn ghost" data-parse="${j.job_id}">解析</button>
          <button class="btn ghost" data-view="${j.job_id}">报告</button>
          ${j.has_parse_cache && isReportRerunEnabled() ? `<button class="btn ghost" data-rerun="${j.job_id}">重审</button>` : ""}
          <button class="btn ghost danger" data-del="${j.job_id}">删除</button>
        </div>
      </div>`;
    itemsBox.appendChild(row);
  });
  return div;
}

function jobRulesForJob(j) {
  const ids = new Set(j.rule_ids || []);
  return state.rules.filter((r) => ids.has(r.rule_id));
}

function jobPackageIdsForFilter(j) {
  if (j.package_ids?.length) return j.package_ids;
  return [...new Set(jobRulesForJob(j).map((r) => r.package_id || "all_rules"))];
}

function jobSearchBlob(j) {
  return [
    j.task_name,
    j.display_name,
    j.source_filename,
    jobDisplayName(j),
  ].filter(Boolean).join(" ").toLowerCase();
}

/** 历史任务「审核结果」筛选项：审核进行中视为暂无终态报告。 */
function jobReportFilterBucket(j) {
  if (isJobAuditStillRunning(j)) return "NONE";
  if (j.overall_status === "PASS") return "PASS";
  if (j.overall_status === "FAIL") return "FAIL";
  return "NONE";
}

function matchesJobFilters(j) {
  const q = (state.jobSearchQuery || "").trim().toLowerCase();
  if (q && !jobSearchBlob(j).includes(q)) return false;

  const resultF = state.jobFilterResult || "all";
  if (resultF !== "all" && jobReportFilterBucket(j) !== resultF) return false;

  const pkg = state.jobFilterPackage || "all";
  if (pkg !== "all") {
    const pkgIds = jobPackageIdsForFilter(j);
    const rulesInPkg = jobRulesForJob(j).some((r) => ruleInPackage(r, pkg));
    if (!pkgIds.includes(pkg) && !rulesInPkg) return false;
  }
  return true;
}

function getFilteredJobs() {
  return state.jobs.filter(matchesJobFilters);
}

function isJobFilterActive() {
  return !!(state.jobSearchQuery?.trim())
    || state.jobFilterResult !== "all"
    || state.jobFilterPackage !== "all";
}

function populateJobFilterSelects() {
  const pkgSel = $("job-filter-package");
  if (pkgSel) {
    const prev = state.jobFilterPackage || "all";
    pkgSel.innerHTML = '<option value="all">全部</option>';
    (state.rulePackages || []).forEach((pkg) => {
      const o = document.createElement("option");
      o.value = pkg.package_id;
      o.textContent = pkg.name;
      pkgSel.appendChild(o);
    });
    pkgSel.value = prev && [...pkgSel.options].some((o) => o.value === prev) ? prev : "all";
  }
}

function countJobTaskUnits(jobs) {
  return buildJobGroups(jobs || []).length;
}

function jobsListRenderSignature(jobs) {
  return (jobs || [])
    .map((j) => [
      j.job_id,
      j.status,
      j.overall_status || "",
      j.error_message || "",
      JSON.stringify(j.parse_status || {}),
      JSON.stringify(j.audit_status || {}),
      (j.rule_package_ids || j.package_ids || []).join(","),
      j.display_name || j.task_name || "",
    ].join(":"))
    .join("|");
}

function renderJobsListIfChanged(jobs, { force = false } = {}) {
  const nextSig = jobsListRenderSignature(jobs);
  if (!force && nextSig === state.jobsListRenderSignature) return false;
  state.jobsListRenderSignature = nextSig;
  renderJobs();
  renderJobPickers();
  return true;
}

function updateJobFilterHint() {
  const hint = $("job-filter-hint");
  if (!hint) return;
  const total = countJobTaskUnits(state.jobs);
  const shown = countJobTaskUnits(getFilteredJobs());
  if (!isJobFilterActive()) {
    hint.classList.add("hidden");
    hint.textContent = "";
    return;
  }
  hint.classList.remove("hidden");
  hint.textContent = total === shown
    ? `共 ${total} 条任务`
    : `共 ${total} 条任务，当前显示 ${shown} 条`;
}

function renderJobs() {
  const box = $("job-list");
  const scrollY = window.scrollY;
  box.innerHTML = "";
  const filtered = getFilteredJobs();
  updateJobFilterHint();
  if (!state.jobs.length) {
    box.innerHTML = '<p class="muted">暂无历史任务</p>';
    updateBatchDeleteBtn();
    syncSelectAllCheckbox();
    return;
  }
  if (!filtered.length) {
    box.innerHTML = '<p class="muted">没有符合搜索或筛选条件的任务</p>';
    updateBatchDeleteBtn();
    syncSelectAllCheckbox();
    return;
  }
  buildTaskPickerDateSections(filtered).forEach(({ date, groups }) => {
    const section = document.createElement("div");
    section.className = "job-list-date-section";
    const label = document.createElement("div");
    label.className = "task-picker-date-label";
    label.textContent = date;
    section.appendChild(label);
    const items = document.createElement("div");
    items.className = "job-list-date-items";
    groups.forEach((g) => {
      if (g.type === "batch") items.appendChild(renderBatchJobGroup(g));
      else items.appendChild(renderSingleJobCard(g.jobs[0]));
    });
    section.appendChild(items);
    box.appendChild(section);
  });
  bindJobListActions(box);
  updateBatchDeleteBtn();
  syncSelectAllCheckbox();
  requestAnimationFrame(() => {
    if (Math.abs(window.scrollY - scrollY) > 1) {
      window.scrollTo({ top: scrollY, left: 0, behavior: "instant" });
    }
  });
}

function syncSelectAllCheckbox() {
  const all = $("job-select-all");
  const filtered = getFilteredJobs();
  if (!filtered.length) {
    all.checked = false;
    all.indeterminate = false;
    return;
  }
  const n = filtered.filter((j) => state.selectedJobIds.has(j.job_id)).length;
  all.checked = n === filtered.length;
  all.indeterminate = n > 0 && n < filtered.length;
}

function showJobsActionToast(message, { ok = true } = {}) {
  const host = $("jobs-action-toast") || $("job-filter-bar") || $("panel-jobs");
  if (!host) {
    alert(message);
    return;
  }
  let el = $("jobs-action-toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "jobs-action-toast";
    el.className = "jobs-action-toast";
    const bar = $("job-filter-bar");
    if (bar?.parentElement) bar.parentElement.insertBefore(el, bar.nextSibling);
    else host.prepend(el);
  }
  el.className = `jobs-action-toast ${ok ? "is-ok" : "is-err"}`;
  el.textContent = message;
  clearTimeout(el._hideTimer);
  el._hideTimer = setTimeout(() => {
    el.textContent = "";
    el.className = "jobs-action-toast hidden";
  }, 4000);
}

async function batchDeleteJobs() {
  const ids = [...state.selectedJobIds];
  if (!ids.length) return;
  if (!(await showConfirm(
    `确认删除选中的 ${ids.length} 个任务？\n将删除任务目录内的解析/审核结果等数据，不可恢复。`,
    { title: "删除任务", danger: true },
  ))) return;
  const btn = $("btn-batch-delete");
  const prevText = btn?.textContent || "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = `删除中…（${ids.length}）`;
  }
  showJobsActionToast(`正在删除 ${ids.length} 个任务，请稍候…`, { ok: true });
  try {
    const res = await api("/api/jobs/batch-delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_ids: ids }),
    });
    const deleted = Array.isArray(res?.deleted) ? res.deleted : ids;
    const n = Number(res?.count ?? deleted.length) || deleted.length;
    const missing = Array.isArray(res?.missing) ? res.missing.length : 0;
    deleted.forEach((id) => state.selectedJobIds.delete(id));
    ids.forEach((id) => state.selectedJobIds.delete(id));
    if (state.currentParseJobId && ids.includes(state.currentParseJobId)) {
      stopParsePoll();
      state.currentParseJobId = null;
    }
    if (state.currentReportJobId && ids.includes(state.currentReportJobId)) {
      stopAuditPoll();
      state.currentReportJobId = null;
    }
    await loadJobs();
    showJobsActionToast(
      missing
        ? `已删除 ${n} 个任务，${missing} 个未找到或无权删除`
        : `已成功删除 ${n} 个任务`,
      { ok: true },
    );
  } catch (e) {
    showJobsActionToast(`删除失败：${e.message || e}`, { ok: false });
    throw e;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = prevText || "删除所选";
      updateBatchDeleteBtn();
    }
  }
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

const JOB_UPLOAD_EXTS = new Set([".pdf", ".dwg", ".prt", ".png", ".jpg", ".jpeg"]);

function jobUploadExt(name) {
  const m = String(name || "").toLowerCase().match(/(\.[^.]+)$/);
  return m ? m[1] : "";
}

function isJobUploadFile(file) {
  if (!file || !file.size) return false;
  return JOB_UPLOAD_EXTS.has(jobUploadExt(file.webkitRelativePath || file.name));
}

async function onFilesSelected(fileList) {
  const pdfOpts = $("pdf-options");
  const listBox = $("upload-file-list");
  state.stagedUpload = null;
  state.prtGroups = [];
  state.prtModelPool = [];
  state.prtExcludedIndices = new Set();

  const raw = Array.from(fileList || []).filter((f) => f && f.size > 0);
  const files = raw.filter(isJobUploadFile);
  const skippedLocal = raw.length - files.length;
  if (!files.length) {
    pdfOpts.classList.add("hidden");
    listBox.classList.add("hidden");
    listBox.innerHTML = "";
    renderPrtGroups();
    syncJobStartButton();
    alert("没有可识别的图纸文件（仅支持 PDF、DWG、PRT、PNG、JPG、JPEG）");
    return;
  }

  const fd = new FormData();
  files.forEach((f) => {
    const name = f.webkitRelativePath || f.name;
    fd.append("files", f, name);
  });

  const res = await fetch("/api/upload/inspect-batch", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "文件检测失败");
  state.stagedUpload = {
    ...data,
    upload_id: data.batch_upload_id,
  };
  state.prtGroups = Array.isArray(data.prt_groups) ? data.prt_groups.map((g) => ({ ...g })) : [];
  state.prtGroups.forEach((g) => syncGroupModelFields(g));
  state.prtExcludedIndices = new Set(
    Array.isArray(data.prt_excluded_file_indices) ? data.prt_excluded_file_indices : [],
  );
  state.prtModelPool = Array.isArray(data.model_pool) ? data.model_pool.map((m) => ({ ...m })) : [];
  recomputePrtModelPool();

  if (skippedLocal) {
    data.skipped = [...(data.skipped || []), ...Array(skippedLocal).fill("unsupported")];
  }
  renderUploadFileList(data);
  renderPrtGroups();
  updatePdfOptionsForBatch(data);
  syncJobStartButton();
}

function prtGroupTitle(group, idx) {
  return group.drawing_filename || `任务 ${idx + 1}`;
}

function prtGroupUnitLabel(group) {
  return group.drawing_filename || `任务`;
}

function loadPrtExcludedIndices(raw) {
  state.prtExcludedIndices = new Set(Array.isArray(raw) ? raw.filter((i) => Number.isInteger(i)) : []);
}

function excludePrtFileIndices(indices) {
  if (!(state.prtExcludedIndices instanceof Set)) loadPrtExcludedIndices([]);
  indices.forEach((i) => {
    if (Number.isInteger(i)) state.prtExcludedIndices.add(i);
  });
}

function isPrtFileExcluded(fileIndex) {
  return state.prtExcludedIndices instanceof Set && state.prtExcludedIndices.has(fileIndex);
}

function groupModelIndices(group) {
  if (Array.isArray(group.model_file_indices)) {
    return group.model_file_indices.filter((i) => Number.isInteger(i));
  }
  if (group.model_file_index != null) return [group.model_file_index];
  return [];
}

function syncGroupModelFields(group) {
  const files = state.stagedUpload?.files || [];
  const indices = groupModelIndices(group);
  group.model_file_indices = indices;
  group.model_filenames = indices.map((i) => files[i]?.filename || "");
  group.model_file_index = indices.length ? indices[0] : null;
  group.model_filename = indices.length ? group.model_filenames[0] : null;
}

function referencedPrtIndices(groups) {
  const refs = new Set();
  (groups || []).forEach((g) => {
    if (g.drawing_file_index != null) refs.add(g.drawing_file_index);
    groupModelIndices(g).forEach((i) => refs.add(i));
  });
  return refs;
}

function ensureOrphanGroups() {
  const files = state.stagedUpload?.files || [];
  const groups = state.prtGroups || [];
  const refs = referencedPrtIndices(groups);
  files.forEach((f, i) => {
    if (f.media_type !== "prt" || refs.has(i) || isPrtFileExcluded(i)) return;
    groups.push({
      group_id: `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`,
      drawing_file_index: i,
      drawing_filename: f.filename || "",
      model_file_indices: [],
      model_filenames: [],
      model_file_index: null,
      model_filename: null,
    });
    refs.add(i);
  });
  state.prtGroups = groups;
}

function recomputePrtModelPool() {
  const files = state.stagedUpload?.files || [];
  const refs = referencedPrtIndices(state.prtGroups || []);
  state.prtModelPool = files
    .map((f, i) =>
      f.media_type === "prt" && !refs.has(i) ? { file_index: i, filename: f.filename || "" } : null,
    )
    .filter(Boolean);
}

function prtDrawingIndices(groups) {
  const set = new Set();
  (groups || []).forEach((g) => {
    if (g.drawing_file_index != null) set.add(g.drawing_file_index);
  });
  return set;
}

/** 手动选模型：本批全部 PRT，仅排除当前组主文件、已绑定项、其他组主文件行。 */
function selectableModelsForGroup(group) {
  const files = state.stagedUpload?.files || [];
  const di = group.drawing_file_index;
  const attached = new Set(groupModelIndices(group));
  const drawingRows = prtDrawingIndices(state.prtGroups || []);
  const opts = [];
  files.forEach((f, i) => {
    if (f.media_type !== "prt") return;
    if (i === di || attached.has(i)) return;
    if (drawingRows.has(i)) return;
    opts.push({ file_index: i, filename: f.filename || "" });
  });
  return opts;
}

function detachModelFromOtherGroups(fileIndex, exceptGroupIdx) {
  (state.prtGroups || []).forEach((g, gi) => {
    if (gi === exceptGroupIdx) return;
    if (!groupModelIndices(g).includes(fileIndex)) return;
    g.model_file_indices = groupModelIndices(g).filter((i) => i !== fileIndex);
    syncGroupModelFields(g);
  });
}

function addModelsToGroup(groupIdx, fileIndices) {
  const group = state.prtGroups[groupIdx];
  if (!group) return;
  fileIndices.forEach((i) => detachModelFromOtherGroups(i, groupIdx));
  const next = new Set(groupModelIndices(group));
  fileIndices.forEach((i) => {
    if (i !== group.drawing_file_index) next.add(i);
  });
  group.model_file_indices = [...next];
  syncGroupModelFields(group);
  ensureOrphanGroups();
  recomputePrtModelPool();
}

function removeModelFromGroup(groupIdx, modelIdx) {
  const group = state.prtGroups[groupIdx];
  if (!group) return;
  group.model_file_indices = groupModelIndices(group).filter((i) => i !== modelIdx);
  syncGroupModelFields(group);
  ensureOrphanGroups();
  recomputePrtModelPool();
}

function deletePrtGroup(idx) {
  const group = state.prtGroups[idx];
  if (!group) return;
  // 排除该组 2D 主文件：不单独建解析/审核任务、不自动成行；解绑文件（含原 2D）仍可被他组选为 3D 模型
  if (group.drawing_file_index != null) {
    excludePrtFileIndices([group.drawing_file_index]);
  }
  state.prtGroups.splice(idx, 1);
  recomputePrtModelPool();
}

function uncombinePrtGroup(idx) {
  const group = state.prtGroups[idx];
  if (!group) return;
  group.model_file_indices = [];
  group.model_filenames = [];
  group.model_file_index = null;
  group.model_filename = null;
  syncGroupModelFields(group);
  ensureOrphanGroups();
  recomputePrtModelPool();
}

function renderPrtGroups() {
  const panel = $("prt-group-panel");
  const list = $("prt-group-list");
  if (!panel || !list) return;

  const groups = state.prtGroups || [];
  const hasPrt = Boolean(state.stagedUpload?.has_prt);

  if (!hasPrt) {
    panel.classList.add("hidden");
    list.innerHTML = "";
    return;
  }

  panel.classList.remove("hidden");
  if (!groups.length) {
    const excludedCount = state.prtExcludedIndices instanceof Set ? state.prtExcludedIndices.size : 0;
    list.innerHTML = excludedCount
      ? `<p class="hint muted sm">暂无待审 PRT 分组（${excludedCount} 个文件已删除，不会建任务）</p>`
      : `<p class="hint muted sm">已检测到 PRT 文件，分组加载中…</p>`;
    return;
  }
  list.innerHTML = groups
    .map((g, idx) => {
      syncGroupModelFields(g);
      const selectable = selectableModelsForGroup(g);
      const modelIndices = groupModelIndices(g);
      const modelChips = modelIndices.length
        ? modelIndices
            .map((mi) => {
              const name = (state.stagedUpload?.files || [])[mi]?.filename || `#${mi}`;
              return `<span class="tag-select-chip prt-model-chip">
                ${escapeHtml(name)}
                <button type="button" class="tag-select-chip-remove" data-prt-remove-model="${idx}:${mi}" aria-label="移除 ${escapeHtml(name)}">×</button>
              </span>`;
            })
            .join("")
        : `<span class="prt-model-empty muted">（暂无模型）</span>`;
      const pickerOptions = selectable.length
        ? selectable
            .map(
              (m) =>
                `<button type="button" class="tag-select-option" data-prt-pick-model="${idx}:${m.file_index}">${escapeHtml(m.filename)}</button>`,
            )
            .join("")
        : `<p class="tag-select-empty muted sm">暂无可选模型</p>`;
      const uncombineBtn = modelIndices.length
        ? `<button type="button" class="btn prt-group-btn sm" data-prt-uncombine="${idx}">清空模型</button>`
        : "";
      return `
      <div class="prt-group-card" data-prt-group-idx="${idx}">
        <div class="prt-group-card-head">
          <span class="prt-group-card-title">任务 ${idx + 1} · ${escapeHtml(prtGroupTitle(g, idx))}</span>
          <button type="button" class="btn sm prt-group-delete-btn" data-prt-delete-group="${idx}">删除该分组</button>
        </div>
        <ul class="prt-group-files">
          <li><strong>2D图纸</strong> · ${escapeHtml(g.drawing_filename || "")}</li>
          <li class="prt-model-row"><strong>3D模型</strong>
            <div class="prt-model-chips">${modelChips}</div>
          </li>
        </ul>
        <div class="prt-group-actions">
          <button type="button" class="btn prt-group-btn sm" data-prt-append="${g.group_id || idx}">新增模型文件</button>
          <div class="prt-model-picker-wrap">
            <span class="sm muted prt-model-picker-label">选择模型</span>
            <div class="tag-select prt-model-picker" data-prt-picker="${idx}">
              <div class="tag-select-box" tabindex="0" role="combobox" aria-expanded="false">
                <span class="tag-select-placeholder">${selectable.length ? "点击选择模型" : "无可选模型"}</span>
                <span class="tag-select-caret" aria-hidden="true">▾</span>
              </div>
              <div class="tag-select-menu hidden" role="listbox">${pickerOptions}</div>
            </div>
          </div>
          ${uncombineBtn}
        </div>
      </div>`;
    })
    .join("");

  list.querySelectorAll("[data-prt-delete-group]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.prtDeleteGroup);
      if (Number.isNaN(idx) || !state.prtGroups[idx]) return;
      const g = state.prtGroups[idx];
      const name = g.drawing_filename || "该分组";
      const msg =
        `确定删除分组「${name}」？\n\n` +
        "该二维图纸不会创建单独的解析和审核任务，但仍可作为其他分组的 3D 模型选用。";
      if (!confirm(msg)) return;
      deletePrtGroup(idx);
      renderPrtGroups();
      persistPrtGroups().catch((e) => alert(e.message));
    });
  });

  list.querySelectorAll("[data-prt-remove-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [gi, mi] = String(btn.dataset.prtRemoveModel || "").split(":").map(Number);
      if (Number.isNaN(gi) || Number.isNaN(mi) || !state.prtGroups[gi]) return;
      removeModelFromGroup(gi, mi);
      renderPrtGroups();
      persistPrtGroups().catch((e) => alert(e.message));
    });
  });

  list.querySelectorAll("[data-prt-uncombine]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.prtUncombine);
      if (Number.isNaN(idx) || !state.prtGroups[idx]) return;
      uncombinePrtGroup(idx);
      renderPrtGroups();
      persistPrtGroups().catch((e) => alert(e.message));
    });
  });

  list.querySelectorAll("[data-prt-append]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.prtAppendGroupId = btn.dataset.prtAppend;
      $("prt-model-append-input")?.click();
    });
  });

  list.querySelectorAll(".prt-model-picker .tag-select-box").forEach((box) => {
    box.addEventListener("click", (e) => {
      if (e.target.closest(".tag-select-chip-remove")) return;
      e.stopPropagation();
      const picker = box.closest(".prt-model-picker");
      const menu = picker?.querySelector(".tag-select-menu");
      if (!menu) return;
      const open = menu.classList.contains("hidden");
      list.querySelectorAll(".prt-model-picker .tag-select-menu").forEach((m) => m.classList.add("hidden"));
      list.querySelectorAll(".prt-model-picker .tag-select-box").forEach((b) => {
        b.classList.remove("open");
        b.setAttribute("aria-expanded", "false");
      });
      if (open) {
        menu.classList.remove("hidden");
        box.classList.add("open");
        box.setAttribute("aria-expanded", "true");
      }
    });
    box.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();
      box.click();
    });
  });

  list.querySelectorAll("[data-prt-pick-model]").forEach((opt) => {
    opt.addEventListener("click", (e) => {
      e.stopPropagation();
      const [gi, mi] = String(opt.dataset.prtPickModel || "").split(":").map(Number);
      if (Number.isNaN(gi) || Number.isNaN(mi) || !state.prtGroups[gi]) return;
      addModelsToGroup(gi, [mi]);
      renderPrtGroups();
      persistPrtGroups().catch((err) => alert(err.message));
    });
  });
}

document.addEventListener("click", (e) => {
  if (e.target.closest(".prt-model-picker")) return;
  document.querySelectorAll(".prt-model-picker .tag-select-menu").forEach((m) => m.classList.add("hidden"));
  document.querySelectorAll(".prt-model-picker .tag-select-box").forEach((b) => {
    b.classList.remove("open");
    b.setAttribute("aria-expanded", "false");
  });
});

async function persistPrtGroups() {
  const uploadId = state.stagedUpload?.upload_id || state.stagedUpload?.batch_upload_id;
  if (!uploadId) return;
  const fd = new FormData();
  fd.append("batch_upload_id", uploadId);
  fd.append("prt_groups", JSON.stringify(state.prtGroups || []));
  fd.append(
    "prt_excluded_file_indices",
    JSON.stringify([...(state.prtExcludedIndices instanceof Set ? state.prtExcludedIndices : [])]),
  );
  const res = await fetch("/api/upload/prt-groups", { method: "PUT", body: fd });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "保存分组失败");
  state.stagedUpload = { ...state.stagedUpload, ...data, upload_id: data.batch_upload_id || uploadId };
  state.prtGroups = Array.isArray(data.prt_groups) ? data.prt_groups.map((g) => ({ ...g })) : state.prtGroups;
  state.prtGroups.forEach((g) => syncGroupModelFields(g));
  loadPrtExcludedIndices(data.prt_excluded_file_indices);
  state.prtModelPool = Array.isArray(data.model_pool) ? data.model_pool.map((m) => ({ ...m })) : [];
  recomputePrtModelPool();
}

async function appendPrtModelFile(file) {
  const uploadId = state.stagedUpload?.upload_id || state.stagedUpload?.batch_upload_id;
  if (!uploadId || !file) return;
  const fd = new FormData();
  fd.append("file", file, file.name);
  const res = await fetch(`/api/upload/batch/${encodeURIComponent(uploadId)}/append`, {
    method: "POST",
    body: fd,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "补充上传失败");

  state.stagedUpload = { ...state.stagedUpload, ...data, upload_id: data.batch_upload_id || uploadId };
  state.prtModelPool = Array.isArray(data.model_pool) ? data.model_pool.map((m) => ({ ...m })) : [];
  if (!state.prtGroups?.length && Array.isArray(data.prt_groups)) {
    state.prtGroups = data.prt_groups.map((g) => ({ ...g }));
  }

  const newFiles = data.files || [];
  const newModel = newFiles[newFiles.length - 1];
  const targetGroupId = state.prtAppendGroupId;
  state.prtAppendGroupId = null;
  if (targetGroupId != null && newModel) {
    const gi = state.prtGroups.findIndex((g) => String(g.group_id) === String(targetGroupId));
    const idx = gi >= 0 ? gi : Number(targetGroupId);
    if (state.prtGroups[idx]) {
      addModelsToGroup(idx, [newFiles.length - 1]);
      await persistPrtGroups();
    }
  }

  renderUploadFileList(data);
  renderPrtGroups();
}

function renderUploadFileList(data) {
  const listBox = $("upload-file-list");
  const files = data.files || [];
  if (!files.length) {
    listBox.classList.add("hidden");
    return;
  }
  listBox.classList.remove("hidden");
  const skipped = (data.skipped || []).length
    ? `<p class="hint muted">已跳过 ${data.skipped.length} 个不支持的文件（仅支持 PDF、DWG、PRT、PNG、JPG、JPEG）</p>`
    : "";
  const rows = files.map((f) => {
    const typeLabel =
      f.media_type === "pdf"
        ? `PDF · ${f.page_count} 页`
        : f.media_type === "dwg"
          ? "DWG"
          : f.media_type === "prt"
            ? "PRT"
            : "图像";
    return `<li>${escapeHtml(f.filename)} <span class="muted">(${typeLabel})</span></li>`;
  }).join("");
  listBox.innerHTML = `
    <p class="sm"><strong>已选 ${files.length} 个文件</strong></p>
    <ul class="upload-files-ul">${rows}</ul>
    ${skipped}`;
}

function updatePdfOptionsForBatch(data) {
  const pdfOpts = $("pdf-options");
  const files = data.files || [];
  const pdfFiles = files.filter((f) => f.media_type === "pdf");
  if (!pdfFiles.length) {
    pdfOpts.classList.add("hidden");
    return;
  }
  pdfOpts.classList.remove("hidden");
  const imageCount = files.length - pdfFiles.length;
  const pageCounts = pdfFiles.map((f) => f.page_count || 1);
  const maxPages = Math.max(...pageCounts, 1);
  const prevMode = $("pdf-pages-mode")?.value || "1";
  $("pdf-page-hint").textContent = `${pdfFiles.length} 个 PDF${imageCount ? `，${imageCount} 个图像` : ""} · 最多 ${maxPages} 页/文件`;

  const mode = $("pdf-pages-mode");
  mode.innerHTML = "";
  const o1 = document.createElement("option");
  o1.value = "1";
  o1.textContent = "每个 PDF 仅第 1 页";
  mode.appendChild(o1);
  const oAll = document.createElement("option");
  oAll.value = "all";
  oAll.textContent = "每个 PDF 全部页面";
  mode.appendChild(oAll);
  const oCustom = document.createElement("option");
  oCustom.value = "custom";
  oCustom.textContent = "自定义页码（如 1,3-5）";
  mode.appendChild(oCustom);
  if (["1", "all", "custom"].includes(prevMode)) mode.value = prevMode;
}

function getPagesSpec() {
  if (!state.stagedUpload) return "1";
  const files = state.stagedUpload.files || [];
  const hasPdf = files.length
    ? files.some((f) => f.media_type === "pdf")
    : state.stagedUpload.media_type === "pdf";
  if (!hasPdf) return "1";
  const mode = $("pdf-pages-mode").value;
  if (mode === "all") return "all";
  if (mode === "custom") return $("pdf-pages-custom").value.trim() || "1";
  return "1";
}

async function loadRuleEditorSchema() {
  state.ruleEditorSchemaStatus = "loading";
  try {
    state.ruleEditorSchema = await api("/api/rule-editor/schema");
    globalThis.RuleEditorConditions?.setSchema?.(state.ruleEditorSchema);
    const n = state.ruleEditorSchema?.dimensionTypes?.length ?? 0;
    state.ruleEditorSchemaStatus = n > 0 ? "ok" : "empty";
    console.info(`[rule-editor] Schema 已加载 dimensionTypes=${n}`);
  } catch (e) {
    console.error("[rule-editor] Schema 加载失败:", e);
    state.ruleEditorSchema = { dimensionTypes: [], ruleEditor: {} };
    state.ruleEditorSchemaStatus = "error";
  }
  renderRuleConditions();
}

async function loadMeta() {
  state.meta = await api("/api/meta");
  fillTargetSelect();
  populateRuleFilters();
  populateRerunRuleFilters();
}

async function loadRules() {
  const [rules, orderRes] = await Promise.all([
    api("/api/rules"),
    api("/api/rules/order").catch(() => ({ by_package: {} })),
  ]);
  state.rules = rules;
  state.ruleOrders = orderRes?.by_package || {};
  renderRules();
  populateRuleFilters();
  populateRerunRuleFilters();
  populateJobFilterSelects();
  if (state.jobs.length) renderJobs();
}

async function loadJobs() {
  state.jobs = await api("/api/jobs");
  state.jobProgressSnapshots = Object.fromEntries(
    state.jobs.map((j) => [j.job_id, snapshotJobProgress(j)]),
  );
  renderJobsListIfChanged(state.jobs);
  ensureInProgressJobsPoll();
}

function ensureJobsLoaded() {
  if (state.jobs.length && !state.jobsLoadPromise) {
    renderJobPickers();
    return Promise.resolve(state.jobs);
  }
  if (state.jobsLoadPromise) return state.jobsLoadPromise;
  ["parse-job-picker", "report-job-picker"].forEach((id) => {
    const box = $(id);
    if (box && !state.jobs.length) {
      box.innerHTML = `<p class="muted sm">正在加载任务列表…</p>`;
    }
  });
  state.jobsLoadPromise = loadJobs()
    .catch((e) => {
      const msg = e.message || "加载失败";
      ["parse-job-picker", "report-job-picker"].forEach((id) => {
        const box = $(id);
        if (box) box.innerHTML = `<p class="muted sm">任务加载失败：${escapeHtml(msg)}</p>`;
      });
      throw e;
    })
    .finally(() => {
      state.jobsLoadPromise = null;
    });
  return state.jobsLoadPromise;
}

let _ruleEditSaveResolve = null;

function renderRuleEditSavePackageBadges(packageIds) {
  const box = $("rule-edit-save-packages");
  if (!box) return;
  const ids = (packageIds || []).filter((id) => id && id !== "all_rules");
  if (!ids.length) {
    box.innerHTML = `<span class="muted sm">（仅属于「全部规则」）</span>`;
    return;
  }
  box.innerHTML = ids
    .map(
      (id) =>
        `<span class="nl-overlap-badge is-pkg" title="${escapeHtml(id)}">${escapeHtml(packageNameById(id))}</span>`,
    )
    .join("");
}

function confirmRuleEditSaveScope(rule) {
  return new Promise((resolve) => {
    const modal = $("rule-edit-save-modal");
    if (!modal) {
      resolve("confirm");
      return;
    }
    const pkgIds = rulePackageIds(rule || {});
    const intro = $("rule-edit-save-intro");
    if (intro) {
      intro.textContent =
        pkgIds.filter((id) => id !== "all_rules").length > 1
          ? "所做的修改会在该规则所属的全部规则包中生效："
          : "保存后，该规则在其所属规则包中的内容将同步更新。";
    }
    renderRuleEditSavePackageBadges(pkgIds);
    _ruleEditSaveResolve = resolve;
    modal.classList.remove("hidden");
  });
}

function closeRuleEditSaveModal(result) {
  $("rule-edit-save-modal")?.classList.add("hidden");
  if (_ruleEditSaveResolve) {
    _ruleEditSaveResolve(result);
    _ruleEditSaveResolve = null;
  }
}

async function persistRulePayload(body, editId) {
  let rule;
  if (editId) {
    rule = await api(`/api/rules/${editId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    await saveSavedExampleDescriptions(rule.rule_id);
  } else {
    rule = await api("/api/rules", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  await replaceRotatedSavedExamples(rule.rule_id);
  await uploadExampleRows("reference-example-rows", "reference", rule.rule_id);
  if (body.rule_category !== "structured" && body.rule_type === "KNOWN_ANNOTATION") {
    await uploadExampleRows("positive-example-rows", "positive", rule.rule_id);
    await uploadExampleRows("negative-example-rows", "negative", rule.rule_id);
  }

  resetRuleForm();
  closeRuleFormModal();
  await loadRules();
  alert(editId ? "规则已更新" : "规则已保存");
  return rule;
}

async function saveRuleAsCopy(sourceRuleId, body) {
  const currentPkg = state.selectedPackageId || "all_rules";
  const payload = {
    ...body,
    source_rule_id: sourceRuleId,
    package_ids: [currentPkg],
    package_id: currentPkg,
  };
  const rule = await api("/api/rules/save-as-copy", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  await replaceRotatedSavedExamples(rule.rule_id);
  await uploadExampleRows("reference-example-rows", "reference", rule.rule_id);
  if (body.rule_category !== "structured" && body.rule_type === "KNOWN_ANNOTATION") {
    await uploadExampleRows("positive-example-rows", "positive", rule.rule_id);
    await uploadExampleRows("negative-example-rows", "negative", rule.rule_id);
  }
  resetRuleForm();
  closeRuleFormModal();
  await loadRules();
  alert(`已另存为新规则「${rule.name || rule.rule_id}」`);
}

async function saveRule() {
  const editId = $("rule-edit-id").value.trim();
  const card = ensureRuleFormCardAliases();
  const isNlEntry = (state.ruleEntryMode || "natural_language") !== "structured";
  if (isNlEntry && window.NlRuleEntry && card?.querySelector(".rule-entry-shell")) {
    const entryTab = window.NlRuleEntry.getActiveEntryTab?.(card) || "nl";
    if (entryTab === "nl") {
      if (!window.NlRuleEntry.canSaveNaturalLanguage?.(card)) {
        const smartOn = state.meta?.ui?.nl_rule_smart_validate_enabled !== false;
        const preflightOn = state.meta?.ui?.nl_rule_preflight_to_structured_enabled !== false;
        if (!smartOn) {
          alert("请先输入自然语言规则后再保存。");
        } else if (!preflightOn) {
          alert("请先完成「智能理解」并确认后再保存自然语言规则。");
        } else {
          alert("请先完成「规则预检与解析」；若无法结构化，需「智能理解」并确认后再保存自然语言规则。");
        }
        return;
      }
    } else if (!window.NlRuleEntry.canSaveStructured?.(card)) {
      alert("请先成功解析为结构化规则后再保存。");
      return;
    }
  }
  validateRuleFormMetaFields();
  const body = readRuleFormPayload();
  validateRuleFormPayload(body);

  // 自然语言 / 结构化：保存前跑库内重复/冲突提示（可继续保存）
  if (window.NlRuleEntry?.confirmNlOverlapBeforeSave) {
    const card = ensureRuleFormCardAliases();
    const ok = await window.NlRuleEntry.confirmNlOverlapBeforeSave(card, body);
    if (!ok) return;
  }

  if (editId) {
    const existing = state.rules.find((r) => r.rule_id === editId);
    const choice = await confirmRuleEditSaveScope(existing);
    if (choice === "cancel") return;
    if (choice === "save-as-copy") {
      const copyBody = readRuleFormPayload();
      validateRuleFormPayload(copyBody);
      await saveRuleAsCopy(editId, copyBody);
      return;
    }
  }

  await persistRulePayload(body, editId);
}
window.saveDiRuleForm = saveRule;

function clearJobLog() {
  const box = $("job-log");
  if (!box) return;
  box.innerHTML = "";
  box.classList.add("hidden");
  clearBatchProgressBoard();
}

function appendJobLog(text, cls = "info") {
  const box = $("job-log");
  if (!box) return;
  box.classList.remove("hidden");
  const line = document.createElement("div");
  line.className = `log-line ${cls}`;
  line.textContent = text;
  box.appendChild(line);
  box.scrollTop = box.scrollHeight;
}

function clearBatchProgressBoard() {
  const board = $("job-batch-progress");
  if (!board) return;
  board.innerHTML = "";
  board.classList.add("hidden");
  state.batchProgress = null;
}

function _batchTrackChipClass(st) {
  const s = String(st || "pending").toLowerCase();
  // pass=审核通过；fail=审核不通过；failed=任务/系统失败
  if (s === "done" || s === "pass") return "is-done";
  if (s === "fail") return "is-reject";
  if (s === "failed" || s === "error") return "is-fail";
  if (s === "running" || s === "parsing" || s === "auditing") return "is-running";
  if (s === "queued" || s === "pending") return s === "queued" ? "is-queued" : "is-pending";
  if (s === "skipped" || s === "skip") return "is-skip";
  return "is-pending";
}

function _batchTrackLabel(st, { conclusion = false, track = "" } = {}) {
  const map = {
    pending: "等待",
    queued: "已入队",
    running: "进行中",
    parsing: "解析中",
    auditing: "审核中",
    await_audit: "待审核",
    done: "完成",
    pass: "通过",
    fail: "不通过",
    failed: "失败",
    error: "失败",
    skipped: "跳过",
    skip: "跳过",
  };
  const key = String(st || "pending").toLowerCase();
  // 分轨列：running 按轨显示「解析中/审核中」，避免和「已入队」混淆
  if (key === "running") {
    if (track === "audit") return "审核中";
    if (track === "text" || track === "annotations") return "解析中";
  }
  const base = map[key] || String(st || "等待");
  // 总状态列：通过/不通过/失败 加「审核结论：」前缀，避免与流程态混淆
  if (conclusion && (key === "pass" || key === "fail" || key === "failed" || key === "error")) {
    return `审核结论：${base}`;
  }
  return base;
}

function initBatchProgressBoard(units, { title = "" } = {}) {
  const board = $("job-batch-progress");
  if (!board) return;
  const rows = (units || []).map((u, i) => ({
    index: i,
    label: u.label || `任务 ${i + 1}`,
    jobIds: [],
    enqueue: "pending",
    text: "pending",
    annotations: "pending",
    audit: "pending",
    overall: "pending",
    error: "",
  }));
  state.batchProgress = { rows, title: title || "" };
  board.classList.remove("hidden");
  board.innerHTML = `
    <div class="job-batch-summary" data-batch-summary></div>
    <div class="job-batch-bar" aria-hidden="true"><span data-batch-bar></span></div>
    <div class="job-batch-rows" data-batch-rows></div>`;
  const rowsBox = board.querySelector("[data-batch-rows]");
  rows.forEach((row) => {
    const el = document.createElement("div");
    el.className = "job-batch-row";
    el.dataset.batchIdx = String(row.index);
    el.innerHTML = `
      <div class="job-batch-name" title="${escapeHtml(row.label)}">
        <span class="idx">${row.index + 1}/${rows.length}</span>${escapeHtml(row.label)}
      </div>
      <div class="job-batch-chip is-pending" data-chip="text"><span class="chip-label">文本</span><span class="chip-val">等待</span></div>
      <div class="job-batch-chip is-pending" data-chip="annotations"><span class="chip-label">标注</span><span class="chip-val">等待</span></div>
      <div class="job-batch-chip is-pending" data-chip="audit"><span class="chip-label">审核</span><span class="chip-val">等待</span></div>
      <div class="job-batch-overall is-pending" data-overall>等待</div>`;
    rowsBox.appendChild(el);
  });
  renderBatchProgressBoard();
}

function _chipTimingText(key, st, timing) {
  const settled = st === "done" || st === "failed" || st === "fail" || st === "pass";
  if (!settled || !timing) return "";
  if (key === "audit") return formatElapsedSuffix(timing.auditElapsed, 0).trim();
  if (key === "text") return formatElapsedSuffix(timing.textElapsed, timing.textCad).trim();
  if (key === "annotations") return formatElapsedSuffix(timing.annElapsed, timing.annCad).trim();
  return "";
}

function _setBatchChip(rowEl, key, st, timing) {
  const chip = rowEl.querySelector(`[data-chip="${key}"]`);
  if (!chip) return;
  chip.className = `job-batch-chip ${_batchTrackChipClass(st)}`;
  const val = chip.querySelector(".chip-val");
  if (val) val.textContent = _batchTrackLabel(st, { track: key });
  let extra = chip.querySelector(".chip-time");
  if (!extra) {
    extra = document.createElement("span");
    extra.className = "chip-time";
    chip.appendChild(extra);
  }
  extra.textContent = _chipTimingText(key, st, timing);
}

function renderBatchProgressBoard() {
  const board = $("job-batch-progress");
  const bp = state.batchProgress;
  if (!board || !bp) return;
  const rows = bp.rows || [];
  let queued = 0;
  let running = 0;
  let done = 0;
  let rejected = 0;
  let failed = 0;

  rows.forEach((row) => {
    const el = board.querySelector(`[data-batch-idx="${row.index}"]`);
    if (!el) return;
    // 入队阶段尚未有 job：用 enqueue 映射到三列
    if (!row.jobIds.length) {
      const enq = row.enqueue || "pending";
      const mapped = enq === "failed" ? "failed" : enq === "queued" ? "queued" : "pending";
      _setBatchChip(el, "text", mapped, null);
      _setBatchChip(el, "annotations", mapped, null);
      _setBatchChip(el, "audit", mapped, null);
      row.overall = enq === "failed" ? "failed" : enq === "queued" ? "queued" : "pending";
    } else {
      const timing = {
        textElapsed: row.textElapsed,
        textCad: row.textCad,
        annElapsed: row.annElapsed,
        annCad: row.annCad,
        auditElapsed: row.auditElapsed,
      };
      _setBatchChip(el, "text", row.text, timing);
      _setBatchChip(el, "annotations", row.annotations, timing);
      _setBatchChip(el, "audit", row.audit, timing);
    }
    const overallEl = el.querySelector("[data-overall]");
    if (overallEl) {
      overallEl.className = `job-batch-overall ${_batchTrackChipClass(row.overall)}`;
      overallEl.textContent = _batchTrackLabel(row.overall, { conclusion: true });
      if (row.error) overallEl.title = row.error;
      else if (row.overall === "fail") overallEl.title = "规则审核未通过（流程已跑完）";
      else if (row.overall === "pass") overallEl.title = "规则审核通过";
      else if (row.overall === "failed") overallEl.title = row.error || "任务执行失败";
    }
    el.classList.toggle("is-done", row.overall === "done" || row.overall === "pass");
    el.classList.toggle("is-reject", row.overall === "fail");
    el.classList.toggle("is-fail", row.overall === "failed");
    el.classList.toggle(
      "is-run",
      row.overall === "running"
        || row.overall === "queued"
        || row.overall === "parsing"
        || row.overall === "auditing"
        || row.overall === "await_audit",
    );

    if (row.overall === "failed" || row.enqueue === "failed") failed += 1;
    else if (row.overall === "fail") rejected += 1;
    else if (row.overall === "done" || row.overall === "pass") done += 1;
    else if (
      row.overall === "running"
      || row.overall === "parsing"
      || row.overall === "auditing"
      || row.overall === "await_audit"
    ) running += 1;
    else if (row.overall === "queued" || row.enqueue === "queued") queued += 1;
    else if (row.enqueue !== "pending") running += 1;
  });

  const total = rows.length;
  const finished = done + failed + rejected;
  const summary = board.querySelector("[data-batch-summary]");
  if (summary) {
    summary.innerHTML = `
      <span class="batch-sum-item"><strong>${total}</strong> 张图纸</span>
      <span class="batch-sum-item run"><strong>${running}</strong> 处理中</span>
      <span class="batch-sum-item"><strong>${queued}</strong> 排队</span>
      <span class="batch-sum-item ok"><strong>${done}</strong> 审核结论：通过</span>
      <span class="batch-sum-item reject"><strong>${rejected}</strong> 审核结论：不通过</span>
      <span class="batch-sum-item err"><strong>${failed}</strong> 审核结论：失败</span>
      <span class="batch-sum-item muted">${escapeHtml(bp.title || "")}</span>`;
  }
  const bar = board.querySelector("[data-batch-bar]");
  if (bar) {
    const pct = total ? Math.round((finished / total) * 100) : 0;
    bar.style.width = `${pct}%`;
  }
}

function updateBatchUnitEnqueue(index, { status, jobIds = [], jobs = [], error = "" } = {}) {
  const bp = state.batchProgress;
  if (!bp?.rows?.[index]) return;
  const row = bp.rows[index];
  row.enqueue = status || row.enqueue;
  if (jobIds.length) row.jobIds = jobIds;
  if (error) row.error = error;
  // 入队响应立刻写入 state.jobs，避免找不到 job
  (jobs || []).forEach((j) => {
    if (!j?.job_id) return;
    const idx = state.jobs.findIndex((x) => x.job_id === j.job_id);
    if (idx >= 0) state.jobs[idx] = { ...state.jobs[idx], ...j };
    else state.jobs.unshift(j);
  });
  if (status === "failed") {
    row.text = "failed";
    row.annotations = "failed";
    row.audit = "failed";
    row.overall = "failed";
  } else if (status === "queued") {
    // 刚入队：一律「已入队」。是否「解析中」看 track 是否真 running（由 sync 判定）
    row.text = "queued";
    row.annotations = "queued";
    row.audit = "pending";
    row.overall = "queued";
  }
  syncBatchProgressFromJobs();
}

function _mergeTrackStates(states) {
  const list = (states || []).map((s) => String(s || "pending").toLowerCase());
  if (!list.length) return "pending";
  if (list.every((s) => s === "skipped" || s === "skip")) return "skipped";
  const active = list.filter((s) => s !== "skipped" && s !== "skip");
  if (!active.length) return "skipped";
  if (active.some((s) => s === "failed" || s === "fail")) return "failed";
  if (active.some((s) => s === "running" || s === "parsing" || s === "auditing")) return "running";
  if (active.some((s) => s === "pending" || s === "queued")) {
    return active.some((s) => s === "done") ? "running" : (active.includes("queued") ? "queued" : "pending");
  }
  if (active.every((s) => s === "done" || s === "pass")) return "done";
  return active[0] || "pending";
}

/**
 * 解析轨芯片：严格按 track 状态。
 * - running → 解析中
 * - pending 且任务已入队 → 已入队（job=PARSING 只表示进了队列，Worker 未必开跑）
 * - skipped/done/failed 原样
 */
function _chipFromParseTrack(rawState) {
  const st = String(rawState || "pending").toLowerCase();
  if (st === "done" || st === "failed" || st === "skipped") return st;
  if (st === "running" || st === "parsing") return "parsing";
  if (st === "pending" || st === "queued") return "queued";
  return st;
}

function _chipFromAuditTrack(rawState, { parseReady, jobAuditing }) {
  const st = String(rawState || "pending").toLowerCase();
  if (st === "done" || st === "failed" || st === "skipped") return st;
  if (st === "running" || st === "auditing") return "auditing";
  if (!parseReady) return "pending";
  // 解析已齐：后端刚切审核或 audit 仍 pending → 审核中（避免闪过「等待」就 DONE）
  if (jobAuditing || st === "pending" || st === "queued") return "auditing";
  return st;
}

function _parseTrackSettled(st) {
  const s = String(st || "").toLowerCase();
  return s === "done" || s === "failed" || s === "skipped";
}

function syncBatchProgressFromJobs() {
  const bp = state.batchProgress;
  if (!bp?.rows?.length) return;
  bp.rows.forEach((row) => {
    if (!row.jobIds?.length) return;
    const jobs = row.jobIds
      .map((id) => state.jobs.find((j) => j.job_id === id))
      .filter(Boolean);
    if (!jobs.length) return;

    const textRaw = _mergeTrackStates(jobs.map((j) => j.parse_status?.text || "pending"));
    const annRaw = _mergeTrackStates(jobs.map((j) => j.parse_status?.annotations || "pending"));
    const auditRaw = _mergeTrackStates([
      ...jobs.map((j) => j.audit_status?.text || "pending"),
      ...jobs.map((j) => j.audit_status?.annotations || "pending"),
    ]);
    const parseReady = _parseTrackSettled(textRaw) && _parseTrackSettled(annRaw);
    const jobAuditing = jobs.some((j) => String(j.status || "").toUpperCase() === "AUDITING");
    const anyTerminalFail = jobs.every((j) => String(j.status || "").toUpperCase() === "FAILED");
    const allTerminal = jobs.every(isJobTerminal);

    row.text = _chipFromParseTrack(textRaw);
    row.annotations = _chipFromParseTrack(annRaw);
    row.audit = _chipFromAuditTrack(auditRaw, { parseReady, jobAuditing });
    row.textElapsed = Math.max(0, ...jobs.map((j) => Number(j.parse_status?.text_elapsed_sec || 0) || 0));
    row.textCad = Math.max(0, ...jobs.map((j) => Number(j.parse_status?.text_cad_elapsed_sec || 0) || 0));
    row.annElapsed = Math.max(0, ...jobs.map((j) => Number(j.parse_status?.annotations_elapsed_sec || 0) || 0));
    row.annCad = Math.max(0, ...jobs.map((j) => Number(j.parse_status?.annotations_cad_elapsed_sec || 0) || 0));
    row.auditElapsed = Math.max(0, ...jobs.map((j) => auditElapsedSec(j.audit_status)));

    if (anyTerminalFail) {
      row.overall = "failed";
      row.error = jobs.map((j) => j.error_message).filter(Boolean).join("；") || row.error;
    } else if (allTerminal && jobs.some((j) => String(j.status || "").toUpperCase() === "DONE")) {
      const fails = jobs.filter((j) => String(j.status || "").toUpperCase() === "FAILED");
      if (fails.length) {
        row.overall = "failed";
        row.error = fails.map((j) => j.error_message).filter(Boolean).join("；");
      } else {
        const overalls = jobs.map((j) => j.overall_status || j.report?.overall_status || "").filter(Boolean);
        row.overall = overalls.includes("FAIL") ? "fail" : (overalls.includes("PASS") ? "pass" : "done");
      }
    } else if (jobAuditing || row.audit === "auditing" || row.audit === "running" || parseReady) {
      // 解析已齐即进入审核阶段（含 audit 尚未标 running 的瞬间），避免直接跳到完成
      row.audit = row.audit === "done" || row.audit === "failed" ? row.audit : "auditing";
      row.overall = "auditing";
    } else if (row.text === "parsing" || row.annotations === "parsing") {
      row.overall = "parsing";
    } else if (row.text === "queued" || row.annotations === "queued" || row.text === "pending") {
      row.overall = "queued";
    } else {
      row.overall = "running";
    }
  });
  renderBatchProgressBoard();
}

function trackStatusText(status) {
  const map = {
    pending: "等待中",
    running: "进行中（后台）",
    done: "成功",
    failed: "失败",
    skipped: "未启用",
  };
  return map[status] || status;
}

function logParseJobs(jobs, prefix = "  └") {
  jobs.forEach((j) => {
    const pageNote = j.total_pages > 1 ? ` 第 ${j.page_1based}/${j.total_pages} 页` : "";
    const label = `${prefix}${pageNote ? ` ${pageNote}` : ""}`;
    if (j.status === "FAILED") {
      appendJobLog(`${label} 解析失败：${j.error_message || "未知错误"}`, "err");
      return;
    }
    const ps = j.parse_status || {};
    if (ps.text && ps.text !== "skipped") {
      const cls = ps.text === "failed" ? "err" : ps.text === "done" ? "ok" : "info";
      appendJobLog(`${label} 文本区域解析：${trackStatusText(ps.text)}`, cls);
    }
    if (ps.annotations && ps.annotations !== "skipped") {
      const cls = ps.annotations === "failed" ? "err" : ps.annotations === "done" ? "ok" : "info";
      appendJobLog(`${label} 标注信息解析：${trackStatusText(ps.annotations)}`, cls);
    }
    if (ps.text === "failed" || ps.annotations === "failed") {
      appendJobLog(`${label} 解析未全部成功`, "err");
    } else if (ps.text === "done" && (ps.annotations === "done" || ps.annotations === "skipped")) {
      appendJobLog(`${label} 解析完成`, "ok");
    } else if (ps.annotations === "running" || ps.text === "running") {
      appendJobLog(`${label} 同步解析已完成，部分任务后台继续`, "info");
    }
  });
}

function logAuditJob(j, prefix = "  └") {
  const pageNote = j.total_pages > 1 ? ` 第 ${j.page_1based}/${j.total_pages} 页` : "";
  const label = `${prefix}${pageNote ? ` ${pageNote}` : ""}`;
  if (j.status === "FAILED") {
    appendJobLog(`${label} 审核失败：${j.error_message || "未知错误"}`, "err");
    return;
  }
  const overall = j.report?.overall_status || j.overall_status || "完成";
  const summary = j.report?.summary;
  const passed = summary?.passed;
  const total = summary?.total_rules;
  const detail = passed != null && total != null ? `（${passed}/${total} 条规则通过）` : "";
  appendJobLog(`${label} 审核结果：${overall}${detail}`, overall === "PASS" ? "ok" : "err");
}

async function auditParsedJob(jobId, ruleIds) {
  return api(`/api/jobs/${jobId}/rerun`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rule_ids: ruleIds }),
  });
}

/** 批量审核并行入队上限（对齐 gateway worker，避免一次打爆下游）。 */
const BATCH_AUDIT_ENQUEUE_CONCURRENCY = 6;

function newSharedBatchId() {
  if (globalThis.crypto?.randomUUID) {
    return crypto.randomUUID().replace(/-/g, "").slice(0, 12);
  }
  return `${Date.now().toString(16)}${Math.random().toString(16).slice(2, 8)}`.slice(0, 12);
}

async function mapWithConcurrency(items, concurrency, worker) {
  const n = items.length;
  const results = new Array(n);
  let next = 0;
  const limit = Math.max(1, Math.min(concurrency || 1, n || 1));
  async function runOne() {
    while (true) {
      const i = next;
      next += 1;
      if (i >= n) return;
      results[i] = await worker(items[i], i);
    }
  }
  await Promise.all(Array.from({ length: limit }, () => runOne()));
  return results;
}

async function waitForBatchJobs(jobIds, { timeoutMs = 3 * 3600 * 1000, pollMs = 400 } = {}) {
  const ids = [...new Set((jobIds || []).filter(Boolean))];
  if (!ids.length) return [];
  const t0 = Date.now();
  let lastSig = "";
  // 批量等待期间只用轻量 progress 轮询，避免与 ensureInProgressJobsPoll 叠打完整详情
  stopInProgressJobsPoll();
  while (true) {
    await refreshBatchJobProgress(ids);
    syncBatchProgressFromJobs();
    let running = 0;
    let done = 0;
    let failed = 0;
    const settled = [];
    for (const id of ids) {
      const j = state.jobs.find((x) => x.job_id === id);
      if (!j) {
        running += 1;
        continue;
      }
      if (isJobTerminal(j)) {
        if (String(j.status || "").toUpperCase() === "FAILED") failed += 1;
        else done += 1;
        settled.push(j);
      } else {
        running += 1;
      }
    }
    const bp = state.batchProgress;
    const parsing = bp?.rows?.filter((r) => r.overall === "parsing").length || 0;
    const auditing = bp?.rows?.filter((r) => r.overall === "auditing").length || 0;
    const sig = `${done}/${failed}/${running}/${parsing}/${auditing}`;
    if (sig !== lastSig) {
      lastSig = sig;
      if (running > 0) {
        const parts = [`完成 ${done + failed}/${ids.length}`];
        if (parsing) parts.push(`解析 ${parsing}`);
        if (auditing) parts.push(`审核 ${auditing}`);
        if (running - parsing - auditing > 0) parts.push(`其它 ${Math.max(0, running - parsing - auditing)}`);
        $("job-status").textContent = `处理中：${parts.join(" · ")}`;
      } else {
        $("job-status").textContent =
          `批量完成：${done}/${ids.length}` + (failed ? `，审核结论：失败 ${failed}` : "");
      }
    }
    if (running === 0) return settled;
    if (Date.now() - t0 > timeoutMs) {
      throw new Error(`批量等待超时（${Math.round(timeoutMs / 60000)} 分钟），仍有 ${running} 个任务未结束`);
    }
    await new Promise((r) => setTimeout(r, pollMs));
  }
}

async function runJob() {
  const filesInput = $("drawing-files");
  const folderInput = $("drawing-folder");
  if (!state.stagedUpload && (filesInput?.files?.length || folderInput?.files?.length)) {
    await onFilesSelected(filesInput.files.length ? filesInput.files : folderInput.files);
  }
  if (!state.stagedUpload) {
    alert("请先选择图纸文件或文件夹");
    return;
  }
  const packageIds = readJobPackageIdsFromForm();
  if (!packageIds.length) {
    alert("请至少选择一个审核规则包");
    return;
  }
  const ruleIds = resolveRuleIdsFromPackages(packageIds);
  if (!ruleIds.length) {
    alert("所选规则包内无可用规则");
    return;
  }

  const runBtn = $("btn-start-audit");
  if (runBtn) runBtn.disabled = true;
  clearJobLog();
  stopInProgressJobsPoll();
  stopParsePoll();

  const uploadId = state.stagedUpload.upload_id || state.stagedUpload.batch_upload_id;
  const files = state.stagedUpload.files?.length
    ? state.stagedUpload.files
    : [{ filename: state.stagedUpload.filename || "图纸" }];
  const usePrtGrouping = Boolean(state.stagedUpload?.has_prt);
  const prtGroups = usePrtGrouping ? (state.prtGroups || []) : [];
  const nonPrtIndices = state.stagedUpload?.non_prt_file_indices || [];
  const workUnits = [];
  if (usePrtGrouping) {
    if (!prtGroups.length && !nonPrtIndices.length) {
      throw new Error("没有可审核的任务单元（已删除的分组不会建任务）");
    }
    prtGroups.forEach((g, i) => {
      workUnits.push({
        kind: "prt_group",
        index: i,
        label: prtGroupUnitLabel(g) || `PRT 组 ${i + 1}`,
        group: g,
      });
    });
    nonPrtIndices.forEach((i) => {
      workUnits.push({ kind: "file", index: i, label: files[i]?.filename || `文件 ${i + 1}` });
    });
  } else {
    files.forEach((f, i) => {
      workUnits.push({ kind: "file", index: i, label: f.filename || `文件 ${i + 1}` });
    });
  }
  const unitCount = workUnits.length;
  const taskName = $("task-name").value.trim();
  const pages = getPagesSpec();
  const sharedBatchId = newSharedBatchId();
  const enqueueLimit = Math.min(BATCH_AUDIT_ENQUEUE_CONCURRENCY, unitCount);
  const allJobs = [];
  let focusJobId = null;
  let enqueueDone = 0;
  // 入队过程中就开始刷进度，避免等全部入队完才看到「解析中」
  let enqueueProgressTimer = null;
  const stopEnqueueProgressPump = () => {
    if (enqueueProgressTimer != null) {
      clearInterval(enqueueProgressTimer);
      enqueueProgressTimer = null;
    }
  };
  const startEnqueueProgressPump = () => {
    if (enqueueProgressTimer != null) return;
    enqueueProgressTimer = setInterval(() => {
      const ids = allJobs.map((j) => j.job_id).filter(Boolean);
      if (!ids.length) return;
      refreshBatchJobProgress(ids)
        .then(() => syncBatchProgressFromJobs())
        .catch(() => {});
    }, 400);
  };

  initBatchProgressBoard(workUnits, {
    title: `${packageIds.length} 个规则包 · ${ruleIds.length} 条规则`,
  });
  appendJobLog(
    `开始批量审核：${unitCount} 张图纸（进度见上方列表，仅失败会写详细日志）`,
  );
  $("job-status").textContent = `入队 0/${unitCount}…`;

  try {
    if (usePrtGrouping) {
      await persistPrtGroups().catch(() => {});
    }

    const enqueueErrors = [];
    await mapWithConcurrency(workUnits, enqueueLimit, async (unit, i) => {
      const fname = unit.label;
      let runRes;
      try {
        if (unit.kind === "prt_group") {
          const fd = new FormData();
          fd.append("batch_upload_id", uploadId);
          fd.append("prt_group", JSON.stringify(unit.group));
          fd.append("rule_ids", JSON.stringify(ruleIds));
          fd.append("package_ids", JSON.stringify(packageIds));
          fd.append("task_name", taskName);
          fd.append("shared_batch_id", sharedBatchId);
          runRes = await fetch("/api/jobs/run-batch-group", { method: "POST", body: fd });
        } else {
          const fd = new FormData();
          fd.append("batch_upload_id", uploadId);
          fd.append("file_index", String(unit.index));
          fd.append("rule_ids", JSON.stringify(ruleIds));
          fd.append("package_ids", JSON.stringify(packageIds));
          fd.append("pages", pages);
          fd.append("task_name", taskName);
          fd.append("shared_batch_id", sharedBatchId);
          runRes = await fetch("/api/jobs/run-batch-file", { method: "POST", body: fd });
        }
        const runData = await runRes.json();
        if (!runRes.ok) throw new Error(runData.detail || "入队失败");
        const jobs = runData.jobs?.length ? runData.jobs : (runData.job_id ? [runData] : []);
        const jobIds = jobs.map((j) => j.job_id).filter(Boolean);
        updateBatchUnitEnqueue(i, { status: "queued", jobIds, jobs });
        for (const j of jobs) {
          allJobs.push(j);
          if (!focusJobId && j?.job_id && j.status !== "FAILED") focusJobId = j.job_id;
        }
        startEnqueueProgressPump();
      } catch (err) {
        enqueueErrors.push(`${fname}: ${err.message || err}`);
        updateBatchUnitEnqueue(i, { status: "failed", error: String(err.message || err) });
        appendJobLog(`入队失败 [${i + 1}/${unitCount}] ${fname}：${err.message || err}`, "err");
      } finally {
        enqueueDone += 1;
        $("job-status").textContent = `入队 ${enqueueDone}/${unitCount}…`;
      }
    });

    stopEnqueueProgressPump();

    if (!allJobs.length) {
      throw new Error(enqueueErrors[0] || "没有成功入队的任务");
    }
    if (enqueueErrors.length) {
      appendJobLog(`部分入队失败 ${enqueueErrors.length}/${unitCount}，其余继续后台执行`, "err");
    }

    // 入队后先轻量合并到列表，批量等待期间不再启动完整详情轮询
    await loadJobs().catch(() => {});
    syncBatchProgressFromJobs();
    if (focusJobId) {
      state.currentParseJobId = focusJobId;
      state.currentReportJobId = focusJobId;
    }

    const jobIds = allJobs.map((j) => j.job_id).filter(Boolean);
    appendJobLog(`入队完成 ${jobIds.length} 个任务，后台解析/审核中…`, "info");
    const settled = await waitForBatchJobs(jobIds);
    syncBatchProgressFromJobs();

    const failJobs = settled.filter((j) => String(j.status || "").toUpperCase() === "FAILED");
    for (const j of failJobs) {
      appendJobLog(
        `审核结论：失败 — ${j.source_filename || j.job_id} — ${j.error_message || "未知错误"}`,
        "err",
      );
    }

    const doneN = settled.filter((j) => String(j.status || "").toUpperCase() === "DONE").length;
    const failN = failJobs.length;
    const passN = settled.filter((j) => (j.overall_status || j.report?.overall_status) === "PASS").length;
    const rejectN = settled.filter((j) => (j.overall_status || j.report?.overall_status) === "FAIL").length;
    if (settled.length === 1) {
      const one = settled[0];
      const oc = one.overall_status || one.report?.overall_status || one.status;
      $("job-status").textContent =
        oc === "PASS" ? "审核结论：通过"
          : oc === "FAIL" ? "审核结论：不通过"
            : String(one.status || "").toUpperCase() === "FAILED" ? "审核结论：失败"
              : `完成：${oc}`;
    } else {
      $("job-status").textContent =
        `批量完成：${doneN}/${settled.length}`
        + (passN ? `，审核结论：通过 ${passN}` : "")
        + (rejectN ? `，审核结论：不通过 ${rejectN}` : "")
        + (failN ? `，审核结论：失败 ${failN}` : "");
    }
    appendJobLog(
      `全部处理完毕：完成 ${doneN}/${settled.length}`
        + (passN ? `，审核结论：通过 ${passN}` : "")
        + (rejectN ? `，审核结论：不通过 ${rejectN}` : "")
        + (failN ? `，审核结论：失败 ${failN}` : ""),
      failN ? "err" : "ok",
    );

    // 优先跳到有结论的任务；全量结束后倒数 5 秒再进「审核报告」（点击页面可取消）
    const focusId =
      settled.find((j) => (j.overall_status || j.report?.overall_status) && String(j.status || "").toUpperCase() === "DONE")?.job_id
      || settled.find((j) => String(j.status || "").toUpperCase() === "DONE")?.job_id
      || focusJobId
      || settled[settled.length - 1]?.job_id
      || allJobs[0]?.job_id;
    if (focusId) {
      state.currentParseJobId = focusId;
      state.currentReportJobId = focusId;
      loadJobs().catch(() => {});
      await countdownJumpToReport(focusId, { seconds: 5 });
    }
    ensureInProgressJobsPoll();
  } catch (err) {
    stopEnqueueProgressPump();
    appendJobLog(`错误：${err.message}`, "err");
    $("job-status").textContent = "审核结论：失败";
    ensureInProgressJobsPoll();
    throw err;
  } finally {
    stopEnqueueProgressPump();
    syncJobStartButton();
  }
}

/** 全量完成后倒数跳转审核报告；任意鼠标点击取消自动跳转（「立即跳转」除外）。 */
async function countdownJumpToReport(jobId, { seconds = 5 } = {}) {
  if (!jobId) return;
  let cancelled = false;
  let jumpNow = false;
  const host = $("job-status");

  const doJump = async () => {
    document.querySelector('[data-tab="report"]')?.click();
    await loadJobReport(jobId, { switchTab: false });
    if (host) host.textContent = "已跳转审核报告";
  };

  const renderCancelled = () => {
    if (!host) return;
    host.innerHTML =
      `已取消自动跳转 · <button type="button" class="btn ghost sm" data-batch-jump-now="1">打开审核报告</button>`;
    host.querySelector("[data-batch-jump-now]")?.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      doJump().catch((err) => console.error(err));
    }, { once: true });
  };

  const onClick = (ev) => {
    const t = ev.target;
    if (t && typeof t.closest === "function" && t.closest("[data-batch-jump-now]")) {
      jumpNow = true;
      cancelled = false;
      return;
    }
    cancelled = true;
  };
  document.addEventListener("click", onClick, true);

  try {
    for (let left = seconds; left >= 1; left -= 1) {
      if (jumpNow) break;
      if (cancelled) {
        renderCancelled();
        appendJobLog("已取消自动跳转审核报告（可稍后在历史任务中查看）", "info");
        return;
      }
      if (host) {
        host.innerHTML =
          `${left} 秒后跳转审核报告（点击页面取消）· <button type="button" class="btn ghost sm" data-batch-jump-now="1">立即跳转</button>`;
      }
      // 200ms 切片，点击「立即跳转」可更快响应
      for (let i = 0; i < 5; i += 1) {
        if (jumpNow || cancelled) break;
        await new Promise((r) => setTimeout(r, 200));
      }
    }
    if (cancelled && !jumpNow) {
      renderCancelled();
      appendJobLog("已取消自动跳转审核报告（可稍后在历史任务中查看）", "info");
      return;
    }
    await doJump();
  } catch (e) {
    if (host) host.textContent = "跳转审核报告失败";
    throw e;
  } finally {
    document.removeEventListener("click", onClick, true);
  }
}

function extractPassSummaryFromRaw(raw) {
  if (!raw) return "";
  try {
    const obj = JSON.parse(raw);
    if (typeof obj === "string") return obj;
    if (obj.audit_summary) return obj.audit_summary;
    if (obj.summary) return obj.summary;
    if (obj.note) return obj.note;
    if (Array.isArray(obj)) {
      const parts = obj
        .map((x) => x?.result?.audit_summary || x?.result?.summary)
        .filter(Boolean);
      return parts.join("；");
    }
  } catch {
    /* ignore */
  }
  return "";
}

function parsePassSummaryRows(summary, itemStatus = "PASS") {
  const text = (summary || "").trim();
  if (!text) return [];
  if (!/\bann_\d+\b/.test(text)) {
    return [{ annotationId: "", fieldName: "", itemStatus, reason: text }];
  }
  const parts = text.split(/\b(ann_\d+)\b/);
  const ids = text.match(/\bann_\d+\b/g) || [];
  const intro = (parts[0] || "").trim();
  return ids.map((annId, idx) => {
    let reason = (parts[idx * 2 + 2] || "").trim().replace(/^[，,：:；;\s]+/, "");
    if (!reason) reason = text;
    if (idx === 0 && intro) reason = `${intro} ${reason}`.trim();
    return { annotationId: annId, fieldName: "", itemStatus, reason };
  });
}

function buildAuditDetailRows(r) {
  const itemDetails = r.item_details || [];
  const issues = r.issue_list || [];
  if (itemDetails.length) {
    return itemDetails.map((item, idx) => ({
      annotationId: item.annotation_id || issues[idx]?.annotation_id || "",
      fieldName: item.field_name || "",
      itemStatus: item.item_status || item.status || "",
      reason: item.reason || item.message || "",
    }));
  }

  // 文本 area 整区：无 item_details 时不按 issue_list 拆成多行，整区一行 + 问题摘要
  const isTextRule = r.rule_type === "TEXT_AREA" || String(r.rule_type || "").includes("TEXT");
  const status = r.audit_status || "";
  if (isTextRule && (issues.length || status)) {
    const suggestion = (r.modification_suggestion || "").trim();
    let summary = (r.audit_summary || "").trim() || extractPassSummaryFromRaw(r.raw_response);
    // summary 若只是修改建议文案，留给橙色建议框，避免与错误原因挤在一起
    if (suggestion && summary === suggestion) summary = "";
    const bits = [];
    (issues || []).forEach((issue) => {
      const fname = (issue.field_name || "").trim();
      const reason = (issue.reason || "").trim();
      if (fname && reason) bits.push(`${fname}: ${reason}`);
      else if (reason) bits.push(reason);
      else if (fname) bits.push(fname);
    });
    let reason = summary;
    if (bits.length) {
      const joined = bits.slice(0, 12).join("；") + (bits.length > 12 ? ` …另有 ${bits.length - 12} 条` : "");
      reason = reason ? `${reason}｜问题：${joined}` : joined;
    }
    return [{
      annotationId: "",
      fieldName: "",
      targetArea: r.target || "",
      itemStatus: status || (bits.length ? "FAIL" : "PASS"),
      reason: reason || "（无详细说明）",
    }];
  }

  const rows = [];
  (r.issue_list || []).forEach((issue) => {
    rows.push({
      annotationId: issue.annotation_id || "",
      fieldName: issue.field_name || "",
      targetArea: issue.target_area || r.target || "",
      fieldIndex: issue.field_index ?? -1,
      boxPageNorm: issue.box_page_norm || null,
      boxRegions: issue.box_regions || null,
      itemStatus: "FAIL",
      reason: issue.reason || "",
    });
  });
  if (rows.length) return rows;

  const summary = (r.audit_summary || "").trim() || extractPassSummaryFromRaw(r.raw_response);
  const parsed = parsePassSummaryRows(summary, status || "PASS");
  if (parsed.length) return parsed;

  if (status) {
    return [{ annotationId: "", fieldName: "", itemStatus: status, reason: summary || "（无详细说明）" }];
  }
  return [];
}

function renderAuditDetailList(r, annotationIds) {
  const rows = buildAuditDetailRows(r);
  if (!rows.length) return '<p class="muted sm">无明细</p>';

  const known = annotationIds instanceof Set ? annotationIds : new Set();
  const isTextRule = r.rule_type === "TEXT_AREA";
  const textArea = r.target || "";
  const body = rows.map((row) => {
    const status = String(row.itemStatus || "").toUpperCase();
    const rowCls =
      status === "FAIL" ? "fail" : status === "PASS" ? "pass" : status === "SKIP" ? "skip" : "";
    let idCell;
    if (row.annotationId) {
      idCell = `<button type="button" class="ann-id-link" data-ann-id="${escapeHtml(row.annotationId)}">${escapeHtml(row.annotationId)}</button>`;
    } else if (isTextRule) {
      const area = row.targetArea || textArea;
      const boxAttr = row.boxPageNorm ? ` data-box="${row.boxPageNorm.map((v) => Number(v)).join(",")}"` : "";
      const label = textAreaDisplayLabel(area);
      idCell = `<button type="button" class="text-field-link" data-text-area="${escapeHtml(area)}"${boxAttr}>${escapeHtml(label)}</button>`;
    } else {
      idCell = `<span class="audit-detail-placeholder">${row.fieldName ? escapeHtml(row.fieldName) : "—"}</span>`;
    }
    const labelText = row.annotationId ? "标注 ID" : (isTextRule ? "审核区域" : "标注 ID");
    const badgeCls =
      status === "PASS" ? "pass" : status === "FAIL" ? "fail" : status === "SKIP" ? "skip" : "";
    const statusBadge = `<span class="badge ${badgeCls}">${escapeHtml(row.itemStatus || "—")}</span>`;
    return `
      <div class="audit-detail-row ${rowCls}">
        <div class="audit-detail-cell ann-id-cell">
          <span class="audit-detail-label">${labelText}</span>
          <div class="audit-detail-value">${idCell}</div>
        </div>
        <div class="audit-detail-cell">
          <span class="audit-detail-label">审核结果</span>
          <div class="audit-detail-value">${statusBadge}</div>
        </div>
        <div class="audit-detail-cell reason-cell">
          <span class="audit-detail-label">说明</span>
          <div class="audit-detail-value audit-detail-reason">${linkifyAnnotationIds(row.reason, known)}</div>
        </div>
      </div>`;
  }).join("");
  return `<div class="audit-detail-list">${body}</div>`;
}

function formatAuditResultBody(r, annotationIds) {
  // 始终展示错误/通过说明；修改建议只是补充，不能盖住 reason
  const detail = renderAuditDetailList(r, annotationIds);
  const suggestion = (r.modification_suggestion || "").trim();
  if (r.audit_status === "FAIL" && suggestion) {
    return `${detail}<p class="issue modification-suggestion">${escapeHtml(suggestion)}</p>`;
  }
  return detail;
}

function updateExportReportBtn(enabled) {
  const btn = $("btn-export-report");
  if (btn) btn.disabled = !enabled;
}

function updateOpenRerunBtn(enabled) {
  const btn = $("btn-open-rerun");
  if (!btn) return;
  btn.classList.toggle("hidden", !enabled);
  btn.disabled = !enabled;
}

function openRerunModal() {
  const modal = $("report-rerun-modal");
  if (!modal) return;
  fillRerunRuleSelect(state.currentJob);
  modal.classList.remove("hidden");
}

function closeRerunModal() {
  $("report-rerun-modal")?.classList.add("hidden");
  const status = $("rerun-status");
  if (status) status.textContent = "";
}

async function exportTaskFull(jobId) {
  const res = await fetch(`/api/jobs/${jobId}/export-full`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "导出失败");
  }
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") || "";
  let filename = "任务导出.xlsx";
  const utfMatch = cd.match(/filename\*=UTF-8''([^;]+)/i);
  if (utfMatch) {
    try {
      filename = decodeURIComponent(utfMatch[1]);
    } catch {
      /* keep default */
    }
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

async function exportRules() {
  const res = await fetch("/api/rules/export");
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "导出失败");
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "审核规则.xlsx";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

async function exportCurrentReport() {
  const jobId = state.currentReportJobId;
  if (!jobId) {
    alert("请先从左侧选择任务");
    return;
  }
  const res = await fetch(`/api/jobs/${jobId}/report/export`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "导出失败");
  }
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") || "";
  let filename = "审核报告.xlsx";
  const utfMatch = cd.match(/filename\*=UTF-8''([^;]+)/i);
  if (utfMatch) {
    try {
      filename = decodeURIComponent(utfMatch[1]);
    } catch {
      /* keep default */
    }
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

const PARSE_SPLIT_STORAGE_KEY = "parse_split_left_pct_v1";

let reportPreviewResizeBound = false;
let reportSplitBound = false;
let parseSplitBound = false;

function setupParseSplitPane() {
  const layout = $("parse-content");
  const handle = $("parse-split-handle");
  if (!layout || !handle || parseSplitBound) return;
  parseSplitBound = true;

  const saved = parseFloat(localStorage.getItem(PARSE_SPLIT_STORAGE_KEY));
  if (!Number.isNaN(saved) && saved >= 28 && saved <= 78) {
    layout.style.setProperty("--parse-left-pct", `${saved}%`);
  }

  let dragging = false;
  const applySplit = (clientX) => {
    const rect = layout.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = Math.min(78, Math.max(28, ((clientX - rect.left) / rect.width) * 100));
    layout.style.setProperty("--parse-left-pct", `${pct}%`);
    state.panZoom?.fitImage?.();
  };
  const stopDrag = () => {
    if (!dragging) return;
    dragging = false;
    document.body.classList.remove("parse-split-dragging");
    const raw = layout.style.getPropertyValue("--parse-left-pct").trim();
    const pct = parseFloat(raw);
    if (!Number.isNaN(pct)) localStorage.setItem(PARSE_SPLIT_STORAGE_KEY, String(pct));
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", stopDrag);
    state.panZoom?.fitImage?.();
  };
  const onMove = (e) => {
    if (!dragging) return;
    applySplit(e.clientX);
  };
  handle.addEventListener("mousedown", (e) => {
    e.preventDefault();
    dragging = true;
    document.body.classList.add("parse-split-dragging");
    applySplit(e.clientX);
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", stopDrag);
  });
  handle.addEventListener("keydown", (e) => {
    const raw = layout.style.getPropertyValue("--parse-left-pct").trim();
    let pct = parseFloat(raw);
    if (Number.isNaN(pct)) pct = 62;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      layout.style.setProperty("--parse-left-pct", `${Math.max(28, pct - 2)}%`);
      state.panZoom?.fitImage?.();
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      layout.style.setProperty("--parse-left-pct", `${Math.min(78, pct + 2)}%`);
      state.panZoom?.fitImage?.();
    }
  });
}

function setupReportSplitPane() {
  const layout = $("report-layout");
  const handle = $("report-split-handle");
  if (!layout || !handle || reportSplitBound) return;
  reportSplitBound = true;

  const saved = parseFloat(localStorage.getItem(REPORT_SPLIT_STORAGE_KEY));
  if (!Number.isNaN(saved) && saved >= 24 && saved <= 72) {
    layout.style.setProperty("--report-col-pct", `${saved}%`);
  }

  let dragging = false;
  const applySplit = (clientX) => {
    const rect = layout.getBoundingClientRect();
    const pct = Math.min(72, Math.max(24, ((clientX - rect.left) / rect.width) * 100));
    layout.style.setProperty("--report-col-pct", `${pct}%`);
    fitReportPreviewViewport();
  };
  const stopDrag = () => {
    if (!dragging) return;
    dragging = false;
    document.body.classList.remove("report-split-dragging");
    const raw = layout.style.getPropertyValue("--report-col-pct").trim();
    const pct = parseFloat(raw);
    if (!Number.isNaN(pct)) localStorage.setItem(REPORT_SPLIT_STORAGE_KEY, String(pct));
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", stopDrag);
  };
  const onMove = (e) => {
    if (!dragging) return;
    applySplit(e.clientX);
  };
  const startDrag = (clientX) => {
    dragging = true;
    document.body.classList.add("report-split-dragging");
    applySplit(clientX);
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", stopDrag);
  };

  handle.addEventListener("mousedown", (e) => {
    e.preventDefault();
    startDrag(e.clientX);
  });
  handle.addEventListener("keydown", (e) => {
    const raw = layout.style.getPropertyValue("--report-col-pct").trim();
    let pct = parseFloat(raw);
    if (Number.isNaN(pct)) pct = 38;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      layout.style.setProperty("--report-col-pct", `${Math.max(24, pct - 2)}%`);
      fitReportPreviewViewport();
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      layout.style.setProperty("--report-col-pct", `${Math.min(72, pct + 2)}%`);
      fitReportPreviewViewport();
    }
  });
}

function setupReportPreviewPane() {
  const pane = $("preview-col-scroll");
  if (!pane || reportPreviewResizeBound) return;
  reportPreviewResizeBound = true;
  const resize = () => fitReportPreviewViewport();
  window.addEventListener("resize", resize);
  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(resize).observe(pane);
  }
}

function fitReportPreviewViewport() {
  const pane = $("preview-col-scroll");
  const card = pane?.querySelector(".preview-side");
  const toolbar = card?.querySelector(".viewer-toolbar");
  const viewport = $("preview-panzoom-viewport");
  if (!pane || !card || !viewport) return;
  const paneH = pane.clientHeight;
  const toolbarH = toolbar?.offsetHeight || 0;
  const gap = 12;
  const h = Math.max(280, paneH - toolbarH - gap);
  viewport.style.height = `${h}px`;
  viewport.style.minHeight = `${h}px`;
  if (state.previewPanZoom?.handleImageLoad) {
    state.previewPanZoom.handleImageLoad();
  }
}

async function loadJobReport(jobId, { switchTab = true, silent = false } = {}) {
  const loadSeq = silent ? state.reportLoadSeq : ++state.reportLoadSeq;
  const prevReportJobId = state.currentReportJobId;
  const preserveLocate = silent && jobId === prevReportJobId;

  if (!silent) {
    state.currentReportJobId = jobId;
    state.selectedReportAnnotationId = null;
    state.selectedReportTextItem = null;
    state.reportResultFilter = emptyReportFilter();
    state.reportCollapsed = { status: {}, nest: {} };
    if (switchTab) {
      document.querySelector('[data-tab="report"]').click();
    }
    renderJobPickers();
  }

  const job = await api(`/api/jobs/${jobId}`);
  if (!silent && loadSeq !== state.reportLoadSeq) return;
  if (silent && jobId !== state.currentReportJobId) return;
  try {
    state.previewParseData = await api(`/api/jobs/${jobId}/parse`);
  } catch {
    state.previewParseData = null;
  }
  state.currentJob = job;
  state.currentReportJobId = jobId;
  renderJobPickers();

  const rep = job.report;
  const sum = $("report-summary");
  const title = reportJobTitle(job);
  const jobMeta = state.jobs.find((j) => j.job_id === jobId);
  const auditing = isJobAuditStillRunning(job);
  const canRerun = !auditing && (jobMeta?.has_parse_cache ?? !!job.drawing) && isReportRerunEnabled();
  updateOpenRerunBtn(canRerun);
  if (canRerun) fillRerunRuleSelect(job);
  if (!auditing && !silent) $("rerun-status").textContent = "";

  if (!preserveLocate) {
    state.selectedReportAnnotationId = null;
    state.selectedReportTextItem = null;
  }
  const annotationIds = getJobAnnotationIds(job);
  const hasAnnotations = annotationIds.size > 0;
  const hasTextCoords = ["title_block", "bom", "revisions", "additional_block", "technical_requirements"].some(
    (area) => !!getTextAreaRegions(state.previewParseData)[area],
  );
  const canLocate = hasAnnotations || hasTextCoords;
  $("report-ann-focus-zoom-wrap")?.classList.toggle("hidden", !canLocate);
  $("preview-panzoom-viewport")?.classList.toggle("ann-mode", canLocate);

  renderFriendlyReminderBlock(job);

  if (auditing) {
    const auditHint = auditStatusLabel(job.audit_status);
    sum.className = "report-summary muted";
    sum.innerHTML = `<strong>${escapeHtml(title)}</strong><br><span class="badge info">重新审核中</span>${auditHint ? ` · ${escapeHtml(auditHint)}` : " · 请稍候…"}<br><span class="muted sm">${rep ? "完成后将自动刷新报告（下方为上次结果）" : "完成后将自动刷新报告"}</span>${formatOrientationHint(state.previewParseData?.orientation)}`;
    updateExportReportBtn(false);
    if (!silent) {
      $("rerun-status").textContent = auditHint ? `重新审核中：${auditHint}` : "重新审核中…";
      startAuditPoll(jobId);
    }
    ensureInProgressJobsPoll();
    if (!rep) {
      $("report-results").innerHTML = '<p class="muted">审核进行中，请稍候…</p>';
      drawPreview(job);
      updatePreviewViewerLabel(state.previewParseData?.orientation);
      fitReportPreviewViewport();
      return;
    }
  }

  if (!rep) {
    sum.innerHTML = `${escapeHtml(title)} — ${escapeHtml(job.error_message || "暂无报告")}${formatOrientationHint(state.previewParseData?.orientation)}`;
    sum.className = "report-summary muted";
    $("report-results").innerHTML = "";
    updateExportReportBtn(false);
    drawPreview(job);
    updatePreviewViewerLabel(state.previewParseData?.orientation);
    fitReportPreviewViewport();
    return;
  }
  sum.className = auditing
    ? "report-summary muted"
    : `report-summary ${rep.overall_status === "PASS" ? "pass" : "fail"}`;
  const results = rep.results || [];
  if (!auditing) {
    renderReportSummaryFilters(job, rep);
    const orient = formatOrientationHint(state.previewParseData?.orientation);
    if (orient) {
      sum.insertAdjacentHTML(
        "beforeend",
        `${canLocate ? '<div class="report-filter-hint">点击报告中的审核区域、标注 ID 可联动高亮对应图纸区域</div>' : ""}${orient}`,
      );
    } else if (canLocate) {
      sum.insertAdjacentHTML(
        "beforeend",
        '<div class="report-filter-hint">点击报告中的审核区域、标注 ID 可联动高亮对应图纸区域</div>',
      );
    }
  }

  updatePreviewViewerLabel(state.previewParseData?.orientation);

  const box = $("report-results");
  box.classList.toggle("report-results-stale", auditing);
  if (!results.length) {
    box.innerHTML = '<p class="muted">暂无规则审核结果</p>';
  } else {
    renderReportResultsPanel(job, results, annotationIds);
  }

  updateExportReportBtn(!auditing);
  if (preserveLocate) {
    if (state.selectedReportAnnotationId) {
      selectReportAnnotation(state.selectedReportAnnotationId, { focus: false });
    } else if (state.selectedReportTextItem) {
      const t = state.selectedReportTextItem;
      selectReportTextArea(t.area, {
        boxPageNorm: t.boxPageNorm,
        boxRegions: t.boxRegions,
        focus: false,
      });
    }
  }
  drawPreview(job, { refocusSelection: !silent });
  fitReportPreviewViewport();
}

function openRerunForJob(jobId) {
  if (!isReportRerunEnabled()) return;
  loadJobReport(jobId).then(() => {
    openRerunModal();
  }).catch((e) => alert(e.message));
}

async function rerunAuditForCurrentJob() {
  const jobId = state.currentReportJobId;
  if (!jobId) {
    alert("请先从左侧选择任务");
    return;
  }
  const job = state.currentJob || await api(`/api/jobs/${jobId}`);
  syncRerunSelectedFromCheckboxes();
  const packageIds = $("rerun-rule-packages")?._getPackageIds?.() || [];
  const ruleIds = getRerunSelectedRuleIds();
  if (!packageIds.length) {
    alert("请至少选择一个规则包");
    return;
  }
  if (!ruleIds.length) {
    alert("请至少选择一条规则");
    return;
  }
  if (!(await showConfirm(`将复用已有解析结果重新执行 ${ruleIds.length} 条规则的审核，不会重新解析图纸。未勾选的规则将从报告中删除。确认继续？`, { title: "重新审核" }))) return;

  closeRerunModal();
  $("rerun-status").textContent = "重新审核中…";
  updateOpenRerunBtn(false);
  try {
    const updated = await api(`/api/jobs/${jobId}/rerun`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rule_ids: ruleIds, package_ids: packageIds }),
    });
    state.currentJob = updated;
    await loadJobs();
    await loadJobReport(jobId, { switchTab: false });
    ensureInProgressJobsPoll();
    if (!isJobAuditStillRunning(updated)) {
      $("rerun-status").textContent = updated.status === "FAILED"
        ? `失败：${updated.error_message || "审核未完成"}`
        : `完成：${updated.report?.overall_status || updated.status}`;
    }
  } catch (e) {
    $("rerun-status").textContent = "";
    updateOpenRerunBtn(true);
    throw e;
  }
}

function stopParsePoll() {
  if (state.parsePollTimer) {
    clearInterval(state.parsePollTimer);
    state.parsePollTimer = null;
  }
}

function textParsePipelineFinished(data) {
  const art = data?.parse_artifacts || data?.artifacts || {};
  const markers = [
    "text_merged_json",
    "merged_json",
    "title_block_json",
    "text_coord_meta",
  ];
  return markers.some((key) => String(art[key] || "").trim());
}

function isTextAreaExtractPending(data) {
  const ps = data?.parse_status || {};
  if (ps.text === "skipped" || ps.text === "failed") return false;
  if (ps.text !== "done") return false;
  const textItemsCount = Object.values(data?.text_areas || {}).reduce(
    (n, b) => n + (b?.items?.length || 0),
    0,
  );
  if (textItemsCount > 0) return false;
  return !textParsePipelineFinished(data);
}

function isParseStillRunning(ps, data = null) {
  if (!ps) return false;
  if (ps.text === "running" || ps.text === "pending") return true;
  if (ps.annotations === "running" || ps.annotations === "pending") return true;
  if (data && isTextAreaExtractPending(data)) return true;
  return false;
}

function renderParseWarnings(warnings, { inline = false } = {}) {
  const items = (warnings || []).filter(Boolean);
  if (!items.length) return "";
  if (inline) {
    return `<span class="parse-warnings issue">${items.map((w) => escapeHtml(w)).join(" · ")}</span>`;
  }
  return `<div class="parse-warnings issue">${items.map((w) => `<p>${escapeHtml(w)}</p>`).join("")}</div>`;
}

const ORIENTATION_DIR_LABEL = { 0: "上", 90: "右", 180: "下", 270: "左" };

function formatOrientationHint(orientation, { inline = false } = {}) {
  if (!orientation || Object.keys(orientation).length === 0) return "";
  if (orientation.enabled === false) return "";
  const tag = inline ? "span" : "p";
  const extra = inline ? " inline" : "";
  if (orientation.failed) {
    const err = orientation.error ? `（${orientation.error}）` : "";
    return `<${tag} class="orientation-hint warn${extra}">方向校正失败，已使用原始上传图${escapeHtml(err)}</${tag}>`;
  }
  const deg = Number(orientation.detected_rotation_deg) || 0;
  const dir = orientation.detected_dir || ORIENTATION_DIR_LABEL[deg] || "";
  if (orientation.fallback && deg === 0) {
    const fb = orientation.fallback === "no_note_or_table"
      ? "未检测到标题栏/注释区域"
      : orientation.fallback;
    return `<${tag} class="orientation-hint info${extra}">方向检测：原图未旋转（${escapeHtml(fb)}）</${tag}>`;
  }
  if (deg === 0 || !orientation.correction_applied) {
    return `<${tag} class="orientation-hint info${extra}">方向检测：原图方向正常，未旋转</${tag}>`;
  }
  const dirHint = dir ? `，方向朝${escapeHtml(dir)}` : "";
  return `<${tag} class="orientation-hint info${extra}">方向检测：原图相对正向<strong>顺时针偏转 ${deg}°</strong>${dirHint}，已自动校正后用于解析</${tag}>`;
}

function updateParseViewerLabel(orientation) {
  const label = $("parse-viewer-kind")
    || document.querySelector(".parse-viewer-card .viewer-toolbar > span");
  if (!label) return;
  label.textContent = orientation?.correction_applied ? "校正后图纸" : "原图";
}

function updatePreviewViewerLabel(orientation) {
  const label = document.querySelector(".preview-side .viewer-toolbar > span");
  if (!label) return;
  label.textContent = orientation?.correction_applied ? "校正后图纸" : "图纸预览";
}

function renderParseStatusBar(ps) {
  const bar = $("parse-status-bar");
  if (!bar) return;
  if (!ps) {
    bar.classList.add("hidden");
    return;
  }
  const chips = [];
  const showErr = Boolean(window.__PARSE_AGENT__);
  const mk = (label, st, err) => {
    const cls = st === "done" ? "done" : st === "running" ? "running" : st === "failed" ? "failed" : "idle";
    const errHtml = showErr && err ? ` (${escapeHtml(err)})` : "";
    chips.push(`<span class="parse-chip ${cls}">${label}: ${st === "running" ? "提取中…" : st}${errHtml}</span>`);
  };
  if (ps.text !== "skipped") mk("文本区域", ps.text, ps.text_error);
  const annotationLabel = window.__PARSE_AGENT__ ? UI.specialAnnotationExtract : "绘图区域";
  if (ps.annotations !== "skipped") mk(annotationLabel, ps.annotations, ps.annotations_error);
  if (!chips.length) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  bar.innerHTML = chips.join("");
}

function renderParseSubPanel(tabKey) {
  const box = $("parse-sub-panels");
  const data = state.parseData;
  if (!data) {
    box.innerHTML = '<p class="muted">暂无数据</p>';
    return;
  }

  const ps = data.parse_status || {};
  if (tabKey === "annotations") {
    const annItems = data.annotations?.items || [];
    if ((ps.annotations === "running" || ps.annotations === "pending") && !annItems.length) {
      box.innerHTML = `<p class="parse-loading">${UI.specialAnnotationExtract}正在后台进行中…</p>`;
      return;
    }
    if (ps.annotations === "failed") {
      box.innerHTML = `<p class="issue">标注提取失败：${escapeHtml(ps.annotations_error || "未知错误")}</p>`;
      return;
    }
    renderAnnotationsPanel(data.annotations, box);
    refreshParseSearchAfterRender();
    return;
  }

  const textSt = ps.text;
  const textItemsCount = Object.values(data.text_areas || {}).reduce(
    (n, b) => n + (b?.items?.length || 0),
    0,
  );
  if (
    (textSt === "running" || textSt === "pending" || isTextAreaExtractPending(data))
    && !textItemsCount
  ) {
    box.innerHTML = '<p class="parse-loading">文本区域正在后台提取中…</p>';
    return;
  }
  if (textSt === "failed") {
    box.innerHTML = `<p class="issue">文本提取失败：${escapeHtml(ps.text_error || "未知错误")}</p>`;
    return;
  }
  if (textSt === "done" && !textItemsCount && (data.parse_warnings?.length || ps.text_error)) {
    const msg = ps.text_error || data.parse_warnings?.[0] || "文本区域未提取到有效数据";
    box.innerHTML = `<p class="issue">文本提取异常：${escapeHtml(msg)}</p>`;
    return;
  }

  const block = data.text_areas?.[tabKey];
  if (!block) {
    box.innerHTML = '<p class="muted">无数据</p>';
    return;
  }
  renderTextAreaBlock(tabKey, block, box);
  refreshParseSearchAfterRender();
}

function renderTextAreaBlock(key, block, container) {
  container.innerHTML = "";
  const body = document.createElement("div");
  body.className = "parse-block-body";
  const items = block.items || [];
  if (!items.length) {
    body.innerHTML = '<p class="muted">无数据</p>';
    container.appendChild(body);
    return;
  }

  if (key === "technical_requirements") {
    const ul = document.createElement("ul");
    ul.className = "parse-tech-list";
    items.forEach((row, index) => {
      const li = document.createElement("li");
      const selected = state.selectedTextItem?.area === key && state.selectedTextItem?.index === index;
      li.className = selected ? "parse-text-row-active" : "";
      li.dataset.textArea = key;
      li.dataset.textIndex = String(index);
      li.dataset.searchIdx = String(index);
      const textHtml = highlightParseSearchText(techItemText(row), {
        active: isActiveParseSearchMatch("tech", index),
      });
      // 技术要求：展示字体芯片；有 text_runs 时按混排/匹配片段展示
      const runs = Array.isArray(row?.text_runs) && row.text_runs.length
        ? row.text_runs
        : (row?.cell_styles?.[0]?.text_runs || []);
      const mixed = row?.text_runs_mixed ?? row?.cell_styles?.[0]?.text_runs_mixed;
      let fontHtml = "";
      if (Array.isArray(runs) && runs.length > 1) {
        fontHtml = formatTextRunsChips(runs, mixed);
      } else if (Array.isArray(runs) && runs.length === 1) {
        fontHtml = `<div class="parse-font-meta">${formatFontMetaChip(runs[0].font, runs[0].font_size, runs[0].font_color)}</div>`;
      } else {
        const chip = formatFontMetaChip(row?.font, row?.font_size, row?.font_color);
        if (chip) fontHtml = `<div class="parse-font-meta">${chip}</div>`;
      }
      li.innerHTML = fontHtml
        ? `<div class="parse-cell-stack"><div class="parse-cell-text">${textHtml}</div>${fontHtml}</div>`
        : textHtml;
      li.addEventListener("click", () => selectTextAreaItem(key, index, { focus: true }));
      ul.appendChild(li);
    });
    body.appendChild(ul);
    container.appendChild(body);
    return;
  }

  const table = document.createElement("table");
  table.className = "data-table";
  if (key === "title_block" || key === "additional_block") {
    table.innerHTML = "<thead><tr><th>标签</th><th>值</th></tr></thead><tbody></tbody>";
    const tb = table.querySelector("tbody");
    items.forEach((row, index) => {
      const tr = document.createElement("tr");
      tr.className = "parse-text-row";
      tr.dataset.textArea = key;
      tr.dataset.textIndex = String(index);
      tr.dataset.searchIdx = String(index);
      if (state.selectedTextItem?.area === key && state.selectedTextItem?.index === index) {
        tr.classList.add("parse-text-row-active");
      }
      const labelHtml = highlightParseSearchText(row.label || "", { active: isActiveParseSearchMatch(key, index) });
      const valueHtml = highlightParseSearchText(row.value ?? "", { active: isActiveParseSearchMatch(key, index) });
      tr.innerHTML = `
        <td>${formatTitleCellWithFont(labelHtml, row.label_font, row.label_font_size, row.label_font_color, (row.label_cell_styles || [])[0])}</td>
        <td>${formatTitleCellWithFont(valueHtml, row.value_font, row.value_font_size, row.value_font_color, (row.value_cell_styles || [])[0])}</td>`;
      tr.addEventListener("click", () => selectTextAreaItem(key, index, { focus: true }));
      tb.appendChild(tr);
    });
  } else {
    const keys = collectTableDisplayKeys(items);
    const contentItems = textAreaContentItems(items);
    const embedFont = contentItems.some((row) => rowHasFontMeta(row, key) || (row.cell_styles || []).length);
    table.innerHTML = `<thead><tr>${keys.map((k) => `<th>${escapeHtml(k)}</th>`).join("")}</tr></thead><tbody></tbody>`;
    const tb = table.querySelector("tbody");
    items.forEach((row, index) => {
      if (isHeaderOnlyRow(row)) return;
      const tr = document.createElement("tr");
      tr.className = "parse-text-row";
      tr.dataset.textArea = key;
      tr.dataset.textIndex = String(index);
      tr.dataset.searchIdx = String(index);
      if (state.selectedTextItem?.area === key && state.selectedTextItem?.index === index) {
        tr.classList.add("parse-text-row-active");
      }
      tr.innerHTML = keys.map((k) => {
        const v = row[k];
        const text = v == null || typeof v === "object" ? "" : String(v);
        const textHtml = highlightParseSearchText(text, { active: isActiveParseSearchMatch(key, index) });
        if (!embedFont) return `<td>${textHtml}</td>`;
        return `<td>${formatBusinessCellWithFont(row, k, textHtml)}</td>`;
      }).join("");
      tr.addEventListener("click", () => selectTextAreaItem(key, index, { focus: true }));
      tb.appendChild(tr);
    });
    if (!contentItems.length) {
      const hint = document.createElement("p");
      hint.className = "muted sm";
      hint.textContent = keys.length
        ? `仅识别到${textAreaDisplayLabel(key)}表头，无数据行`
        : "无数据";
      body.appendChild(hint);
    }
  }
  body.appendChild(wrapResizableTable(table, { wideTable: WIDE_PARSE_TABLE_AREAS.has(key) }));
  container.appendChild(body);
}

function formatAnnBbox(bbox) {
  if (!bbox?.length) return "—";
  return bbox.map((n) => Math.round(n)).join(", ");
}

function normalizeAnnotationSource(source) {
  return String(source || "YOLO").trim().toUpperCase();
}

/** 对外展示用：隐藏 YOLO/OCR 等技术路线用语 */
function annotationSourceDisplayLabel(source) {
  const src = normalizeAnnotationSource(source);
  if (src === "YOLO") return "目标检测";
  if (src === "OCR") return "符号识别";
  if (src === "CAD") return "CAD";
  return src;
}

function annotationSourceStrokeColor(source, { selected = false, fail = false } = {}) {
  if (selected) return "#fbbf24";
  if (fail) return "#ef4444";
  const src = normalizeAnnotationSource(source);
  if (src === "OCR") return "#22c55e";
  if (src === "CAD") return "#f97316";
  return "#3b82f6";
}

function annotationSourceFillColor(source, { selected = false } = {}) {
  if (!selected) return "";
  const src = normalizeAnnotationSource(source);
  if (src === "OCR") return "rgba(34, 197, 94, 0.18)";
  if (src === "CAD") return "rgba(249, 115, 22, 0.18)";
  return "rgba(251, 191, 36, 0.18)";
}

function renderAnnotationsPanel(ann, container) {
  container.innerHTML = "";
  if (!ann.items?.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = `无${UI.drawingAreaLabel}数据`;
    container.appendChild(p);
    return;
  }

  const list = document.createElement("div");
  list.className = "parse-ann-card-list";
  ann.items.forEach((a, index) => {
    const card = document.createElement("div");
    card.className = `parse-ann-card${state.selectedAnnotationId === a.annotation_id ? " ann-row-active" : ""}`;
    card.dataset.annotationId = a.annotation_id;
    const attrLabel = a.attributes_zh || a.attribute_ids?.[0] || a.class_name || "—";
    const attrId = (a.attribute_ids || []).join(", ") || a.class_name || "—";
    const sourceLabel = annotationSourceDisplayLabel(a.source);
    const isActive = isActiveParseSearchMatch("annotation", a.annotation_id);
    card.innerHTML = `
      <div class="parse-ann-card-head">
        <span class="parse-ann-index">#${index + 1}</span>
        <span class="parse-ann-area-tag">${escapeHtml(UI.drawingAreaLabel)}</span>
        <span class="parse-ann-source-tag">${escapeHtml(sourceLabel)}</span>
      </div>
      <div class="parse-ann-content">${highlightParseSearchText(a.content || "—", { active: isActive, toleranceDisplay: true })}</div>
      <span class="parse-ann-attr-badge">${escapeHtml(attrLabel)}</span>
      <div class="parse-ann-meta">
        <div><span class="parse-ann-meta-label">来源</span> ${escapeHtml(sourceLabel)}</div>
        <div><span class="parse-ann-meta-label">置信度</span> ${(a.confidence || 0).toFixed(4)}</div>
        <div><span class="parse-ann-meta-label">框</span> ${escapeHtml(formatAnnBbox(a.bbox))}</div>
        <div><span class="parse-ann-meta-label">属性ID</span> ${escapeHtml(attrId)}</div>
      </div>`;
    card.addEventListener("click", () => selectAnnotation(a.annotation_id, { focus: true }));
    list.appendChild(card);
  });
  container.appendChild(list);
  updateAnnotationCanvasMode();
}

function syncCanvasToImage(img, canvas) {
  if (!img?.naturalWidth || !canvas) return;
  if (canvas.width !== img.naturalWidth || canvas.height !== img.naturalHeight) {
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
  }
}

function isOrientationCorrected(data) {
  return Boolean(data?.orientation?.correction_applied);
}

function resolvePdfPathFromParseData(data) {
  const arts = data?.parse_artifacts || data?.artifacts || {};
  if (arts.cad_pdf_path) return arts.cad_pdf_path;
  if (data?.source_path && /\.pdf$/i.test(data.source_path)) return data.source_path;
  if (arts.source_pdf_path && /\.pdf$/i.test(arts.source_pdf_path)) return arts.source_pdf_path;
  return "";
}

function isCadSourceMedia(data) {
  const m = String(data?.media_type || "").toLowerCase();
  return m === "dwg" || m === "prt";
}

function isNonRasterDisplayPath(path) {
  return /\.(dwg|prt|pdf)$/i.test(String(path || ""));
}

function loadImageNaturalSize(url) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight });
    img.onerror = () => reject(new Error("PNG 尺寸读取失败"));
    img.src = url;
  });
}

function getParseLogicalSize() {
  if (state.parseViewerMode === "pdf" && state.panZoom?.getLogicalSize) {
    const s = state.panZoom.getLogicalSize();
    if (s?.width && s?.height) return s;
  }
  const img = $("parse-image");
  if (img?.naturalWidth) return { width: img.naturalWidth, height: img.naturalHeight };
  return null;
}

function getPreviewLogicalSize() {
  if (state.previewViewerMode === "pdf" && state.previewPanZoom?.getLogicalSize) {
    const s = state.previewPanZoom.getLogicalSize();
    if (s?.width && s?.height) return s;
  }
  const img = $("preview-image");
  if (img?.naturalWidth) return { width: img.naturalWidth, height: img.naturalHeight };
  return null;
}

function syncOverlayCanvas(canvas, size, { pdfMode = false } = {}) {
  if (!canvas || !size?.width) return;
  if (canvas.width !== size.width || canvas.height !== size.height) {
    canvas.width = size.width;
    canvas.height = size.height;
  }
  if (pdfMode) {
    canvas.style.width = "100%";
    canvas.style.height = "100%";
  } else {
    canvas.style.width = "";
    canvas.style.height = "";
  }
}

function setParseViewerDomMode(mode) {
  $("parse-image")?.classList.toggle("hidden", mode === "pdf");
  $("parse-pdf-canvas")?.classList.toggle("hidden", mode !== "pdf");
  $("parse-tile-layer")?.classList.toggle("hidden", mode !== "pdf");
}

function setPreviewViewerDomMode(mode) {
  $("preview-image")?.classList.toggle("hidden", mode === "pdf");
  $("preview-pdf-canvas")?.classList.toggle("hidden", mode !== "pdf");
  $("preview-tile-layer")?.classList.toggle("hidden", mode !== "pdf");
}

async function teardownParsePdfViewer() {
  if (state.parsePdfViewer) {
    await state.parsePdfViewer.destroy();
    state.parsePdfViewer = null;
  }
  state.parseViewerMode = "png";
  state.panZoom = state.pngPanZoom;
  state.pngPanZoom?.cancelInteraction?.();
  if (state.pngPanZoom) {
    state.pngPanZoom.tx = 0;
    state.pngPanZoom.ty = 0;
    state.pngPanZoom.scale = 1;
  }
  state.pngPanZoom?.reattachViewport?.();
  const inner = $("panzoom-inner");
  if (inner) {
    inner.style.width = "";
    inner.style.height = "";
    inner.style.transform = "none";
  }
  state.parseCalloutPlanKey = "";
  state.parseCalloutPlan = null;
  state.parseCalloutGeoms = null;
  setParseViewerDomMode("png");
}

async function teardownPreviewPdfViewer() {
  if (state.previewPdfViewer) {
    await state.previewPdfViewer.destroy();
    state.previewPdfViewer = null;
  }
  state.previewViewerMode = "png";
  state.previewPanZoom = state.pngPreviewPanZoom;
  state.pngPreviewPanZoom?.reattachViewport?.();
  setPreviewViewerDomMode("png");
}

async function shouldUsePdfViewerForParseData(data, imagePath) {
  if (!window.PdfTileViewer) {
    console.info("[viewer] 回退 PNG：pdf.js 未加载");
    return false;
  }
  if (isOrientationCorrected(data)) {
    console.info("[viewer] 回退 PNG：已应用方向校正");
    return false;
  }
  const pdfPath = resolvePdfPathFromParseData(data);
  if (isCadSourceMedia(data) && pdfPath) {
    try {
      const pdfSize = await PdfTileViewer.probeLogicalSize(
        fileServeUrl(pdfPath),
        data.page_1based || 1,
        150,
      );
      if (pdfSize?.width && pdfSize?.height) {
        console.info("[viewer] CAD 启用 PDF 瓦片", { pdfPath, pdfSize150: pdfSize });
        return true;
      }
    } catch (err) {
      console.warn("[viewer] CAD PDF 探测失败，回退 PNG", err);
    }
  }
  if (!pdfPath || !imagePath) {
    console.info("[viewer] 回退 PNG：缺少 PDF 或展示图路径", { pdfPath, imagePath });
    return false;
  }
  try {
    const [pngSize, pdfSize] = await Promise.all([
      loadImageNaturalSize(fileServeUrl(imagePath)),
      PdfTileViewer.probeLogicalSize(fileServeUrl(pdfPath), data.page_1based || 1, 150),
    ]);
    const pair = PdfTileViewer.canPairPngWithPdf(pngSize, pdfSize);
    if (pair.ok) {
      console.info("[viewer] 启用 PDF 瓦片", {
        pdfPath,
        pngSize,
        pdfSize150: pdfSize,
        align: pair.reason,
      });
      return true;
    }
    console.info("[viewer] 回退 PNG：PNG 与 PDF 宽高比不一致", { pngSize, pdfSize150: pdfSize });
    return false;
  } catch (err) {
    console.warn("[viewer] PDF/PNG 对齐探测失败，回退 PNG", err);
    return false;
  }
}

let parseMountSeq = 0;

async function mountParseDrawingSurface(data, { refit = false } = {}) {
  const seq = ++parseMountSeq;
  const previousZoom = state.panZoom;
  const keptView = !refit && previousZoom?.mode === "pdf"
    ? { key: state.parseViewKey, scale: previousZoom.scale, tx: previousZoom.tx, ty: previousZoom.ty }
    : null;
  if (refit) state.parseViewKey = "";
  await teardownParsePdfViewer();
  if (seq !== parseMountSeq) return;
  const arts = data.parse_artifacts || data.artifacts || {};
  const imagePath =
    data.image_path || arts.parse_image_path || arts.preview_png || arts.image_path || "";
  const img = $("parse-image");
  const usePdf = await shouldUsePdfViewerForParseData(data, imagePath);
  if (seq !== parseMountSeq) return;

  if (usePdf) {
    const pdfPath = resolvePdfPathFromParseData(data);
    let logicalWidth;
    let logicalHeight;
    if (isCadSourceMedia(data) && isNonRasterDisplayPath(imagePath)) {
      const pdfSize = await PdfTileViewer.probeLogicalSize(
        fileServeUrl(pdfPath),
        data.page_1based || 1,
        150,
      );
      logicalWidth = pdfSize.width;
      logicalHeight = pdfSize.height;
    } else {
      const pngSize = await loadImageNaturalSize(fileServeUrl(imagePath));
      logicalWidth = pngSize.width;
      logicalHeight = pngSize.height;
    }
    if (seq !== parseMountSeq) return;
    const viewKey = `${data.job_id || ""}|${pdfPath}|${data.page_1based || 1}`;
    setParseViewerDomMode("pdf");
    const viewer = PdfTileViewer.create({
      viewport: $("panzoom-viewport"),
      inner: $("panzoom-inner"),
      previewCanvas: $("parse-pdf-canvas"),
      tileLayer: $("parse-tile-layer"),
      overlayCanvas: $("parse-bbox-canvas"),
      pdfUrl: fileServeUrl(pdfPath),
      pageIndex: data.page_1based || 1,
      logicalWidth,
      logicalHeight,
      dpi: 150,
      onRedraw: drawParseBboxes,
      shouldPreserveView: () => state.parseViewKey === viewKey && parseViewShouldPreserve(),
      onPointerDown: (e) => handleParseViewportPointer(e),
      onReset: () => {
        state.selectedAnnotationId = null;
        state.selectedTextItem = null;
      },
      onViewChange: (pz) => {
        if (state.panZoom === pz) syncZoomControl("parse");
      },
      resetBtn: $("btn-zoom-reset"),
    });
    state.parsePdfViewer = viewer;
    state.parseViewerMode = "pdf";
    state.panZoom = viewer;
    try {
      await viewer.ready;
      if (seq !== parseMountSeq || state.parsePdfViewer !== viewer) {
        await viewer.destroy();
        return;
      }
      if (
        keptView
        && keptView.key === viewKey
        && Number.isFinite(keptView.scale)
        && Number.isFinite(keptView.tx)
        && Number.isFinite(keptView.ty)
      ) {
        viewer.scale = keptView.scale;
        viewer.tx = keptView.tx;
        viewer.ty = keptView.ty;
        viewer.apply();
      }
      state.parseViewKey = viewKey;
      drawParseBboxes();
      syncZoomControl("parse");
      return;
    } catch (err) {
      console.warn("[viewer] PDF 初始化失败，回退 PNG", err);
      await viewer.destroy();
      if (seq !== parseMountSeq) return;
      setParseViewerDomMode("png");
    }
  }

  state.parseViewerMode = "png";
  state.panZoom = state.pngPanZoom;
  state.parseViewKey = `${data.job_id || ""}|${imagePath}`;
  setParseViewerDomMode("png");
  if (img && imagePath) {
    const changed = img.dataset.srcPath !== imagePath;
    if (changed) {
      img.dataset.fittedPath = "";
      img.dataset.srcPath = imagePath;
      img.src = fileServeUrl(imagePath);
    }
    if (img.complete && img.naturalWidth && img.dataset.srcPath === imagePath) {
      state.panZoom?.handleImageLoad?.();
    }
  }
  syncZoomControl("parse");
}

async function mountPreviewDrawingSurface(job, parseData) {
  await teardownPreviewPdfViewer();
  const arts = job.drawing?.parse_artifacts || {};
  const imagePath =
    job.drawing?.image_path
    || arts.parse_image_path
    || arts.preview_png
    || arts.image_path
    || job.image_path
    || "";
  const img = $("preview-image");
  const data = parseData || { parse_artifacts: arts, page_1based: job.page_1based, media_type: job.media_type, source_path: job.source_path, orientation: parseData?.orientation };
  const usePdf = await shouldUsePdfViewerForParseData(data, imagePath);

  if (usePdf) {
    const pdfPath = resolvePdfPathFromParseData(data);
    const pngSize = await loadImageNaturalSize(fileServeUrl(imagePath));
    setPreviewViewerDomMode("pdf");
    const viewer = PdfTileViewer.create({
      viewport: $("preview-panzoom-viewport"),
      inner: $("preview-panzoom-inner"),
      previewCanvas: $("preview-pdf-canvas"),
      tileLayer: $("preview-tile-layer"),
      overlayCanvas: $("bbox-canvas"),
      pdfUrl: fileServeUrl(pdfPath),
      pageIndex: data.page_1based || job.page_1based || 1,
      logicalWidth: pngSize.width,
      logicalHeight: pngSize.height,
      dpi: 150,
      onRedraw: drawReportBboxes,
      shouldPreserveView: () => !!state.selectedReportAnnotationId || !!state.selectedReportTextItem,
      onPointerDown: (e) => {
        if (!job?.drawing?.annotations?.length) return false;
        const { x, y } = screenToPreviewImageCoords(e.clientX, e.clientY);
        const id = hitTestReportAnnotation(x, y);
        if (!id) return false;
        selectReportAnnotation(id, { focus: false });
        return true;
      },
      onReset: () => {
        state.selectedReportAnnotationId = null;
        state.selectedReportTextItem = null;
      },
      onViewChange: (pz) => {
        if (state.previewPanZoom === pz) syncZoomControl("report");
      },
      resetBtn: $("btn-preview-zoom-reset"),
    });
    try {
      await viewer.ready;
      state.previewPdfViewer = viewer;
      state.previewViewerMode = "pdf";
      state.previewPanZoom = viewer;
      drawReportBboxes();
      syncZoomControl("report");
      return;
    } catch (err) {
      console.warn("[viewer] 报告 PDF 初始化失败，回退 PNG", err);
      await viewer.destroy();
      setPreviewViewerDomMode("png");
    }
  }

  state.previewViewerMode = "png";
  state.previewPanZoom = state.pngPreviewPanZoom;
  setPreviewViewerDomMode("png");
  if (img && imagePath) {
    if (img.dataset.srcPath !== imagePath) {
      img.dataset.srcPath = imagePath;
      img.src = fileServeUrl(imagePath);
    } else if (img.complete && img.naturalWidth) {
      state.previewPanZoom?.handleImageLoad?.();
    }
  }
  syncZoomControl("report");
}

function createPanZoom({ viewport, inner, img, canvas, resetBtn, onRedraw, onPointerDown, shouldPreserveView, onViewChange, activeZoom }) {
  const pz = {
    scale: 1,
    tx: 0,
    ty: 0,
    dragging: false,
    lastX: 0,
    lastY: 0,
    cancelInteraction() {
      this.dragging = false;
      viewport.classList.remove("grabbing");
    },
    apply() {
      if (activeZoom && activeZoom() !== this) return;
      inner.style.transform = `translate(${this.tx}px, ${this.ty}px) scale(${this.scale})`;
      if (onRedraw) onRedraw();
      onViewChange?.(this);
    },
    fitImage() {
      if (activeZoom && activeZoom() !== this) return;
      if (!img.naturalWidth) return;
      const vw = viewport.clientWidth;
      const vh = viewport.clientHeight;
      const s = Math.min(vw / img.naturalWidth, vh / img.naturalHeight);
      this.scale = s;
      this.tx = (vw - img.naturalWidth * s) / 2;
      this.ty = (vh - img.naturalHeight * s) / 2;
      this.apply();
    },
    handleImageLoad() {
      if (activeZoom && activeZoom() !== this) return;
      if (canvas?.id !== "parse-bbox-canvas") syncCanvasToImage(img, canvas);
      const pathChanged = img.dataset.fittedPath !== img.dataset.srcPath;
      if (!pathChanged && shouldPreserveView?.()) {
        if (onRedraw) onRedraw();
      } else {
        this.fitImage();
        img.dataset.fittedPath = img.dataset.srcPath || "";
      }
    },
  };

  const onWheel = (e) => {
    if (activeZoom && activeZoom() !== pz) return;
    e.preventDefault();
    const rect = viewport.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const prev = pz.scale;
    const factor = e.deltaY < 0 ? 1.12 : 0.89;
    pz.scale = Math.min(8, Math.max(0.08, pz.scale * factor));
    pz.tx = mx - (mx - pz.tx) * (pz.scale / prev);
    pz.ty = my - (my - pz.ty) * (pz.scale / prev);
    pz.apply();
  };

  const onMouseDown = (e) => {
    if (activeZoom && activeZoom() !== pz) return;
    if (e.button !== 0) return;
    if (onPointerDown?.(e)) return;
    pz.dragging = true;
    pz.lastX = e.clientX;
    pz.lastY = e.clientY;
    viewport.classList.add("grabbing");
  };

  pz.reattachViewport = () => {
    viewport.onwheel = onWheel;
    viewport.onmousedown = onMouseDown;
  };
  pz.reattachViewport();
  const onMove = (e) => {
    if (!pz.dragging) return;
    if (activeZoom && activeZoom() !== pz) {
      pz.cancelInteraction();
      return;
    }
    pz.tx += e.clientX - pz.lastX;
    pz.ty += e.clientY - pz.lastY;
    pz.lastX = e.clientX;
    pz.lastY = e.clientY;
    pz.apply();
  };
  const onUp = () => {
    pz.dragging = false;
    viewport.classList.remove("grabbing");
  };
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);

  img.addEventListener("load", () => {
    if (activeZoom && activeZoom() !== pz) return;
    const expected = img.dataset.srcPath || "";
    if (expected) {
      let current = "";
      try {
        current = decodeURIComponent(img.currentSrc || img.src || "");
      } catch (_) {
        current = img.currentSrc || img.src || "";
      }
      if (!current.includes(expected)) return;
    }
    pz.handleImageLoad();
  });

  if (resetBtn) {
    resetBtn.onclick = () => {
      if (img.id === "parse-image") {
        state.selectedAnnotationId = null;
        state.selectedTextItem = null;
      }
      if (img.id === "preview-image") {
        state.selectedReportAnnotationId = null;
        state.selectedReportTextItem = null;
      }
      pz.fitImage();
    };
  }
  return pz;
}

function initPanZoom() {
  const parseViewport = $("panzoom-viewport");
  if (parseViewport && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => {
      if (state.parseData) drawParseBboxes();
    }).observe(parseViewport);
  }
  const tileLayer = $("parse-tile-layer");
  if (tileLayer && typeof MutationObserver !== "undefined" && !tileLayer.dataset.bubbleWatch) {
    tileLayer.dataset.bubbleWatch = "1";
    let tileRedraw = 0;
    new MutationObserver(() => {
      if (!isBubbleResultView()) return;
      cancelAnimationFrame(tileRedraw);
      tileRedraw = requestAnimationFrame(() => drawParseBboxes());
    }).observe(tileLayer, { childList: true });
  }
  state.pngPanZoom = createPanZoom({
    viewport: $("panzoom-viewport"),
    inner: $("panzoom-inner"),
    img: $("parse-image"),
    canvas: $("parse-bbox-canvas"),
    resetBtn: $("btn-zoom-reset"),
    onViewChange: (pz) => {
      if (state.panZoom === pz) syncZoomControl("parse");
    },
    onRedraw: drawParseBboxes,
    shouldPreserveView: () => parseViewShouldPreserve(),
    onPointerDown: (e) => handleParseViewportPointer(e),
    activeZoom: () => state.panZoom,
  });
  state.panZoom = state.pngPanZoom;
}

function initPreviewPanZoom() {
  state.pngPreviewPanZoom = createPanZoom({
    viewport: $("preview-panzoom-viewport"),
    inner: $("preview-panzoom-inner"),
    img: $("preview-image"),
    canvas: $("bbox-canvas"),
    resetBtn: $("btn-preview-zoom-reset"),
    onViewChange: (pz) => {
      if (state.previewPanZoom === pz) syncZoomControl("report");
    },
    onRedraw: drawReportBboxes,
    shouldPreserveView: () => !!state.selectedReportAnnotationId || !!state.selectedReportTextItem,
    activeZoom: () => state.previewPanZoom,
    onPointerDown: (e) => {
      if (!state.previewJob?.drawing?.annotations?.length) return false;
      const { x, y } = screenToPreviewImageCoords(e.clientX, e.clientY);
      const id = hitTestReportAnnotation(x, y);
      if (!id) return false;
      selectReportAnnotation(id, { focus: false });
      return true;
    },
  });
  state.previewPanZoom = state.pngPreviewPanZoom;
}

function drawReportBboxes() {
  const job = state.previewJob;
  const canvas = $("bbox-canvas");
  const size = getPreviewLogicalSize();
  if (!job || !size?.width || !canvas) return;
  syncOverlayCanvas(canvas, size, { pdfMode: state.previewViewerMode === "pdf" });
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const scale = state.previewPanZoom?.scale || 1;

  const failAnnIds = new Set();
  const failTextAreas = new Set();
  (job.report?.results || []).forEach((r) => {
    if (r.audit_status !== "FAIL") return;
    if (r.rule_type === "TEXT_AREA" && r.target) failTextAreas.add(r.target);
    (r.issue_list || []).forEach((i) => {
      if (i.annotation_id) failAnnIds.add(i.annotation_id);
      else if (i.target_area || r.target) failTextAreas.add(i.target_area || r.target);
    });
  });

  if (job.drawing?.annotations?.length) {
    job.drawing.annotations.forEach((a) => {
      const [x1, y1, x2, y2] = a.bbox || [];
      if (x2 == null) return;
      const selected = a.annotation_id === state.selectedReportAnnotationId;
      if (selected) {
        ctx.fillStyle = annotationSourceFillColor(a.source, { selected: true }) || "rgba(251, 191, 36, 0.18)";
        ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
      }
      ctx.strokeStyle = annotationSourceStrokeColor(a.source, {
        selected,
        fail: failAnnIds.has(a.annotation_id),
      });
      ctx.lineWidth = (selected ? 3.5 : 2) / scale;
      ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
    });
  }

  const selText = state.selectedReportTextItem;
  const drawNormBox = (normBox, { selected = false, fail = false, area = "" } = {}) => {
    const px = normBoxToPixel(normBox, size.width, size.height);
    if (!px) return;
    const [x1, y1, x2, y2] = px;
    const color = TEXT_AREA_SECTION_COLORS[area] || "#ef4444";
    if (selected) {
      ctx.fillStyle = "rgba(251, 191, 36, 0.22)";
      ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
      ctx.strokeStyle = "#fbbf24";
      ctx.lineWidth = 3.5 / scale;
    } else {
      ctx.strokeStyle = fail ? "#ef4444" : color;
      ctx.lineWidth = 2 / scale;
    }
    ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
  };

  failTextAreas.forEach((area) => {
    if (selText?.area === area) return;
    resolveReportTextAreaBoxes(area, null, null).forEach((box) => {
      drawNormBox(box, { fail: true, area });
    });
  });

  if (selText?.area) {
    resolveReportTextAreaBoxes(selText.area, selText.boxPageNorm, selText.boxRegions).forEach((box) => {
      drawNormBox(box, { selected: true, area: selText.area });
    });
  }
}


function mountParseOverlayCanvas(canvas) {
  const viewport = $("panzoom-viewport");
  if (!canvas || !viewport) return null;
  if (canvas.parentElement !== viewport) viewport.appendChild(canvas);
  return viewport;
}

function parseOverlayMap(logicalW) {
  const pz = state.panZoom || {};
  const viewScale = pz.scale || 1;
  let unit = viewScale;
  if (state.parseViewerMode === "pdf" && logicalW) {
    const layoutW = pz.layoutWidth || logicalW;
    unit = viewScale * (layoutW / logicalW);
  }
  return { unit, ox: pz.tx || 0, oy: pz.ty || 0 };
}

function beginParseOverlay(canvas) {
  const viewport = mountParseOverlayCanvas(canvas);
  if (!viewport) return null;
  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  const cssW = viewport.clientWidth;
  const cssH = viewport.clientHeight;
  if (cssW < 2 || cssH < 2) return null;
  const bw = Math.max(1, Math.round(cssW * dpr));
  const bh = Math.max(1, Math.round(cssH * dpr));
  canvas.style.position = "absolute";
  canvas.style.width = `${cssW}px`;
  canvas.style.height = `${cssH}px`;
  canvas.style.maxWidth = "100%";
  canvas.style.maxHeight = "100%";
  if (canvas.width !== bw || canvas.height !== bh) {
    canvas.width = bw;
    canvas.height = bh;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);
  return { ctx };
}

function annotationBubbleRadius(index) {
  const text = String(index ?? "");
  return text.length > 2 ? 16 : text.length > 1 ? 13 : 11;
}

function rectRayExit(left, top, w, h, dx, dy) {
  const cx = left + w / 2;
  const cy = top + h / 2;
  let t = Infinity;
  if (dx > 1e-6) t = Math.min(t, (left + w - cx) / dx);
  else if (dx < -1e-6) t = Math.min(t, (left - cx) / dx);
  if (dy > 1e-6) t = Math.min(t, (top + h - cy) / dy);
  else if (dy < -1e-6) t = Math.min(t, (top - cy) / dy);
  if (!Number.isFinite(t)) t = 0;
  return { x: cx + dx * t, y: cy + dy * t };
}

function calloutDirection(item, left, top, w, h, sx, sy) {
  const cx = left + w / 2;
  const cy = top + h / 2;
  const regions = state.parseLayoutRegions || [];
  const matched = String(item?.region || "").match(/^(.*)#(\d+)$/i);
  if (matched && regions.length) {
    const roi = regions[Number(matched[2]) - 1];
    if (roi?.xyxy && (!roi.kind || roi.kind === matched[1].toLowerCase())) {
      const [x1, y1, x2, y2] = roi.xyxy;
      const dx = cx - sx((x1 + x2) / 2);
      const dy = cy - sy((y1 + y2) / 2);
      const len = Math.hypot(dx, dy);
      if (len > 4) return { x: dx / len, y: dy / len };
    }
  }
  return { x: 0, y: -1 };
}

function buildCallout(rect, dir, r, lead) {
  const anchor = rectRayExit(rect.left, rect.top, rect.w, rect.h, dir.x, dir.y);
  const bubble = {
    x: anchor.x + dir.x * (lead + r),
    y: anchor.y + dir.y * (lead + r),
  };
  return {
    anchor,
    bubble,
    r,
    lead,
    dir,
    lineEnd: { x: bubble.x - dir.x * r, y: bubble.y - dir.y * r },
  };
}

function annotationCalloutGeometry(item, index, left, top, w, h, sx, sy) {
  const dir = calloutDirection(item, left, top, w, h, sx, sy);
  return buildCallout({ left, top, w, h }, dir, annotationBubbleRadius(index), 16);
}

const drawingInkCache = { key: "", sample: null };
const tileInkCache = new WeakMap();

function pixelIsWhite(imageData, x, y) {
  if (!imageData || x < 0 || y < 0 || x >= imageData.width || y >= imageData.height) return false;
  const i = (y * imageData.width + x) * 4;
  const d = imageData.data;
  return d[i] >= 250 && d[i + 1] >= 250 && d[i + 2] >= 250;
}

function rasterImageData(source, sw, sh) {
  const maxPix = 16e6;
  let dw = sw;
  let dh = sh;
  if (sw * sh > maxPix) {
    const k = Math.sqrt(maxPix / (sw * sh));
    dw = Math.max(1, Math.round(sw * k));
    dh = Math.max(1, Math.round(sh * k));
  }
  const canvas = document.createElement("canvas");
  canvas.width = dw;
  canvas.height = dh;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(source, 0, 0, dw, dh);
  return ctx.getImageData(0, 0, dw, dh);
}

function drawingInkStamp() {
  const img = $("parse-image");
  const tiles = [...($("parse-tile-layer")?.querySelectorAll("canvas.pdf-tile") || [])]
    .map((node) => node.dataset.tile || "")
    .join(",");
  return `${state.parseViewerMode}|${img?.currentSrc || ""}|${img?.naturalWidth || 0}|${tiles}`;
}

function createDrawingInkSampler(logicalW, logicalH) {
  const stamp = `${drawingInkStamp()}|${logicalW}x${logicalH}`;
  if (drawingInkCache.key === stamp && drawingInkCache.sample) return drawingInkCache.sample;
  let imageData = null;
  let scaleX = 1;
  let scaleY = 1;
  try {
    if (state.parseViewerMode === "pdf") {
      const preview = $("parse-pdf-canvas");
      if (preview?.width && preview?.height) {
        imageData = rasterImageData(preview, preview.width, preview.height);
        scaleX = imageData.width / logicalW;
        scaleY = imageData.height / logicalH;
      }
    } else {
      const img = $("parse-image");
      if (img?.naturalWidth && img.complete) {
        imageData = rasterImageData(img, img.naturalWidth, img.naturalHeight);
        scaleX = imageData.width / logicalW;
        scaleY = imageData.height / logicalH;
      }
    }
  } catch (err) {
    console.warn("[parse] 图纸底色读取失败", err);
    imageData = null;
  }
  const tiles = [...($("parse-tile-layer")?.querySelectorAll("canvas.pdf-tile") || [])].map((canvas) => {
    let data = tileInkCache.get(canvas);
    if (!data) {
      try {
        data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height);
        tileInkCache.set(canvas, data);
      } catch (err) {
        data = null;
      }
    }
    return {
      x: parseFloat(canvas.style.left) || 0,
      y: parseFloat(canvas.style.top) || 0,
      w: parseFloat(canvas.style.width) || 0,
      h: parseFloat(canvas.style.height) || 0,
      data,
    };
  }).filter((tile) => tile.data && tile.w > 0 && tile.h > 0);
  const layoutW = state.panZoom?.layoutWidth || logicalW;
  const layoutH = state.panZoom?.layoutHeight || logicalH;
  const sample = {
    ready: Boolean(imageData) || tiles.length > 0,
    isWhite(lx, ly) {
      if (tiles.length && layoutW && layoutH) {
        const gx = (lx / logicalW) * layoutW;
        const gy = (ly / logicalH) * layoutH;
        const tile = tiles.find((item) => gx >= item.x && gy >= item.y && gx < item.x + item.w && gy < item.y + item.h);
        if (tile) {
          const tx = Math.floor(((gx - tile.x) / tile.w) * tile.data.width);
          const ty = Math.floor(((gy - tile.y) / tile.h) * tile.data.height);
          return pixelIsWhite(tile.data, tx, ty);
        }
      }
      if (!imageData) return false;
      return pixelIsWhite(imageData, Math.floor(lx * scaleX), Math.floor(ly * scaleY));
    },
  };
  drawingInkCache.key = stamp;
  drawingInkCache.sample = sample;
  return sample;
}

function diskOnWhite(sampler, map, bubble, radius) {
  if (!sampler?.ready) return false;
  const pad = 2;
  const rad = radius + pad;
  const step = 1.75;
  for (let y = -rad; y <= rad; y += step) {
    for (let x = -rad; x <= rad; x += step) {
      if (x * x + y * y > rad * rad) continue;
      const lx = (bubble.x + x - map.ox) / map.unit;
      const ly = (bubble.y + y - map.oy) / map.unit;
      if (!sampler.isWhite(lx, ly)) return false;
    }
  }
  return true;
}

function leaderOnWhite(sampler, map, geom) {
  if (!sampler?.ready) return false;
  for (let t = 0.28; t <= 0.96; t += 0.17) {
    const x = geom.anchor.x + (geom.lineEnd.x - geom.anchor.x) * t;
    const y = geom.anchor.y + (geom.lineEnd.y - geom.anchor.y) * t;
    const lx = (x - map.ox) / map.unit;
    const ly = (y - map.oy) / map.unit;
    if (!sampler.isWhite(lx, ly)) return false;
  }
  return true;
}

function segmentsCross(a, b, c, d) {
  const orient = (p, q, r) => Math.sign((q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x));
  return orient(a, b, c) * orient(a, b, d) < 0 && orient(c, d, a) * orient(c, d, b) < 0;
}

function pointSegDist(p, a, b) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len2 = dx * dx + dy * dy || 1;
  const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2));
  return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
}

function circleHitsRect(cx, cy, r, rect) {
  const x = Math.max(rect.left, Math.min(cx, rect.left + rect.w));
  const y = Math.max(rect.top, Math.min(cy, rect.top + rect.h));
  return (cx - x) ** 2 + (cy - y) ** 2 < r * r;
}

function pointInRect(x, y, rect) {
  return x >= rect.left && x <= rect.left + rect.w && y >= rect.top && y <= rect.top + rect.h;
}

function segmentHitsRect(a, b, rect) {
  const edges = [
    [{ x: rect.left, y: rect.top }, { x: rect.left + rect.w, y: rect.top }],
    [{ x: rect.left + rect.w, y: rect.top }, { x: rect.left + rect.w, y: rect.top + rect.h }],
    [{ x: rect.left + rect.w, y: rect.top + rect.h }, { x: rect.left, y: rect.top + rect.h }],
    [{ x: rect.left, y: rect.top + rect.h }, { x: rect.left, y: rect.top }],
  ];
  if (edges.some(([p, q]) => segmentsCross(a, b, p, q))) return true;
  const midX = (a.x + b.x) / 2;
  const midY = (a.y + b.y) / 2;
  return pointInRect(midX, midY, rect);
}

function calloutBlocked(geom, obstacles, placed, ownId) {
  const gap = 4;
  const own = obstacles.find((rect) => rect.id === ownId);
  if (obstacles.some((rect) => rect.id !== ownId && (
    circleHitsRect(geom.bubble.x, geom.bubble.y, geom.r + 2, rect)
    || segmentHitsRect(geom.anchor, geom.lineEnd, rect)
  ))) return true;
  if (own && circleHitsRect(geom.bubble.x, geom.bubble.y, geom.r, own)) return true;
  return placed.some((other) => {
    const dx = geom.bubble.x - other.bubble.x;
    const dy = geom.bubble.y - other.bubble.y;
    const min = geom.r + other.r + gap;
    if (dx * dx + dy * dy < min * min) return true;
    if (segmentsCross(geom.anchor, geom.lineEnd, other.anchor, other.lineEnd)) return true;
    if (pointSegDist(geom.bubble, other.anchor, other.lineEnd) < geom.r + 2) return true;
    if (pointSegDist(other.bubble, geom.anchor, geom.lineEnd) < other.r + 2) return true;
    return false;
  });
}

function computeCalloutPlan(specs, map, sampler, obstacles) {
  const plan = new Map();
  const placed = [];
  const leads = [16, 30, 46, 66, 90];
  [...specs].sort((a, b) => a.index - b.index).forEach((spec) => {
    const rect = { left: spec.left, top: spec.top, w: spec.w, h: spec.h };
    const base = calloutDirection(spec.item, spec.left, spec.top, spec.w, spec.h, (x) => x * map.unit + map.ox, (y) => y * map.unit + map.oy);
    const baseAng = Math.atan2(base.y, base.x);
    const r = annotationBubbleRadius(spec.index);
    let chosen = null;
    let clear = null;
    for (let i = 0; i < 24 && !chosen; i += 1) {
      const mag = Math.ceil(i / 2);
      const sign = i === 0 ? 0 : (i % 2 === 1 ? 1 : -1);
      const ang = baseAng + sign * mag * (Math.PI / 12);
      const dir = { x: Math.cos(ang), y: Math.sin(ang) };
      for (let n = 0; n < leads.length; n += 1) {
        const geom = buildCallout(rect, dir, r, leads[n]);
        if (calloutBlocked(geom, obstacles, placed, spec.item.annotation_id)) continue;
        if (!clear) clear = geom;
        if (sampler.ready && (!diskOnWhite(sampler, map, geom.bubble, r) || !leaderOnWhite(sampler, map, geom))) continue;
        chosen = geom;
        break;
      }
    }
    if (!chosen) chosen = clear || buildCallout(rect, base, r, 16);
    plan.set(spec.item.annotation_id, { dir: chosen.dir, lead: chosen.lead });
    placed.push(chosen);
  });
  return plan;
}

function layoutAnnotationCallouts(specs, map, logicalW, logicalH) {
  const sampler = createDrawingInkSampler(logicalW, logicalH);
  const obstacles = specs.map((spec) => ({
    id: spec.item.annotation_id,
    left: spec.left,
    top: spec.top,
    w: spec.w,
    h: spec.h,
  }));
  const signature = specs.map((spec) => spec.item.annotation_id).join(",");
  const key = `${drawingInkStamp()}|${logicalW}x${logicalH}|${map.unit.toFixed(3)}|${signature}`;
  if (!sampler.ready || state.parseCalloutPlanKey !== key || !state.parseCalloutPlan) {
    const plan = computeCalloutPlan(specs, map, sampler, obstacles);
    if (sampler.ready) {
      state.parseCalloutPlanKey = key;
      state.parseCalloutPlan = plan;
    } else {
      state.parseCalloutPlanKey = "";
      state.parseCalloutPlan = plan;
    }
  }
  const geoms = new Map();
  specs.forEach((spec) => {
    const saved = state.parseCalloutPlan.get(spec.item.annotation_id);
    const rect = { left: spec.left, top: spec.top, w: spec.w, h: spec.h };
    const r = annotationBubbleRadius(spec.index);
    const geom = saved
      ? buildCallout(rect, saved.dir, r, saved.lead)
      : annotationCalloutGeometry(spec.item, spec.index, spec.left, spec.top, spec.w, spec.h, (x) => x * map.unit + map.ox, (y) => y * map.unit + map.oy);
    geoms.set(spec.item.annotation_id, geom);
  });
  state.parseCalloutGeoms = geoms;
  return geoms;
}

function hitTestAnnotationCallout(clientX, clientY) {
  const viewport = $("panzoom-viewport");
  const geoms = state.parseCalloutGeoms;
  if (!viewport || !geoms?.size) return null;
  const rect = viewport.getBoundingClientRect();
  const px = clientX - rect.left;
  const py = clientY - rect.top;
  let found = null;
  geoms.forEach((geom, id) => {
    const dx = px - geom.bubble.x;
    const dy = py - geom.bubble.y;
    if (dx * dx + dy * dy <= (geom.r + 2) ** 2) found = id;
  });
  return found;
}

function drawAnnotationIndexBubble(ctx, x, y, index, selected) {
  const text = String(index);
  const r = annotationBubbleRadius(index);
  ctx.save();
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fillStyle = selected ? "#d97706" : "#005bab";
  ctx.fill();
  ctx.lineWidth = 1.5;
  ctx.strokeStyle = "#ffffff";
  ctx.stroke();
  ctx.fillStyle = "#ffffff";
  ctx.font = '700 12px "Segoe UI", "Microsoft YaHei", sans-serif';
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(text, x, y);
  ctx.restore();
}

function drawAnnotationCallout(ctx, geom, index, selected) {
  const color = selected ? "#d97706" : "#005bab";
  ctx.save();
  ctx.lineCap = "round";
  ctx.beginPath();
  ctx.moveTo(geom.anchor.x, geom.anchor.y);
  ctx.lineTo(geom.lineEnd.x, geom.lineEnd.y);
  ctx.strokeStyle = "#ffffff";
  ctx.lineWidth = 4;
  ctx.stroke();
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(geom.anchor.x, geom.anchor.y, 2.2, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.restore();
  drawAnnotationIndexBubble(ctx, geom.bubble.x, geom.bubble.y, index, selected);
}

function drawParseBboxes() {
  const data = state.parseData;
  const canvas = $("parse-bbox-canvas");
  const size = getParseLogicalSize();
  if (!data || !size?.width || !canvas) return;
  const overlay = beginParseOverlay(canvas);
  if (!overlay) return;
  const { ctx } = overlay;
  const map = parseOverlayMap(size.width);
  const sx = (x) => x * map.unit + map.ox;
  const sy = (y) => y * map.unit + map.oy;

  const bubble = isBubbleResultView();
  const activeTab = document.querySelector("#parse-sub-tabs .sub-tab.active")?.dataset.parseTab;

  if (bubble || activeTab === "annotations") {
    const items = data.annotations?.items || [];
    if (bubble) {
      currentBubbleOrder();
      if (state.bubbleListSignature !== state.bubbleNumberSignature) renderBubbleAnnotationList();
    }
    const bubbleSpecs = [];
    items.forEach((a) => {
      const [x1, y1, x2, y2] = a.bbox || [];
      if (x2 == null) return;
      const selected = a.annotation_id === state.selectedAnnotationId;
      const left = sx(x1);
      const top = sy(y1);
      const w = (x2 - x1) * map.unit;
      const h = (y2 - y1) * map.unit;
      const fill = annotationSourceFillColor(a.source, { selected });
      if (fill) {
        ctx.fillStyle = fill;
        ctx.fillRect(left, top, w, h);
      }
      ctx.strokeStyle = annotationSourceStrokeColor(a.source, { selected });
      ctx.lineWidth = selected ? 3.5 : 2;
      ctx.strokeRect(left, top, w, h);
      if (bubble) {
        bubbleSpecs.push({
          item: a,
          index: bubbleNoOf(a),
          left,
          top,
          w,
          h,
          selected,
        });
      }
    });
    if (bubble) {
      const geoms = layoutAnnotationCallouts(bubbleSpecs, map, size.width, size.height);
      bubbleSpecs
        .sort((a, b) => Number(a.selected) - Number(b.selected))
        .forEach((spec) => {
          const geom = geoms.get(spec.item.annotation_id);
          if (geom) drawAnnotationCallout(ctx, geom, spec.index, spec.selected);
        });
    }
    return;
  }

  if (TEXT_AREA_TABS.has(activeTab)) {
    const items = data.text_areas?.[activeTab]?.items || [];
    const color = TEXT_AREA_SECTION_COLORS[activeTab] || "#3b82f6";
    items.forEach((_, index) => {
      const normBox = resolveTextItemBox(activeTab, index);
      if (!normBox) return;
      const px = normBoxToPixel(normBox, size.width, size.height);
      if (!px) return;
      const [x1, y1, x2, y2] = px;
      const selected = state.selectedTextItem?.area === activeTab && state.selectedTextItem?.index === index;
      const left = sx(x1);
      const top = sy(y1);
      const w = (x2 - x1) * map.unit;
      const h = (y2 - y1) * map.unit;
      if (selected) {
        ctx.fillStyle = "rgba(251, 191, 36, 0.22)";
        ctx.fillRect(left, top, w, h);
      }
      ctx.strokeStyle = selected ? "#fbbf24" : color;
      ctx.lineWidth = selected ? 3.5 : 2;
      ctx.strokeRect(left, top, w, h);
    });
  }
}

let parseLoadSeq = 0;

function scheduleParseViewFit(seq) {
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      if (seq !== parseLoadSeq) return;
      const pz = state.panZoom;
      if (!pz || pz.dragging) return;
      pz.fitImage?.();
      drawParseBboxes();
    });
  });
}

async function loadParseResult(jobId, { silent = false } = {}) {
  const seq = ++parseLoadSeq;
  const stale = () => seq !== parseLoadSeq;
  const agent = window.__PARSE_AGENT__ || {};
  const effectiveId = agent.jobId || jobId;
  const parseUrl = agent.parseEndpoint || `/api/jobs/${effectiveId}/parse`;
  if (!silent) {
    document.querySelector('[data-tab="parse"]')?.click();
  }
  state.currentParseJobId = effectiveId;
  if (!agent.jobId) {
    renderJobPickers();
  }

  const prevSelectedAnn = state.selectedAnnotationId;
  const prevSelectedText = state.selectedTextItem;

  let data;
  try {
    data = await api(parseUrl);
  } catch (e) {
    if (stale()) return;
    $("parse-content").classList.add("hidden");
    const idle = $("parse-idle");
    const message = `<p class="issue">${escapeHtml(e.message)}</p>`;
    if (idle) {
      idle.classList.remove("hidden");
      idle.innerHTML = message;
    } else if ($("parse-meta")) {
      $("parse-meta").innerHTML = message;
    }
    stopParsePoll();
    return;
  }
  if (stale()) return;

  state.parseData = data;
  if (!silent) {
    state.selectedAnnotationId = null;
    state.selectedTextItem = null;
  }
  updateAnnotationCanvasMode();
  $("parse-content").classList.remove("hidden");
  $("parse-idle")?.classList.add("hidden");

  const fileName = data.source_filename || "";
  const title = data.display_name || data.task_name || fileName || data.recognition_id || effectiveId;
  const pageNote = data.media_type === "pdf"
    ? `PDF · 第 ${data.page_1based}/${data.total_pages} 页`
    : (window.__PARSE_AGENT__ ? "图像" : "");
  const duplicateName = fileName && (fileName === title || title.endsWith(fileName));
  const showFileName = Boolean(fileName) && (window.__PARSE_AGENT__ || !duplicateName);
  const warningHtml = window.__PARSE_AGENT__
    ? renderParseWarnings(data.parse_warnings, { inline: true })
    : "";
  const metaEl = $("parse-meta");
  if (metaEl) {
    const noteHtml = pageNote ? ` · ${pageNote}` : "";
    const fileHtml = showFileName
      ? `<span class="parse-meta-sep muted" aria-hidden="true">·</span>
    <span class="parse-meta-file muted" title="${escapeHtml(fileName)}">${escapeHtml(fileName)}</span>`
      : "";
    metaEl.innerHTML = `
    <span class="parse-meta-title"><strong>${escapeHtml(title)}</strong>${noteHtml}</span>
    ${fileHtml}
    ${formatOrientationHint(data.orientation, { inline: true })}
    ${warningHtml}`;
  }

  updateParseViewerLabel(data.orientation);

  renderParseStatusBar(data.parse_status);
  updateParseTabCounts(data);
  renderBubbleAnnotationList();
  void loadParseLayoutRegions(data);

  await mountParseDrawingSurface(data, { refit: !silent });
  if (stale()) return;

  const activeTab = document.querySelector("#parse-sub-tabs .sub-tab.active")?.dataset.parseTab || "title_block";
  if (silent && activeTab === "annotations" && prevSelectedAnn) {
    renderParseSubPanel("annotations");
    const stillExists = data.annotations?.items?.some((a) => a.annotation_id === prevSelectedAnn);
    if (stillExists) {
      state.selectedAnnotationId = prevSelectedAnn;
      updateAnnotationRowHighlight(prevSelectedAnn, { scroll: false });
      drawParseBboxes();
    }
  } else if (silent && TEXT_AREA_TABS.has(activeTab) && prevSelectedText?.area === activeTab) {
    renderParseSubPanel(activeTab);
    const count = data.text_areas?.[activeTab]?.items?.length || 0;
    if (prevSelectedText.index < count) {
      state.selectedTextItem = prevSelectedText;
      updateTextAreaRowHighlight({ scroll: false });
      drawParseBboxes();
    }
  } else {
    renderParseSubPanel(activeTab);
    if (!silent && state.selectedAnnotationId) {
      updateAnnotationRowHighlight(state.selectedAnnotationId);
      drawParseBboxes();
    }
    if (!silent && state.selectedTextItem) {
      updateTextAreaRowHighlight();
      drawParseBboxes();
    }
  }
  refreshParseSearchAfterRender();
  if (!silent) scheduleParseViewFit(seq);

  if (isParseStillRunning(data.parse_status, data)) {
    if (!state.parsePollTimer) {
      state.parsePollTimer = setInterval(async () => {
        if (state.currentParseJobId !== effectiveId) return;
        await loadParseResult(effectiveId, { silent: true });
        if (!agent.jobId) {
          await refreshJobsInList([effectiveId]);
        }
        if (!isParseStillRunning(state.parseData?.parse_status, state.parseData)) {
          stopParsePoll();
        }
      }, 3000);
    }
  } else {
    stopParsePoll();
  }
}

async function drawPreview(job, { refocusSelection = true } = {}) {
  state.previewJob = job;
  const arts = job.drawing?.parse_artifacts || {};
  const path =
    job.drawing?.image_path
    || arts.parse_image_path
    || arts.preview_png
    || arts.image_path
    || job.image_path;
  if (!path) return;

  await mountPreviewDrawingSurface(job, state.previewParseData);

  if (refocusSelection && state.selectedReportAnnotationId) {
    const ann = getJobAnnotationMap(state.previewJob).get(state.selectedReportAnnotationId);
    if (ann?.bbox?.length >= 4) focusBboxOnPreview(ann.bbox);
  }
  fitReportPreviewViewport();
}

function syncAppHeaderHeight() {
  const header = $("app-header") || document.querySelector(".header");
  if (!header) return;
  document.documentElement.style.setProperty("--app-header-height", `${header.offsetHeight}px`);
}

document.addEventListener("DOMContentLoaded", async () => {
  await initAuthHeader();
  syncAppHeaderHeight();
  window.addEventListener("resize", syncAppHeaderHeight);
  setupTabs();
  setupParseResultCardTabs();
  setupParseSubTabs();
  setupParseSearch();
  setupImageLightbox();
  initPanZoom();
  initPreviewPanZoom();
  setupReportSplitPane();
  setupParseSplitPane();
  setupReportPreviewPane();
  setupFocusZoomControls();
  setupRuleConditionsEditor();
  initFormatTagSelect();
  initJobPackageTagSelect();
  initRerunPackageTagSelect();
  setupJobUpload();
  $("btn-start-audit")?.addEventListener("click", () => runJob().catch((e) => alert(e.message)));
  renderRulesTableHead();
  initRulesTableColumnDrag();
  setupConfirmModal();
  setupPromptModal();
  setupColorPickerModal();
  setupStdPublishModal();
  setupConfigUpload();

  $("report-summary")?.addEventListener("click", (e) => {
    const sevBtn = e.target.closest("[data-report-filter-severity]");
    if (sevBtn) {
      e.preventDefault();
      e.stopPropagation();
      setReportResultFilter({
        status: sevBtn.dataset.reportFilterStatus || "FAIL",
        severity: sevBtn.dataset.reportFilterSeverity || "",
      });
      return;
    }
    const chip = e.target.closest("[data-report-filter-status]");
    if (!chip) return;
    e.preventDefault();
    setReportResultFilter({
      status: chip.dataset.reportFilterStatus || "",
      severity: "",
    });
  });
  $("report-summary")?.addEventListener("change", (e) => {
    const t = e.target;
    if (!(t instanceof HTMLSelectElement)) return;
    if (t.id === "report-filter-package") {
      setReportResultFilter({ packageId: t.value || "" }, { toggleStatus: false });
      return;
    }
    if (t.id === "report-filter-area") {
      setReportResultFilter({ area: t.value || "" }, { toggleStatus: false });
    }
  });

  $("report-results")?.addEventListener("click", (e) => {
    const suggestBtn = e.target.closest("[data-suggest-toggle]");
    if (suggestBtn) {
      e.preventDefault();
      const panel = suggestBtn.closest(".result-block")?.querySelector("[data-suggest-panel]");
      if (!panel) return;
      panel.classList.toggle("hidden");
      suggestBtn.textContent = panel.classList.contains("hidden") ? "查看修改建议" : "收起修改建议";
      return;
    }
    const stToggle = e.target.closest("[data-report-status-toggle]");
    if (stToggle) {
      e.preventDefault();
      const key = stToggle.dataset.reportStatusToggle || "";
      const group = stToggle.closest(".report-status-group");
      if (!group) return;
      group.classList.toggle("is-collapsed");
      const collapsed = group.classList.contains("is-collapsed");
      state.reportCollapsed.status[key] = collapsed;
      const caret = stToggle.querySelector(".report-caret");
      if (caret) caret.textContent = collapsed ? "▸" : "▾";
      return;
    }
    const nestToggle = e.target.closest("[data-report-nest-toggle]");
    if (nestToggle) {
      e.preventDefault();
      const key = nestToggle.dataset.reportNestToggle || "";
      const group = nestToggle.closest(".report-sev-group");
      if (!group) return;
      group.classList.toggle("is-collapsed");
      const collapsed = group.classList.contains("is-collapsed");
      state.reportCollapsed.nest[key] = collapsed;
      const caret = nestToggle.querySelector(".report-caret");
      if (caret) caret.textContent = collapsed ? "▸" : "▾";
      return;
    }
    const textBtn = e.target.closest(".text-field-link");
    if (textBtn) {
      e.preventDefault();
      const boxRaw = textBtn.dataset.box || "";
      const boxPageNorm = boxRaw ? boxRaw.split(",").map(Number).filter((n) => !Number.isNaN(n)) : null;
      selectReportTextArea(textBtn.dataset.textArea || "", {
        boxPageNorm: boxPageNorm?.length === 4 ? boxPageNorm : null,
        focus: true,
      });
      return;
    }
    const btn = e.target.closest(".ann-id-link");
    if (!btn?.dataset.annId) return;
    e.preventDefault();
    selectReportAnnotation(btn.dataset.annId, { focus: true });
  });

  $("rule-review-area")?.addEventListener("change", () => {
    syncRuleEntryModeUI();
    const card = $("rule-form-card");
    if (card && (state.ruleEntryMode || "") !== "structured") {
      window.NlRuleEntry?.onReviewAreaChanged?.(card);
    }
  });
  $("rule-target-type")?.addEventListener("change", () => {
    $("rule-target").value = $("rule-target-type").value;
    const card = $("rule-form-card");
    if (card && (state.ruleEntryMode || "") === "structured") {
      window.FitToleranceRuleEditor?.syncCardVisibility?.(card);
    } else if (card && (state.ruleEntryMode || "") !== "structured") {
      window.RuleEditorApi?.syncNlSubtypeField?.(card, "");
      window.NlRuleEntry?.onTargetTypeChanged?.(card);
    }
  });
  $("btn-create-package")?.addEventListener("click", () => createRulePackage().catch((e) => alert(e.message)));
  setupRulePackageImport();
  initRulePackageSidebarResize();
  $("btn-save-rule")?.addEventListener("click", () => saveRule().catch((e) => alert(e.message)));
  $("btn-cancel-edit")?.addEventListener("click", () => {
    resetRuleForm();
    closeRuleFormModal();
  });
  $("btn-rule-form-close")?.addEventListener("click", () => {
    resetRuleForm();
    closeRuleFormModal();
  });
  // 仅「按下与松开都在遮罩空白处」才关闭，避免在表单内按下后拖到背景误关
  let ruleFormOverlayPointerDown = false;
  $("rule-form-modal")?.addEventListener("pointerdown", (e) => {
    ruleFormOverlayPointerDown = e.target?.id === "rule-form-modal";
  });
  $("rule-form-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "rule-form-modal" && ruleFormOverlayPointerDown) {
      resetRuleForm();
      closeRuleFormModal();
    }
    ruleFormOverlayPointerDown = false;
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const lb = $("image-lightbox");
    if (lb && !lb.classList.contains("hidden")) {
      closeImageLightbox().catch((err) => alert(err.message || "关闭预览失败"));
      return;
    }
    const rerunModal = $("report-rerun-modal");
    if (rerunModal && !rerunModal.classList.contains("hidden")) {
      closeRerunModal();
      return;
    }
    const modal = $("rule-form-modal");
    if (modal && !modal.classList.contains("hidden")) {
      resetRuleForm();
      closeRuleFormModal();
    }
  });
  $("pdf-pages-mode").addEventListener("change", () => {
    const custom = $("pdf-pages-custom");
    if ($("pdf-pages-mode").value === "custom") custom.classList.remove("hidden");
    else custom.classList.add("hidden");
  });
  $("job-select-all").addEventListener("change", (e) => {
    if (e.target.checked) {
      getFilteredJobs().forEach((j) => state.selectedJobIds.add(j.job_id));
    } else {
      getFilteredJobs().forEach((j) => state.selectedJobIds.delete(j.job_id));
    }
    renderJobs();
  });
  $("btn-batch-delete").addEventListener("click", () => batchDeleteJobs().catch((e) => alert(e.message)));

  $("job-search-input")?.addEventListener("input", (e) => {
    state.jobSearchQuery = e.target.value;
    renderJobs();
  });
  $("job-filter-result")?.addEventListener("change", (e) => {
    state.jobFilterResult = e.target.value || "all";
    renderJobs();
  });
  $("job-filter-package")?.addEventListener("change", (e) => {
    state.jobFilterPackage = e.target.value || "all";
    renderJobs();
  });

  $("job-rule-checkboxes")?.addEventListener("change", (e) => {
    const cb = e.target;
    if (cb?.type !== "checkbox" || !cb.value) return;
    if (!state.jobSelectedRuleIds) state.jobSelectedRuleIds = new Set();
    if (cb.checked) state.jobSelectedRuleIds.add(cb.value);
    else state.jobSelectedRuleIds.delete(cb.value);
    syncJobCategoryCheckboxes();
  });

  $("rule-list-select-all")?.addEventListener("change", (e) => {
    getFilteredRules().forEach((r) => {
      if (e.target.checked) state.selectedRuleIds.add(r.rule_id);
      else state.selectedRuleIds.delete(r.rule_id);
    });
    renderRules();
  });
  $("btn-export-rules")?.addEventListener("click", () => exportRules().catch((e) => alert(e.message)));
  $("btn-rule-new-nl")?.addEventListener("click", () => startNewRuleInPackage("natural_language"));
  $("btn-rule-new-structured")?.addEventListener("click", () => startNewRuleInPackage("structured"));
  $("btn-rule-new")?.addEventListener("click", () => startNewRuleInPackage("natural_language"));
  $("btn-rule-add-existing")?.addEventListener("click", openRuleAddExistingModal);
  $("btn-rule-add-existing-confirm")?.addEventListener("click", () =>
    confirmRuleAddExisting().catch((e) => alert(e.message)),
  );
  $("btn-rule-add-existing-cancel")?.addEventListener("click", closeRuleAddExistingModal);
  $("rule-add-existing-source-package")?.addEventListener("change", renderAddExistingRuleList);
  $("rule-add-existing-search")?.addEventListener("input", renderAddExistingRuleList);
  $("rule-add-existing-modal")?.addEventListener("pointerdown", (e) => {
    e.currentTarget._overlayDown = e.target?.id === "rule-add-existing-modal";
  });
  $("rule-add-existing-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "rule-add-existing-modal" && e.currentTarget._overlayDown) {
      closeRuleAddExistingModal();
    }
    e.currentTarget._overlayDown = false;
  });
  $("rule-list-filter-category")?.addEventListener("change", (e) => {
    state.ruleCategoryFilter = e.target.value || "all";
    renderRules();
  });
  $("btn-rule-copy")?.addEventListener("click", openRuleCopyModal);
  $("btn-rule-copy-confirm")?.addEventListener("click", () => confirmRuleCopy().catch((e) => alert(e.message)));
  $("btn-rule-copy-cancel")?.addEventListener("click", closeRuleCopyModal);
  $("rule-copy-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "rule-copy-modal") closeRuleCopyModal();
  });
  $("btn-rule-edit")?.addEventListener("click", startEditSelectedRule);
  $("btn-rule-delete")?.addEventListener("click", () => batchDeleteRules().catch((e) => alert(e.message)));
  $("btn-rule-remove")?.addEventListener("click", () => batchRemoveRulesFromPackage().catch((e) => alert(e.message)));
  $("btn-rule-move")?.addEventListener("click", openRuleMoveModal);
  $("btn-rule-packages-close")?.addEventListener("click", closeRulePackagesModal);
  $("rule-packages-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "rule-packages-modal") closeRulePackagesModal();
  });
  $("btn-rule-edit-save-cancel")?.addEventListener("click", () => closeRuleEditSaveModal("cancel"));
  $("btn-rule-edit-save-confirm")?.addEventListener("click", () => closeRuleEditSaveModal("confirm"));
  $("btn-rule-edit-save-as-copy")?.addEventListener("click", () => closeRuleEditSaveModal("save-as-copy"));
  $("rule-edit-save-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "rule-edit-save-modal") closeRuleEditSaveModal("cancel");
  });
  $("btn-rule-move-confirm")?.addEventListener("click", () => confirmRuleMove().catch((e) => alert(e.message)));
  $("btn-rule-move-cancel")?.addEventListener("click", closeRuleMoveModal);
  $("rule-move-keep-current")?.addEventListener("change", updateRuleMoveModalHint);
  $("rule-move-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "rule-move-modal") closeRuleMoveModal();
  });
  $("rule-list-filter-area")?.addEventListener("change", (e) => setRuleAreaFilter(e.target.value));
  $("rule-list-filter-target")?.addEventListener("change", (e) => {
    state.ruleTargetFilter = e.target.value || "";
    renderRules();
  });
  $("rule-list-filter-format")?.addEventListener("change", (e) => {
    setRuleListExtraFilters({ format: e.target.value });
  });
  $("rule-list-filter-enabled")?.addEventListener("change", (e) => {
    setRuleListExtraFilters({ enabled: e.target.value });
  });
  $("rule-list-filter-source")?.addEventListener("change", (e) => {
    setRuleListExtraFilters({ source: e.target.value });
  });
  $("rule-list-sort")?.addEventListener("change", (e) => {
    setRuleListExtraFilters({ sort: e.target.value });
  });

  $("rerun-rule-select-all")?.addEventListener("change", (e) => {
    setRuleCheckboxAll("rerun-rule-checkboxes", e.target.checked);
    syncRerunSelectedFromCheckboxes();
    syncRuleSelectAllCheckbox("rerun-rule-checkboxes", "rerun-rule-select-all");
    updateRerunRuleHint(state.currentJob);
  });
  $("rerun-rule-checkboxes")?.addEventListener("change", () => {
    syncRerunSelectedFromCheckboxes();
    syncRuleSelectAllCheckbox("rerun-rule-checkboxes", "rerun-rule-select-all");
    updateRerunRuleHint(state.currentJob);
  });
  $("btn-open-rerun")?.addEventListener("click", () => openRerunModal());
  $("btn-rerun-modal-close")?.addEventListener("click", closeRerunModal);
  $("btn-rerun-modal-cancel")?.addEventListener("click", closeRerunModal);
  $("report-rerun-modal")?.addEventListener("pointerdown", (e) => {
    e.currentTarget._overlayDown = e.target?.id === "report-rerun-modal";
  });
  $("report-rerun-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "report-rerun-modal" && e.currentTarget._overlayDown) closeRerunModal();
    e.currentTarget._overlayDown = false;
  });
  $("btn-rerun-audit")?.addEventListener("click", () => rerunAuditForCurrentJob().catch((e) => alert(e.message)));
  $("btn-export-report")?.addEventListener("click", () => exportCurrentReport().catch((e) => alert(e.message)));
  $("btn-add-positive")?.addEventListener("click", () => addExampleRow("positive"));
  $("btn-add-negative")?.addEventListener("click", () => addExampleRow("negative"));
  $("btn-add-reference")?.addEventListener("click", () => addExampleRow("reference"));

  $("rerun-filter-area")?.addEventListener("change", () => {
    syncRerunFilterUI();
    renderRerunRuleList(state.currentJob);
  });
  $("rerun-filter-target")?.addEventListener("change", () => renderRerunRuleList(state.currentJob));

  document.querySelectorAll("#parse-sub-tabs .sub-tab").forEach((btn) => {
    btn.addEventListener("click", () => drawParseBboxes());
  });

  setupStdSubTabs();
  setupStdArchivedSubTabs();
  $("std-upload-file")?.addEventListener("change", onStdUploadFileChange);
  $("btn-std-upload")?.addEventListener("click", () => uploadStandard().catch((e) => alert(e.message)));
  $("btn-std-resume-extract")?.addEventListener("click", () =>
    resumeStandard("extract").catch((e) => alert(e.message)),
  );
  $("btn-std-resume-slice")?.addEventListener("click", () =>
    resumeStandard("slice").catch((e) => alert(e.message)),
  );
  setupStdIngestModal();
  $("btn-std-slice-expand-all")?.addEventListener("click", () => setAllStdSliceCollapsed(false));
  $("btn-std-slice-collapse-all")?.addEventListener("click", () => setAllStdSliceCollapsed(true));
  window.addEventListener("resize", () => {
    refreshAllStdSourceHighlights();
  });
  $("std-draft-list")?.addEventListener("click", (e) => {
    const saveBtn = e.target.closest("[data-std-draft-save]");
    if (saveBtn) {
      saveStdDraft(saveBtn.dataset.stdDraftSave).catch((err) => alert(err.message));
      return;
    }
    const ingestBtn = e.target.closest("[data-std-draft-ingest]");
    if (ingestBtn) {
      openStdDraftIngest(ingestBtn.dataset.stdDraftIngest).catch((err) => alert(err.message));
      return;
    }
    const delBtn = e.target.closest("[data-std-draft-delete]");
    if (delBtn) deleteStdDraft(delBtn.dataset.stdDraftDelete).catch((err) => alert(err.message));
  });
  $("btn-std-publish")?.addEventListener("click", () => publishStdDrafts().catch((e) => alert(e.message)));
  $("std-draft-select-all")?.addEventListener("change", (e) => {
    const job = state.currentStandard;
    (job?.draft_rules || []).forEach((d) => {
      if (d.mapping_status === "published") return;
      if (e.target.checked) state.selectedDraftIds.add(d.draft_id);
      else state.selectedDraftIds.delete(d.draft_id);
    });
    renderStdDrafts(job || { draft_rules: [] });
  });

  try {
    const templateConfigReady = loadTemplateConfig().catch(console.error);
    const jobsReady = ensureJobsLoaded().catch(console.error);
    await loadMeta();
    await loadRuleEditorSchema();
    try {
      await window.initRuleEditorCore?.();
    } catch (e) {
      console.warn("[RuleEditorApi] 初始化失败:", e);
    }
    await loadRulePackages();
    syncRuleReviewAreaUI();
    await loadRules();
    await loadStandards().catch(console.error);
    await Promise.all([jobsReady, templateConfigReady]);
    window.TextRuleEditor?.loadTemplateConfig?.().catch((e) =>
      console.warn("[TextRuleEditor] schema/字段库预加载失败:", e),
    );
  } catch (e) {
    console.error(e);
    await ensureJobsLoaded().catch(console.error);
  }
});

window.state = state;
window.loadRules = loadRules;
window.renderRules = renderRules;
window.showConfirm = showConfirm;
window.dimensionTypeLabelById = dimensionTypeLabelById;
window.reviewAreaDisplayForRule = reviewAreaDisplayForRule;
window.schemaParamLabelZh = schemaParamLabelZh;

(function initParseAgentStandalonePage() {
  const agent = window.__PARSE_AGENT__;
  if (!agent?.jobId) return;
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => loadParseResult(agent.jobId));
  } else {
    loadParseResult(agent.jobId);
  }
})();
