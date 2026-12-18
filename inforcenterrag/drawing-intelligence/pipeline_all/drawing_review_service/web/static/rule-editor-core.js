/**
 * 规则编辑器核心（绘图区条件 + RuleEditorApi）。
 * 包在 IIFE 内，避免与 DI app.js 全局 const/let 冲突。
 * Rule editor core scoped IIFE
 */
(function (global) {
"use strict";
/**
 * 审图规则编辑器 Demo
 * 本地预览：在 demo 目录执行 python3 -m http.server <端口> 后浏览器访问
 */

let config = null;
const savedRules = [];

function newRuleId() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `rule_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
}

function setPersistStatus(text, kind = "") {
  const el = document.getElementById("rules-persist-status");
  if (!el) return;
  el.textContent = text;
  el.className = `persist-status${kind ? ` is-${kind}` : ""}`;
}

async function loadRulesFromServer() {
  try {
    const res = await fetch("/api/rules");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    savedRules.length = 0;
    (data.rules || []).forEach((rule) => savedRules.push(rule));
    renderOutput();
    renderSavedRulesList();
    const updated = data.meta?.updated_at;
    setPersistStatus(
      updated ? `已加载 ${savedRules.length} 条（${updated.slice(0, 19).replace("T", " ")}）` : `已加载 ${savedRules.length} 条`,
      "ok"
    );
  } catch (err) {
    setPersistStatus(`加载失败：${err.message}`, "error");
  }
}

async function persistRules() {
  try {
    const res = await fetch("/api/rules", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rules: savedRules }),
    });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error(errBody.error || `HTTP ${res.status}`);
    }
    const data = await res.json();
    savedRules.length = 0;
    (data.rules || []).forEach((rule) => savedRules.push(rule));
    renderOutput();
    renderSavedRulesList();
    const updated = data.meta?.updated_at;
    setPersistStatus(
      updated ? `已保存 ${savedRules.length} 条` : `已保存 ${savedRules.length} 条`,
      "ok"
    );
  } catch (err) {
    setPersistStatus(`保存失败：${err.message}`, "error");
    throw err;
  }
}

async function deleteSavedRule(ruleId) {
  try {
    const res = await fetch(`/api/rules/${encodeURIComponent(ruleId)}`, {
      method: "DELETE",
    });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error(errBody.error || `HTTP ${res.status}`);
    }
    const data = await res.json();
    savedRules.length = 0;
    (data.rules || []).forEach((rule) => savedRules.push(rule));
    renderOutput();
    renderSavedRulesList();
    setPersistStatus(`已删除，剩余 ${savedRules.filter((r) => !r.deleted_at).length} 条`, "ok");
  } catch (err) {
    setPersistStatus(`删除失败：${err.message}`, "error");
  }
}

let REVIEW_AREA_OPTIONS = [
  { value: "title_block", label: "标题栏", structured_entry: true },
  { value: "bom", label: "明细栏", structured_entry: true },
  { value: "revisions", label: "变更栏", structured_entry: true },
  {
    value: "technical_requirements",
    label: "技术要求",
    structured_entry: false,
    structured_entry_hint_zh: "技术要求规则建议使用自然语言录入；结构化编辑不可用。",
  },
  { value: "drawing_area", label: "绘图区", structured_entry: true },
];

const RULE_SOURCE_OPTIONS = [
  { value: "national_standard", label: "国家标准" },
  { value: "industry_standard", label: "行业标准" },
  { value: "enterprise_standard", label: "企业标准" },
  { value: "personal_experience", label: "个人经验" },
  { value: "standard_management", label: "标准管理" },
];

const SEVERITY_OPTIONS = [
  { value: "ERROR", label: "错误" },
  { value: "WARNING", label: "警告" },
  { value: "INFO", label: "建议" },
];

let REVIEW_AREA_LABELS = Object.fromEntries(
  REVIEW_AREA_OPTIONS.map((x) => [x.value, x.label])
);
const RULE_SOURCE_LABELS = Object.fromEntries(
  RULE_SOURCE_OPTIONS.map((x) => [x.value, x.label])
);
const SEVERITY_LABELS = Object.fromEntries(
  SEVERITY_OPTIONS.map((x) => [x.value, x.label])
);

function applyReviewAreaOptionsFromModel(model) {
  const items =
    model?.review_areas ||
    model?.enums?.review_area ||
    [];
  if (!Array.isArray(items) || !items.length) return;
  REVIEW_AREA_OPTIONS = items
    .filter((x) => x && x.id)
    .map((x) => ({
      value: String(x.id),
      label: String(x.label_zh || x.id),
      structured_entry: x.structured_entry !== false,
      structured_entry_hint_zh: String(x.structured_entry_hint_zh || "").trim(),
      area_group: x.area_group || "",
    }));
  REVIEW_AREA_LABELS = Object.fromEntries(
    REVIEW_AREA_OPTIONS.map((x) => [x.value, x.label])
  );
  window.__reviewAreaOptions = REVIEW_AREA_OPTIONS;
}

function getReviewAreaOption(areaId) {
  const id = String(areaId || "");
  return REVIEW_AREA_OPTIONS.find((x) => x.value === id) || null;
}

function supportsStructuredEntry(areaId) {
  const opt = getReviewAreaOption(areaId);
  if (!opt) return String(areaId || "") !== "technical_requirements";
  return opt.structured_entry !== false;
}

function structuredEntryHint(areaId) {
  const opt = getReviewAreaOption(areaId);
  return opt?.structured_entry_hint_zh || "";
}

async function loadRuleDataModel() {
  const res = await fetch("/api/rules/schema");
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || `规则数据模型加载失败（HTTP ${res.status}）`);
  }
  window.__ruleDataModel = data;
  applyReviewAreaOptionsFromModel(data);
  return data;
}

function ruleSourceLabel(source) {
  return RULE_SOURCE_LABELS[source] || source || "—";
}

function severityLabel(severity) {
  return SEVERITY_LABELS[severity] || severity || "—";
}

function dimensionTypeId(value) {
  if (!value) return "";
  if (typeof value === "string") return value;
  if (typeof value === "object" && value.id) return String(value.id);
  return "";
}

function dimensionTypeLabel(value) {
  const id = dimensionTypeId(value);
  if (!id) return "";
  return config?.dimensionTypes?.find((t) => t.id === id)?.label_zh || id;
}

function getDrawingCondition(rule) {
  if (!rule) return null;
  const conds = rule.payload?.conditions;
  if (Array.isArray(conds) && conds.length) {
    const c = conds[0];
    if (c?.condition_kind) return null;
    return c;
  }
  if (rule.dimensionType && rule.auditItem) return rule;
  return null;
}

function getTextCondition(rule) {
  if (window.TextRuleEditor?.getTextCondition) {
    return window.TextRuleEditor.getTextCondition(rule);
  }
  const conds = rule?.payload?.conditions;
  if (Array.isArray(conds) && conds[0]?.condition_kind) return conds[0];
  return null;
}

function ruleNaturalLanguage(rule) {
  if (rule.rule_category === "natural_language") {
    return rule.payload?.audit_prompt || rule.name || "";
  }
  const tc = getTextCondition(rule);
  if (tc?.natural_language) return tc.natural_language;
  if (tc && window.TextRuleEditor?.formatNaturalLanguage) {
    return window.TextRuleEditor.formatNaturalLanguage(rule.review_area, tc);
  }
  const c = getDrawingCondition(rule);
  if (!c) return "";
  if (c.natural_language) return c.natural_language;
  return formatRuleNaturalLanguage({
    ...c,
    review_area: rule.review_area,
    area: rule.review_area || rule.area,
  });
}

function renderSavedRulesList() {
  const list = document.getElementById("saved-rules-list");
  if (!list) return;
  list.innerHTML = "";
  const visible = savedRules.filter((r) => !r.deleted_at);
  if (visible.length === 0) {
    const empty = document.createElement("li");
    empty.className = "saved-rules-empty";
    empty.textContent = "暂无已保存规则";
    list.appendChild(empty);
    return;
  }
  visible.forEach((rule, index) => {
    const cond = getDrawingCondition(rule);
    const textCond = getTextCondition(rule);
    const li = document.createElement("li");
    li.className = "saved-rule-item";
    const title = document.createElement("div");
    title.className = "saved-rule-text";
    title.textContent = rule.name || ruleNaturalLanguage(rule) || `规则 ${index + 1}`;
    const meta = document.createElement("div");
    meta.className = "saved-rule-meta";
    const areaId = reviewAreaId(rule.review_area || rule.area);
    meta.textContent = [
      rule.rule_category === "structured" || rule.rule_category === "editor"
        ? "结构化"
        : rule.rule_category === "natural_language"
          ? "自然语言"
          : "",
      reviewAreaLabel(rule.review_area || rule.area),
      severityLabel(rule.severity),
      ruleSourceLabel(rule.rule_source),
      (rule.drawing_formats || []).join("/"),
      textCond?.existence_target
        ? `存在·${textCond.target_label || textCond.existence_target}`
        : textCond?.condition_kind
          ? `文本·${textCond.condition_kind}`
          : "",
      cond?.dimensionType ? dimensionTypeLabel(cond.dimensionType) : "",
      cond?.auditItem?.label_zh,
      textCond?.property,
    ]
      .filter(Boolean)
      .join(" · ");
    const sub = document.createElement("div");
    sub.className = "saved-rule-sub";
    const nl = ruleNaturalLanguage(rule);
    if (rule.name && nl && rule.name !== nl) {
      sub.textContent = nl;
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary btn-sm btn-delete-rule";
    btn.textContent = "删除";
    btn.addEventListener("click", () => {
      if (!rule.id) return;
      if (confirm("确定删除这条规则？")) deleteSavedRule(rule.id);
    });
    li.appendChild(title);
    if (meta.textContent) li.appendChild(meta);
    if (sub.textContent) li.appendChild(sub);
    li.appendChild(btn);
    list.appendChild(li);
  });
}

function initDrawingFormatTagSelect(root) {
  if (!root || root.dataset.initialized === "1") return;
  root.dataset.initialized = "1";

  const box = root.querySelector(".tag-select-box");
  const tagsEl = root.querySelector(".tag-select-tags");
  const menu = root.querySelector(".tag-select-menu");
  const placeholder = root.querySelector(".tag-select-placeholder");
  if (!box || !tagsEl || !menu) return;

  let selected = new Set(["PDF"]);

  function renderTags() {
    tagsEl.innerHTML = "";
    const has = selected.size > 0;
    placeholder?.classList.toggle("hidden", has);
    Array.from(selected).forEach((val) => {
      const chip = document.createElement("span");
      chip.className = "tag-select-chip";
      chip.innerHTML = `${val}<button type="button" class="tag-select-chip-remove" data-value="${val}" aria-label="移除 ${val}">×</button>`;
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
    if (selected.size === 0) selected.add("PDF");
    renderTags();
  };

  renderTags();
}

function readDrawingFormatsFromCard(card) {
  const root = card.querySelector(".rule-format-select");
  if (root?._getFormats) return root._getFormats();
  return ["PDF"];
}

function syncCardReviewAreaUI(card) {
  if (window.TextRuleEditor?.syncCardVisibility) {
    window.TextRuleEditor.syncCardVisibility(card);
  } else {
    const area = card.querySelector(".sel-review-area")?.value || "";
    const body = card.querySelector(".rule-drawing-body");
    const hint = card.querySelector(".rule-area-hint");
    const isDrawing = area === "drawing_area";
    const structuredOk = supportsStructuredEntry(area);
    if (body) body.classList.toggle("hidden", !isDrawing);
    if (hint) {
      const tip = !structuredOk ? structuredEntryHint(area) : "";
      hint.textContent = tip;
      hint.classList.toggle("hidden", !tip);
    }
  }

  syncTargetTypeField(card);

  const area = card.querySelector(".sel-review-area")?.value || "";
  const grainField = card.querySelector(".col-text-grain");
  const propField = card.querySelector(".col-text-property");
  const grainSel = card.querySelector(".sel-text-audit-grain");
  if (grainField) {
    const showGrain =
      card.dataset.entryMode !== "structured" &&
      (area === "title_block" || area === "bom" || area === "revisions" || area === "additional_block");
    grainField.classList.toggle("hidden", !showGrain);
  }
  const grain = grainSel?.value || "area";
  const showProp =
    card.dataset.entryMode !== "structured" &&
    (area === "title_block" || area === "additional_block") &&
    grain === "item";
  if (propField) {
    propField.classList.toggle("hidden", !showProp);
    if (showProp) {
      const sel = card.querySelector(".sel-text-property");
      const cur = sel?.dataset?.desiredProperty || sel?.value || "__all__";
      window.TextRuleEditor?.fillNlPropertySelect?.(sel, area, cur);
    } else {
      const sel = card.querySelector(".sel-text-property");
      if (sel?.dataset) delete sel.dataset.desiredProperty;
      const hint = propField?.querySelector(".nl-property-field-hint");
      if (hint) {
        hint.textContent = "";
        hint.classList.add("hidden");
        hint.classList.remove("fail-text");
      }
    }
  }
  if (grainSel && !grainSel._nlGrainWired) {
    grainSel._nlGrainWired = true;
    grainSel.addEventListener("change", () => syncCardReviewAreaUI(card));
  }
  const entryMode = card.dataset.entryMode || "nl";
  if (entryMode === "structured" && !supportsStructuredEntry(area)) {
    const hint = card.querySelector(".rule-area-hint");
    const tip =
      structuredEntryHint(area) ||
      "当前审查区域暂不支持直接结构化录入，请改用「自然语言规则」入口。";
    if (hint) {
      hint.textContent = tip;
      hint.classList.remove("hidden");
    }
  }
  window.NlRuleEntry?.onReviewAreaChanged?.(card);
}

function getAllDimensionTypes() {
  return (config?.dimensionTypes || []).filter((t) => t.id !== "unclassified");
}

function getEditableDimensionTypes() {
  return (config?.dimensionTypes || []).filter(
    (t) => t.rule_editor_supported !== false && (t.parameters || []).length > 0
  );
}

/** 元信息「目标类型」：自然语言规则展示全部尺寸类型，结构化规则仅可编辑类型。 */
function getTargetTypeOptions(card) {
  const entryMode = card?.dataset?.entryMode || "structured";
  return entryMode === "nl" ? getAllDimensionTypes() : getEditableDimensionTypes();
}

function populateTargetTypeSelect(sel, selected = "", card = null) {
  if (!sel) return;
  const prev = selected || sel.value || "";
  sel.innerHTML = "";
  sel.appendChild(new Option("请选择", ""));
  getTargetTypeOptions(card).forEach((t) => {
    sel.appendChild(new Option(t.label_zh, t.id));
  });
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  } else {
    sel.value = "";
  }
}

function populateDimensionTypeSelect(sel, selected = "") {
  if (!sel) return;
  const prev = selected || "";
  sel.innerHTML = "";
  sel.appendChild(new Option("请选择", ""));
  getEditableDimensionTypes().forEach((t) => {
    sel.appendChild(new Option(t.label_zh, t.id));
  });
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  } else {
    sel.value = "";
  }
}

function syncTargetTypeField(card) {
  const area = card.querySelector(".sel-review-area")?.value || "";
  const isDrawing = area === "drawing_area";
  const wrap = card.querySelector(".col-target-type");
  const sel = card.querySelector(".sel-target-type");
  const selDim = card.querySelector(".sel-dimension");
  const metaGrid = card.querySelector(".rule-meta-grid");
  const dimCol = card.querySelector(".rule-drawing-body .col-category");
  wrap?.classList.toggle("hidden", !isDrawing);
  metaGrid?.classList.toggle("has-target-type", isDrawing);
  // 元信息「目标类型」与条件行「目标类别」同源，绘图区只保留元信息下拉
  dimCol?.classList.toggle("hidden", isDrawing);
  card.querySelector(".rule-row")?.classList.toggle("hide-category", isDrawing);
  if (!isDrawing) {
    if (sel) sel.value = "";
    if (selDim) selDim.value = "";
    syncNlSubtypeField(card, "");
    return;
  }
  // 进入绘图区时保持「请选择」，不默认选中第一项（如形位公差）
  populateTargetTypeSelect(sel, sel?.value || "", card);
  populateDimensionTypeSelect(selDim, sel?.value || "");
  syncNlSubtypeField(card);
  if (!sel?.value) {
    resetConditionFields(card, "请先选择目标类型", "请先选择条件");
  }
}

function syncDimensionFromTargetType(card) {
  const targetId = card.querySelector(".sel-target-type")?.value || "";
  const selDim = card.querySelector(".sel-dimension");
  if (!selDim) return;
  if (!targetId) {
    if (selDim.value) {
      selDim.value = "";
      resetConditionFields(card, "请先选择目标类型", "请先选择条件");
    }
    return;
  }
  if (![...selDim.options].some((o) => o.value === targetId)) {
    populateDimensionTypeSelect(selDim, "");
  }
  if (![...selDim.options].some((o) => o.value === targetId)) return;
  if (selDim.value === targetId) return;
  selDim.value = targetId;
  selDim.dispatchEvent(new Event("change"));
}

function syncTargetTypeFromDimension(card) {
  const dimId = card.querySelector(".sel-dimension")?.value || "";
  const selTarget = card.querySelector(".sel-target-type");
  if (!selTarget || !dimId) return;
  if (selTarget.value === dimId) return;
  if (![...selTarget.options].some((o) => o.value === dimId)) return;
  selTarget.value = dimId;
}

function populateReviewAreaSelect(sel, selected = "") {
  sel.innerHTML = "";
  sel.appendChild(new Option("请选择", ""));
  REVIEW_AREA_OPTIONS.forEach((a) =>
    sel.appendChild(new Option(a.label, a.value))
  );
  sel.value = selected || "";
}

function populateRuleSourceSelect(sel, selected = "industry_standard") {
  sel.innerHTML = "";
  sel.appendChild(new Option("请选择", ""));
  RULE_SOURCE_OPTIONS.forEach((o) => sel.appendChild(new Option(o.label, o.value)));
  sel.value = selected;
}

function populateSeveritySelect(sel, selected = "WARNING") {
  sel.innerHTML = "";
  sel.appendChild(new Option("请选择", ""));
  SEVERITY_OPTIONS.forEach((o) => sel.appendChild(new Option(o.label, o.value)));
  sel.value = selected;
}

function reviewAreaId(value) {
  if (typeof value === "string") return value;
  if (value && typeof value === "object") return value.id || "";
  return "";
}

function reviewAreaLabel(value) {
  const id = reviewAreaId(value);
  return REVIEW_AREA_LABELS[id] || (typeof value === "object" ? value?.label_zh : "") || id;
}

function readRuleMetaFromCard(card) {
  const areaId = card.querySelector(".sel-review-area")?.value || "";
  const grainRaw = card.querySelector(".sel-text-audit-grain")?.value || "area";
  const text_audit_grain =
    areaId === "title_block" || areaId === "bom" || areaId === "revisions" || areaId === "additional_block"
      ? (grainRaw === "item" ? "item" : "area")
      : "area";
  let property = "";
  if ((areaId === "title_block" || areaId === "additional_block") && text_audit_grain === "item") {
    property = card.querySelector(".sel-text-property")?.value || "__all__";
  }
  return {
    name: card.querySelector(".inp-rule-name")?.value.trim() || "",
    review_area: areaId,
    dimension_type: card.querySelector(".sel-target-type")?.value || "",
    annotation_type: readAnnotationTypeFromCard(card),
    drawing_formats: readDrawingFormatsFromCard(card),
    rule_source: card.querySelector(".sel-rule-source")?.value || "",
    severity: card.querySelector(".sel-rule-severity")?.value || "",
    text_audit_grain,
    property,
  };
}

function resolveRuleName(rawName, naturalLanguage) {
  const trimmed = String(rawName || "").trim();
  if (trimmed) return trimmed;
  const nl = String(naturalLanguage || "").trim();
  return nl || "未命名规则";
}

function validateRuleMeta(card) {
  const meta = readRuleMetaFromCard(card);
  if (!meta.review_area) {
    alert("请选择审查图纸区域");
    return false;
  }
  if (meta.review_area === "drawing_area" && !meta.dimension_type) {
    alert("请选择目标类型");
    return false;
  }
  if (!meta.drawing_formats.length) {
    alert("请至少选择一种适用图纸格式");
    return false;
  }
  if (!meta.severity) {
    alert("请选择严重度");
    return false;
  }
  return true;
}

function buildFormatTagSelectHtml() {
  const options = ["PDF", "DWG", "Prt"]
    .map(
      (v) =>
        `<button type="button" class="tag-select-option" data-value="${v}">${v}</button>`
    )
    .join("");
  return `
    <div class="tag-select rule-format-select">
      <div class="tag-select-box" tabindex="0" role="combobox" aria-expanded="false">
        <div class="tag-select-tags"></div>
        <span class="tag-select-placeholder">点击选择格式</span>
        <span class="tag-select-caret" aria-hidden="true">▾</span>
      </div>
      <div class="tag-select-menu hidden" role="listbox">${options}</div>
    </div>`;
}

const FALLBACK_OPERATORS = [
  { id: "eq", label_zh: "等于", applicable_types: ["number", "integer", "float", "enum", "text"] },
  { id: "ne", label_zh: "不等于", applicable_types: ["number", "integer", "float", "enum", "text"] },
  { id: "contains", label_zh: "包含", applicable_types: ["enum", "text"] },
  { id: "not_contains", label_zh: "不包含", applicable_types: ["enum", "text"] },
  { id: "empty", label_zh: "为空", applicable_types: ["number", "integer", "float", "enum", "text"] },
  { id: "not_empty", label_zh: "不为空", applicable_types: ["number", "integer", "float", "enum", "text"] },
  { id: "gt", label_zh: "大于", applicable_types: ["number", "integer", "float"] },
  { id: "gte", label_zh: "大于或等于", applicable_types: ["number", "integer", "float"] },
  { id: "lt", label_zh: "小于", applicable_types: ["number", "integer", "float"] },
  { id: "lte", label_zh: "小于或等于", applicable_types: ["number", "integer", "float"] },
];

const NUMERIC_TYPES = new Set(["number", "integer", "float"]);

function isNumericType(type) {
  return NUMERIC_TYPES.has(type);
}

function getParameterTypeDef(type) {
  return config?.ruleEditor?.parameterTypes?.[type] || {};
}

/** 合并参数上的约束与类型默认值 */
function getValueConstraints(param) {
  const typeDef = getParameterTypeDef(param.type);
  const allowNegative =
    param.allow_negative ?? typeDef.default_allow_negative ?? false;
  let min = param.min;
  if (min === undefined && !allowNegative) min = 0;
  const step = param.step ?? typeDef.default_step ?? (param.type === "integer" ? 1 : "any");
  return { type: param.type, allowNegative, min, max: param.max, step };
}

function operatorAppliesToType(op, paramType) {
  const types = op.applicable_types || op.types || [];
  if (types.includes(paramType)) return true;
  if (isNumericType(paramType) && types.includes("number")) return true;
  return false;
}

function getOperatorsForType(paramType) {
  if (!paramType) return [];
  return getOperatorDefs().filter((op) => operatorAppliesToType(op, paramType));
}

function getValueWidgetType(paramType) {
  if (paramType === "enum") return "enum";
  if (paramType === "integer") return "integer";
  if (paramType === "float" || paramType === "number") return "float";
  return "text";
}

function createNumericInput(param) {
  const c = getValueConstraints(param);
  const inp = document.createElement("input");
  inp.type = "number";
  inp.className = "inp-value control";
  inp.inputMode = c.type === "integer" ? "numeric" : "decimal";

  if (c.type === "integer") {
    inp.step = String(c.step ?? 1);
    inp.placeholder = c.allowNegative ? "请输入整数" : "请输入非负整数";
  } else {
    inp.step = c.step === "any" ? "any" : String(c.step ?? "any");
    inp.placeholder = c.allowNegative ? "请输入数值" : "请输入非负数值";
  }

  if (c.min !== undefined && c.min !== null) inp.min = String(c.min);
  if (c.max !== undefined && c.max !== null) inp.max = String(c.max);
  if (!c.allowNegative && (c.min === undefined || c.min === null)) inp.min = "0";

  inp.dataset.valueType = c.type;
  return inp;
}

function parseNumericValue(raw, param) {
  const c = getValueConstraints(param);
  const s = String(raw ?? "").trim();
  if (s === "") return { ok: false, message: "请输入条件值" };

  const num = c.type === "integer" ? Number.parseInt(s, 10) : Number.parseFloat(s);
  if (Number.isNaN(num)) {
    return { ok: false, message: c.type === "integer" ? "请输入有效整数" : "请输入有效数值" };
  }

  if (c.type === "integer" && !Number.isInteger(Number(s)) && !/^-?\d+$/.test(s)) {
    return { ok: false, message: "请输入整数，不能含小数" };
  }

  if (!c.allowNegative && num < 0) {
    return { ok: false, message: "该参数不允许负数" };
  }

  if (c.min !== undefined && c.min !== null && num < c.min) {
    return { ok: false, message: `数值不能小于 ${c.min}` };
  }

  if (c.max !== undefined && c.max !== null && num > c.max) {
    return { ok: false, message: `数值不能大于 ${c.max}` };
  }

  return { ok: true, value: c.type === "integer" ? num : num };
}

function getOperatorDefs() {
  return config?.ruleEditor?.operators?.length
    ? config.ruleEditor.operators
    : FALLBACK_OPERATORS;
}

async function loadConfig() {
  const res = await fetch("/api/rule-editor/schema");
  if (!res.ok) throw new Error("无法加载审核参数 schema");
  const data = await res.json();
  if (data.ok === false) throw new Error(data.error || "无法加载审核参数 schema");
  config = data;
  window.__ruleEditorConfig = config;
}

function tryBuildStructuredPayload(card) {
  const meta = readRuleMetaFromCard(card);
  if (!meta.review_area) return null;
  if (!supportsStructuredEntry(meta.review_area)) return null;

  if (window.TextRuleEditor?.isTextReviewArea(meta.review_area)) {
    return window.TextRuleEditor.buildPayload(card, meta);
  }
  return buildRulePayload(card);
}

function findEnumValueParamByLabel(dimensionTypeId, hint) {
  const normalized = String(hint || "").replace(/\s/g, "");
  if (!normalized) return null;
  return (
    getLevel1Parameters(dimensionTypeId).find((p) => {
      if (p.kind !== "enum_value") return false;
      const label = String(p.label_zh || "").replace(/\s/g, "");
      return label === normalized || label.includes(normalized) || normalized.includes(label);
    }) || null
  );
}

function findSubtypeEnumField(dimId) {
  const params = getLevel1Parameters(dimId);
  const enumValues = params.filter((p) => p.kind === "enum_value");
  const parentIds = new Set(enumValues.map((p) => p.parentField).filter(Boolean));
  return params.find((p) => p.kind === "field" && p.type === "enum" && parentIds.has(p.id)) || null;
}

/** 某尺寸类型下的子类型入口（schema 中 kind=enum_value）。 */
function getSubtypeEnumValues(dimId) {
  if (!dimId) return [];
  return getLevel1Parameters(dimId).filter((p) => p.kind === "enum_value");
}

function dimensionHasSubtypes(dimId) {
  return getSubtypeEnumValues(dimId).length > 0;
}

/**
 * 填充自然语言规则「子类型」下拉。
 * option.value = enum_value.value（如 straightness）；可空表示不限子类型。
 */
function populateSubtypeSelect(sel, dimId, selectedValue = "") {
  if (!sel) return;
  const enumValues = getSubtypeEnumValues(dimId);
  const prev = selectedValue !== undefined && selectedValue !== null ? String(selectedValue) : sel.value || "";
  sel.innerHTML = "";
  sel.appendChild(new Option("不限（全部子类型）", ""));
  enumValues.forEach((p) => {
    const opt = new Option(p.label_zh || p.value || p.id, p.value || "");
    opt.dataset.paramId = p.id || "";
    opt.dataset.parentField = p.parentField || "";
    sel.appendChild(opt);
  });
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  } else {
    sel.value = "";
  }
}

/**
 * 自然语言录入：仅当目标类型在 schema 中有子类型时显示下拉；否则隐藏并清空。
 * 结构化录入始终隐藏（结构化用条件行里的「参数说明」选子类型）。
 */
function syncNlSubtypeField(card, selectedValue) {
  if (!card) return;
  const wrap = card.querySelector(".col-annotation-subtype");
  const sel = card.querySelector(".sel-annotation-subtype");
  const labelEl = wrap?.querySelector(".field-label");
  const isNl = (card.dataset.entryMode || "nl") === "nl";
  const area = card.querySelector(".sel-review-area")?.value || "";
  const dimId = card.querySelector(".sel-target-type")?.value || "";
  const show = isNl && area === "drawing_area" && dimensionHasSubtypes(dimId);
  wrap?.classList.toggle("hidden", !show);
  card.querySelector(".rule-meta-grid")?.classList.toggle("has-annotation-subtype", show);
  if (!show) {
    if (sel) sel.value = "";
    return;
  }
  const groupLabel = getEnumValueGroupLabel(dimId, getSubtypeEnumValues(dimId));
  if (labelEl) {
    labelEl.innerHTML = `${groupLabel || "子类型"} <span class="muted sm">（可选）</span>`;
  }
  populateSubtypeSelect(sel, dimId, selectedValue !== undefined ? selectedValue : sel?.value || "");
}

/** 读取 NL 子类型选择；未选返回 null。形状与结构化 annotationType 对齐。 */
function readAnnotationTypeFromCard(card) {
  const sel = card?.querySelector(".sel-annotation-subtype");
  if (!sel || sel.classList.contains("hidden")) return null;
  const wrap = card.querySelector(".col-annotation-subtype");
  if (wrap?.classList.contains("hidden")) return null;
  const value = String(sel.value || "").trim();
  if (!value) return null;
  const opt = sel.selectedOptions?.[0];
  const dimId = card.querySelector(".sel-target-type")?.value || "";
  const param =
    getSubtypeEnumValues(dimId).find((p) => String(p.value || "") === value) || null;
  return {
    id: param?.id || opt?.dataset?.paramId || "",
    label_zh: param?.label_zh || opt?.textContent || value,
    value,
    parentField: param?.parentField || opt?.dataset?.parentField || "",
  };
}

function applyDrawingPreflightHints(card, preflight) {
  if (!preflight?.dimension_type_id) return;
  const condition = {
    schema_version: 1,
    dimensionType: preflight.dimension_type_id,
  };
  if (preflight.parse_mode === "subtype_enum" && preflight.subtype_value_hint) {
    const subtypeField = findSubtypeEnumField(preflight.dimension_type_id);
    if (subtypeField) {
      condition.auditItem = {
        id: subtypeField.id,
        label_zh: subtypeField.label_zh,
        kind: subtypeField.kind,
        type: subtypeField.type,
      };
      const hint = String(preflight.subtype_value_hint || "").replace(/\s/g, "");
      const opt = (subtypeField.options || []).find((o) => {
        const label = String(o.label_zh || "").replace(/\s/g, "");
        return label === hint || label.includes(hint) || hint.includes(label);
      });
      if (opt) {
        condition.value = [opt.value];
        condition.operator = { id: "contains", label_zh: "包含" };
      }
    }
  } else {
    const enumParam = findEnumValueParamByLabel(
      preflight.dimension_type_id,
      preflight.enum_context_hint
    );
    if (enumParam) {
      condition.annotationType = {
        id: enumParam.id,
        label_zh: enumParam.label_zh,
        value: enumParam.value,
      };
    }
  }
  applyDrawingCondition(card, condition, true);
}

function applyDrawingCondition(card, condition, partial = false) {
  const dimId = dimensionTypeId(condition?.dimensionType);
  if (!dimId) return;

  const selDim = card.querySelector(".sel-dimension");
  const selParam = card.querySelector(".sel-param");
  const selLevel2 = card.querySelector(".sel-level2");
  const opSel = card.querySelector(".sel-operator");
  if (!selDim) return;

  if (![...selDim.options].some((o) => o.value === dimId)) {
    populateDimensionTypeSelect(selDim, dimId);
  }
  selDim.value = dimId;
  selDim.dispatchEvent(new Event("change"));

  if (condition.annotationType?.id) {
    selParam.value = condition.annotationType.id;
  } else if (condition.auditItem?.id) {
    const params = getLevel1Parameters(dimId);
    const direct = params.find((p) => p.id === condition.auditItem.id);
    if (direct) selParam.value = direct.id;
    else {
      const enumParent = params.find(
        (p) => p.kind === "enum_value" && (p.children || []).some((c) => c.id === condition.auditItem.id)
      );
      if (enumParent) selParam.value = enumParent.id;
    }
  }
  selParam.dispatchEvent(new Event("change"));

  if (condition.annotationType && condition.auditItem?.id) {
    selLevel2.value = condition.auditItem.id;
    selLevel2.dispatchEvent(new Event("change"));
  }

  if (condition.operator?.id) {
    fillOperatorSelect(opSel, getActiveAuditParam(card)?.type, condition.operator.id);
    opSel.dispatchEvent(new Event("change"));
  }

  if (condition.value !== undefined && condition.value !== null && !isNoValueOperator(condition.operator?.id)) {
    const activeParam = getActiveAuditParam(card);
    const widgetType = getValueWidgetType(activeParam?.type);
    if (widgetType === "enum") {
      const picker = card.querySelector(".enum-picker");
      picker?.setValues?.(condition.value);
    } else {
      const inp = card.querySelector(".inp-value");
      if (inp) inp.value = Array.isArray(condition.value) ? condition.value.join("、") : condition.value;
    }
  }

  card.classList.toggle("is-partial-fill", partial);
}

function getLevel1Parameters(dimensionTypeId) {
  const dt = config.dimensionTypes.find((t) => t.id === dimensionTypeId);
  if (!dt) return [];
  return (dt.parameters || []).filter((p) => p.level === 1);
}

function isNoValueOperator(opId) {
  return opId === "empty" || opId === "not_empty";
}

function renderOutput() {
  const pre = document.getElementById("output-json");
  if (pre) pre.textContent = JSON.stringify(savedRules, null, 2);
  renderSavedRulesList();
}

function setSelectPlaceholder(sel, placeholder, disabled = true) {
  sel.innerHTML = "";
  sel.appendChild(new Option(placeholder, ""));
  sel.disabled = disabled;
  sel.value = "";
}

function setValuePlaceholder(container, placeholder) {
  container.innerHTML = "";
  const inp = document.createElement("input");
  inp.type = "text";
  inp.className = "control is-placeholder";
  inp.placeholder = placeholder;
  inp.disabled = true;
  container.appendChild(inp);
}

function getActiveAuditParam(card) {
  const dimId = card.querySelector(".sel-dimension").value;
  const paramId = card.querySelector(".sel-param").value;
  const param = getLevel1Parameters(dimId).find((p) => p.id === paramId);
  if (!param) return null;

  if (param.kind === "enum_value") {
    const childId = card.querySelector(".sel-level2")?.value;
    if (!childId) return null;
    return (param.children || []).find((c) => c.id === childId) || null;
  }

  if (param.kind === "field") return param;
  return null;
}

/** 枚举多选：已选 chip（× 移除）+ 下拉待选（+ 添加） */
function createEnumPicker(options, selectedValues = []) {
  const selected = new Set(selectedValues);
  const root = document.createElement("div");
  root.className = "enum-picker";

  const trigger = document.createElement("div");
  trigger.className = "enum-picker-trigger";
  trigger.setAttribute("role", "combobox");
  trigger.setAttribute("aria-expanded", "false");

  const chipsEl = document.createElement("div");
  chipsEl.className = "enum-picker-chips";

  const chevron = document.createElement("div");
  chevron.className = "enum-picker-chevron";
  chevron.textContent = "▼";

  const panel = document.createElement("div");
  panel.className = "enum-picker-panel hidden";

  function getSelectedList() {
    return options.filter((o) => selected.has(o.value));
  }

  function renderChips() {
    chipsEl.innerHTML = "";
    const list = getSelectedList();
    if (list.length === 0) {
      const ph = document.createElement("span");
      ph.className = "enum-picker-placeholder";
      ph.textContent = "点击选择";
      chipsEl.appendChild(ph);
    } else {
      list.forEach((opt) => {
        const chip = document.createElement("span");
        chip.className = "enum-chip";
        const text = document.createElement("span");
        text.className = "enum-chip-text";
        text.textContent = opt.label_zh;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "enum-chip-remove";
        btn.title = "移除";
        btn.textContent = "×";
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          selected.delete(opt.value);
          renderChips();
          renderPanel();
        });
        chip.appendChild(text);
        chip.appendChild(btn);
        chipsEl.appendChild(chip);
      });
    }
  }

  function renderPanel() {
    panel.innerHTML = "";
    const available = options.filter((o) => !selected.has(o.value));
    if (available.length === 0) {
      const empty = document.createElement("div");
      empty.className = "enum-picker-empty";
      empty.textContent = selected.size === 0 ? "无可选项" : "已全部添加";
      panel.appendChild(empty);
      return;
    }
    available.forEach((opt) => {
      const row = document.createElement("div");
      row.className = "enum-picker-option";
      const label = document.createElement("span");
      label.className = "enum-picker-option-label";
      label.textContent = opt.label_zh;
      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "enum-picker-add-btn";
      addBtn.title = "添加";
      addBtn.textContent = "+";
      addBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        selected.add(opt.value);
        renderChips();
        renderPanel();
      });
      row.appendChild(label);
      row.appendChild(addBtn);
      panel.appendChild(row);
    });
  }

  function closePanel() {
    root.classList.remove("open");
    panel.classList.add("hidden");
    trigger.setAttribute("aria-expanded", "false");
  }

  function openPanel() {
    root.classList.add("open");
    panel.classList.remove("hidden");
    trigger.setAttribute("aria-expanded", "true");
    renderPanel();
  }

  trigger.addEventListener("click", (e) => {
    e.stopPropagation();
    if (panel.classList.contains("hidden")) openPanel();
    else closePanel();
  });

  document.addEventListener("click", (e) => {
    if (!root.contains(e.target)) closePanel();
  });

  trigger.appendChild(chipsEl);
  trigger.appendChild(chevron);
  root.appendChild(trigger);
  root.appendChild(panel);
  renderChips();

  root.getValues = () => [...selected];
  root.getLabels = () => getSelectedList().map((o) => o.label_zh);
  root.setValues = (values) => {
    selected.clear();
    (Array.isArray(values) ? values : [values])
      .filter((v) => v !== undefined && v !== null && v !== "")
      .forEach((v) => {
        const hit = options.find((o) => o.value === v || o.label_zh === v);
        if (hit) selected.add(hit.value);
      });
    renderChips();
    renderPanel();
  };

  return root;
}

function getEnumOptionsForParam(dimId, param, activeParam) {
  if (param?.kind === "field" && param.type === "enum") {
    return param.options || [];
  }
  const parent = config.dimensionTypes
    .find((t) => t.id === dimId)
    ?.parameters?.find((p) => p.id === param?.parentField);
  return parent?.options || activeParam?.options || [];
}

function formatRuleValueText(payload) {
  const opId = payload.operator?.id;
  if (isNoValueOperator(opId)) return "";

  if (payload.auditItem?.type === "enum") {
    const labels = payload.valueLabels || payload.value || [];
    return Array.isArray(labels) ? labels.join("、") : String(labels);
  }

  return String(payload.value ?? "");
}

function formatConditionClause(itemLabel, opId, opLabel, valueText) {
  if (!itemLabel) return "";
  if (isNoValueOperator(opId)) return `${itemLabel} ${opLabel}`.trim();
  if (opLabel && valueText) return `${itemLabel} ${opLabel} ${valueText}`.trim();
  return itemLabel;
}

/** 将规则拼接为自然语言 */
function formatRuleNaturalLanguage(data) {
  const area = reviewAreaLabel(data.review_area || data.area);
  const dimType = dimensionTypeLabel(data.dimensionType);
  const scope = area && dimType ? `${area}的${dimType}` : area || dimType;

  const clause = formatConditionClause(
    data.auditItem?.label_zh,
    data.operator?.id,
    data.operator?.label_zh || "",
    formatRuleValueText(data)
  );

  if (data.annotationType?.label_zh) {
    return `${scope}，标注类型为${data.annotationType.label_zh}时，${clause}`;
  }

  return `${scope}，${clause}`;
}

function buildRulePayload(card) {
  const meta = readRuleMetaFromCard(card);
  const areaId = meta.review_area;
  if (!areaId) return null;

  const dimId = card.querySelector(".sel-dimension").value;
  const paramId = card.querySelector(".sel-param").value;
  const suggestion =
    window.NlRuleEntry?.getModificationSuggestion?.(card) ||
    card.querySelector(".txt-suggestion")?.value.trim() ||
    "";

  const dt = config.dimensionTypes.find((t) => t.id === dimId);
  const param = getLevel1Parameters(dimId).find((p) => p.id === paramId);
  const activeParam = getActiveAuditParam(card);
  if (!dt || !param || !activeParam) return null;

  const condition = {
    schema_version: 1,
    dimensionType: dimId,
  };

  if (param.kind === "enum_value") {
    condition.annotationType = { id: param.id, label_zh: param.label_zh, value: param.value };
    condition.auditItem = {
      id: activeParam.id,
      label_zh: activeParam.label_zh,
      kind: activeParam.kind,
      level: activeParam.level,
      type: activeParam.type,
    };
  } else {
    condition.auditItem = {
      id: param.id,
      label_zh: param.label_zh,
      kind: param.kind,
      level: param.level,
      type: param.type,
    };
  }

  const opId = card.querySelector(".sel-operator")?.value;
  if (!opId) return null;
  const op = getOperatorDefs().find((o) => o.id === opId);
  condition.operator = { id: opId, label_zh: op?.label_zh };

  if (!isNoValueOperator(opId)) {
    if (activeParam.type === "enum") {
      const picker = card.querySelector(".enum-picker");
      const values = picker?.getValues?.() || [];
      if (values.length === 0) return null;
      condition.value = values;
      condition.valueLabels = picker.getLabels();
    } else if (isNumericType(activeParam.type)) {
      const raw = card.querySelector(".inp-value")?.value;
      const parsed = parseNumericValue(raw, activeParam);
      if (!parsed.ok) return null;
      condition.value = parsed.value;
      condition.valueConstraints = getValueConstraints(activeParam);
    } else {
      const v = card.querySelector(".inp-value")?.value?.trim();
      if (!v) return null;
      condition.value = v;
    }
  }

  condition.natural_language = formatRuleNaturalLanguage({
    ...condition,
    review_area: areaId,
  });

  return {
    rule_category: "structured",
    name: resolveRuleName(meta.name, condition.natural_language),
    review_area: areaId,
    drawing_formats: meta.drawing_formats,
    rule_source: meta.rule_source,
    severity: meta.severity,
    text_audit_grain: meta.text_audit_grain || "area",
    modification_suggestion: suggestion,
    enabled: true,
    payload: {
      conditions: [condition],
    },
  };
}

function resetConditionFields(card, opPlaceholder, valPlaceholder) {
  const opSel = card.querySelector(".sel-operator");
  card.dataset.auditContextKey = "";
  card.dataset.valueWidgetType = "";
  setSelectPlaceholder(opSel, opPlaceholder, true);
  setValuePlaceholder(card.querySelector(".value-container"), valPlaceholder);
}

function fillOperatorSelect(opSel, paramType, keepOpId = "") {
  const ops = getOperatorsForType(paramType);
  opSel.innerHTML = "";
  opSel.appendChild(new Option("选择条件", ""));
  ops.forEach((op) => opSel.appendChild(new Option(op.label_zh, op.id)));
  opSel.disabled = ops.length === 0;
  if (keepOpId && ops.some((o) => o.id === keepOpId)) {
    opSel.value = keepOpId;
  } else {
    opSel.value = "";
  }
  return ops;
}

function updateParamUI(card) {
  const dimId = card.querySelector(".sel-dimension").value;
  const paramId = card.querySelector(".sel-param").value;
  const param = getLevel1Parameters(dimId).find((p) => p.id === paramId);

  const row = card.querySelector(".rule-row");
  const typeLabel = card.querySelector(".label-param");
  const l2Sel = card.querySelector(".sel-level2");

  if (!param) {
    row.classList.remove("mode-hierarchical");
    typeLabel.textContent = "参数说明";
    setSelectPlaceholder(l2Sel, "选择审核项", true);
    resetConditionFields(card, "请先选择参数", "请先选择条件");
    return;
  }

  if (param.kind === "enum_value") {
    // 指定子类型：显示二级「审核项」列
    row.classList.add("mode-hierarchical");
    const enumValues = getLevel1Parameters(dimId).filter((p) => p.kind === "enum_value");
    typeLabel.textContent = getEnumValueGroupLabel(dimId, enumValues);

    const prevL2 = l2Sel.value;
    l2Sel.innerHTML = "";
    const children = param.children || [];
    if (children.length === 0) {
      setSelectPlaceholder(l2Sel, "该类型下无审核项", true);
    } else {
      l2Sel.disabled = false;
      l2Sel.appendChild(new Option("选择审核项", ""));
      children.forEach((c) => l2Sel.appendChild(new Option(c.label_zh, c.id)));
      if (children.some((c) => c.id === prevL2)) l2Sel.value = prevL2;
    }
    updateConditionUI(card);
    return;
  }

  // 一级审核项：不显示二级列，直接配置条件
  row.classList.remove("mode-hierarchical");
  typeLabel.textContent = "审核项";
  l2Sel.value = "";
  l2Sel.innerHTML = "";
  updateConditionUI(card);
}

function updateConditionUI(card) {
  const activeParam = getActiveAuditParam(card);
  const opSel = card.querySelector(".sel-operator");
  const valueContainer = card.querySelector(".value-container");
  const paramId = card.querySelector(".sel-param").value;
  const param = getLevel1Parameters(card.querySelector(".sel-dimension").value).find(
    (p) => p.id === paramId
  );

  if (!param) {
    resetConditionFields(card, "请先选择参数", "请先选择条件");
    return;
  }

  if (param.kind === "enum_value" && !card.querySelector(".sel-level2").value) {
    resetConditionFields(card, "请先选择审核项", "请先选择条件");
    return;
  }

  if (!activeParam || activeParam.kind !== "field" || !activeParam.type) {
    resetConditionFields(card, "—", "—");
    return;
  }

  const constraints = getValueConstraints(activeParam);
  const contextKey = `${activeParam.id}:${activeParam.type}:${constraints.allowNegative}:${constraints.min ?? ""}`;
  const contextChanged = card.dataset.auditContextKey !== contextKey;
  card.dataset.auditContextKey = contextKey;

  const keepOp = contextChanged ? "" : opSel.value;
  fillOperatorSelect(opSel, activeParam.type, keepOp);

  if (!opSel.value) {
    card.dataset.valueWidgetType = "";
    setValuePlaceholder(valueContainer, "请先选择条件");
    return;
  }

  updateValueUI(card, true);
}

function updateValueUI(card, forceRebuild = false) {
  const activeParam = getActiveAuditParam(card);
  const opId = card.querySelector(".sel-operator")?.value;
  const valueContainer = card.querySelector(".value-container");

  if (!activeParam || !opId) {
    card.dataset.valueWidgetType = "";
    setValuePlaceholder(valueContainer, "请先选择条件");
    return;
  }

  if (isNoValueOperator(opId)) {
    card.dataset.valueWidgetType = "none";
    setValuePlaceholder(valueContainer, "无需填写");
    return;
  }

  const widgetType = getValueWidgetType(activeParam.type);
  const constraintKey = isNumericType(activeParam.type)
    ? JSON.stringify(getValueConstraints(activeParam))
    : "";
  const needRebuild =
    forceRebuild ||
    card.dataset.valueWidgetType !== widgetType ||
    card.dataset.valueWidgetOp !== opId ||
    card.dataset.valueConstraintKey !== constraintKey;

  if (!needRebuild) return;

  card.dataset.valueWidgetType = widgetType;
  card.dataset.valueWidgetOp = opId;
  card.dataset.valueConstraintKey = constraintKey;
  valueContainer.innerHTML = "";

  const dimId = card.querySelector(".sel-dimension").value;
  const param = getLevel1Parameters(dimId).find(
    (p) => p.id === card.querySelector(".sel-param").value
  );

  if (widgetType === "enum") {
    valueContainer.appendChild(
      createEnumPicker(getEnumOptionsForParam(dimId, param, activeParam))
    );
  } else if (widgetType === "integer" || widgetType === "float") {
    valueContainer.appendChild(createNumericInput(activeParam));
  } else {
    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "inp-value control";
    inp.placeholder = "请输入";
    valueContainer.appendChild(inp);
  }
}

function getEnumValueGroupLabel(dimId, enumValues) {
  if (!enumValues.length) return "具体类型";
  const params = getLevel1Parameters(dimId);
  const parentFieldId = enumValues[0].parentField;
  if (parentFieldId) {
    const parent = params.find((p) => p.id === parentFieldId);
    if (parent?.label_zh) return parent.label_zh;
  }
  return "具体类型";
}

function fillParamSelect(selParam, dimId) {
  const params = getLevel1Parameters(dimId);
  selParam.innerHTML = "";

  if (params.length === 0) {
    selParam.appendChild(new Option("无可选参数", ""));
    return;
  }

  const fields = params.filter((p) => p.kind === "field");
  const enumValues = params.filter((p) => p.kind === "enum_value");

  selParam.appendChild(new Option("请选择", ""));

  if (fields.length) {
    const g1 = document.createElement("optgroup");
    g1.label = "审核项";
    fields.forEach((p) => g1.appendChild(new Option(p.label_zh, p.id)));
    selParam.appendChild(g1);
  }
  if (enumValues.length) {
    const g2 = document.createElement("optgroup");
    g2.label = getEnumValueGroupLabel(dimId, enumValues);
    enumValues.forEach((p) => g2.appendChild(new Option(p.label_zh, p.id)));
    selParam.appendChild(g2);
  }
}

function createRuleCard(entryMode = "nl") {
  const card = document.createElement("div");
  card.className = "rule-card";
  card.dataset.entryMode = entryMode === "structured" ? "structured" : "nl";

  card.innerHTML = `
    <div class="rule-card-toolbar">
      <div class="rule-card-toolbar-left">
        <span class="rule-entry-mode-badge" data-entry-badge>${
          entryMode === "structured" ? "结构化录入" : "自然语言录入"
        }</span>
      </div>
      <div class="rule-card-toolbar-right">
        <button type="button" class="btn btn-secondary btn-sm btn-remove-card">删除</button>
      </div>
    </div>
    <div class="rule-meta-grid">
      <div class="field col-rule-name">
        <span class="field-label">规则名称</span>
        <input type="text" class="inp-rule-name control" placeholder="请输入规则名称" />
      </div>
      <div class="field col-rule-formats">
        <span class="field-label">适用图纸格式</span>
        ${buildFormatTagSelectHtml()}
      </div>
      <div class="field col-review-area">
        <span class="field-label">审查图纸区域</span>
        <select class="sel-review-area control"></select>
      </div>
      <div class="field col-rule-source">
        <span class="field-label">规则来源</span>
        <select class="sel-rule-source control"></select>
      </div>
      <div class="field col-target-type hidden">
        <span class="field-label">目标类型</span>
        <select class="sel-target-type control"></select>
      </div>
      <div class="field col-annotation-subtype hidden">
        <span class="field-label">子类型 <span class="muted sm">（可选）</span></span>
        <select class="sel-annotation-subtype control"></select>
      </div>
      <div class="field col-rule-severity">
        <span class="field-label">严重度</span>
        <select class="sel-rule-severity control"></select>
      </div>
      <div class="field col-text-grain hidden">
        <span class="field-label">审核层级</span>
        <select class="sel-text-audit-grain control">
          <option value="area">area（整区一次；块为空仍送审）</option>
          <option value="item">item（按条目轮询；块为空代码跳过）</option>
        </select>
      </div>
      <div class="field col-text-property hidden">
        <span class="field-label">审核字段</span>
        <select class="sel-text-property control sel-property-field">
          <option value="__all__">全部属性</option>
        </select>
        <p class="nl-property-field-hint muted sm hidden" style="margin:0.35rem 0 0"></p>
      </div>
    </div>
    <p class="rule-area-hint hidden"></p>
    <div class="rule-drawing-body">
      <div class="rule-row">
        <div class="field col-category">
          <span class="field-label">目标类别</span>
          <select class="sel-dimension control"></select>
        </div>
        <div class="field col-param">
          <span class="field-label label-param">参数说明</span>
          <select class="sel-param control"></select>
        </div>
        <div class="field col-audit">
          <span class="field-label">审核项</span>
          <select class="sel-level2 control"></select>
        </div>
        <div class="field col-operator">
          <span class="field-label">条件</span>
          <select class="sel-operator control"></select>
        </div>
        <div class="field col-value">
          <span class="field-label">条件描述</span>
          <div class="value-container"></div>
        </div>
        <div class="rule-actions">
          <button type="button" class="btn btn-primary btn-save">保存</button>
          <button type="button" class="btn btn-icon btn-remove" title="删除">×</button>
        </div>
      </div>
    </div>
  `;

  const selReviewArea = card.querySelector(".sel-review-area");
  const selRuleSource = card.querySelector(".sel-rule-source");
  const selSeverity = card.querySelector(".sel-rule-severity");
  const selDim = card.querySelector(".sel-dimension");
  const selParam = card.querySelector(".sel-param");
  const selLevel2 = card.querySelector(".sel-level2");
  const opSel = card.querySelector(".sel-operator");

  populateReviewAreaSelect(selReviewArea, "");
  populateRuleSourceSelect(selRuleSource, "industry_standard");
  populateSeveritySelect(selSeverity, "WARNING");
  populateDimensionTypeSelect(selDim, "");
  initDrawingFormatTagSelect(card.querySelector(".rule-format-select"));
  syncCardReviewAreaUI(card);

  selReviewArea.addEventListener("change", () => syncCardReviewAreaUI(card));
  card.querySelector(".sel-target-type")?.addEventListener("change", () => {
    syncDimensionFromTargetType(card);
    syncNlSubtypeField(card, "");
    window.NlRuleEntry?.onTargetTypeChanged?.(card);
  });

  setSelectPlaceholder(selLevel2, "选择审核项", true);
  resetConditionFields(card, "请先选择参数", "请先选择条件");

  function onDimensionChange() {
    fillParamSelect(selParam, selDim.value);
    syncTargetTypeFromDimension(card);
    updateParamUI(card);
  }

  selDim.addEventListener("change", onDimensionChange);
  selParam.addEventListener("change", () => updateParamUI(card));
  selLevel2.addEventListener("change", () => updateConditionUI(card));
  opSel.addEventListener("change", () => updateValueUI(card, true));

  card.querySelector(".btn-save").addEventListener("click", async () => {
    if (!validateRuleMeta(card)) return;
    const meta = readRuleMetaFromCard(card);

    const entryMode = card.dataset.entryMode || "nl";
    const entryTab = window.NlRuleEntry?.getActiveEntryTab?.(card) ?? "structured";
    let payload = null;

    if (entryMode === "nl" && entryTab === "nl") {
      if (!window.NlRuleEntry?.canSaveNaturalLanguage?.(card)) {
        alert("请先完成「规则预检与解析」；若无法结构化，需「智能理解」并确认后再保存自然语言规则。");
        return;
      }
      payload = window.NlRuleEntry?.buildNaturalLanguagePayload?.(card, meta) ?? null;
      if (!payload) {
        alert("请输入自然语言判定逻辑");
        return;
      }
    } else {
      if (entryMode === "nl" && !window.NlRuleEntry?.canSaveStructured?.(card)) {
        alert("请先成功解析为结构化规则后再保存。");
        return;
      }
      payload = tryBuildStructuredPayload(card);
      if (!payload) {
        const active = getActiveAuditParam(card);
        if (active && isNumericType(active.type)) {
          const raw = card.querySelector(".inp-value")?.value;
          const parsed = parseNumericValue(raw, active);
          if (!parsed.ok) {
            alert(parsed.message);
            return;
          }
        }
        alert("请完整填写结构化规则");
        return;
      }
    }

    if (typeof window.DiRuleEntry?.onSaveCard === "function") {
      try {
        await window.DiRuleEntry.onSaveCard(card, payload, { entryMode, entryTab, meta });
      } catch (err) {
        alert(err?.message || String(err) || "保存失败");
      }
      return;
    }

    payload.id = newRuleId();
    payload.created_at = new Date().toISOString();
    savedRules.push(payload);
    renderOutput();
    setPersistStatus("保存中…", "");
    try {
      await persistRules();
    } catch {
      alert("规则已加入列表，但写入磁盘失败，请检查服务端日志");
    }
  });

  card.querySelector(".btn-remove").addEventListener("click", () => {
    discardRuleCard(card);
  });
  card.querySelector(".btn-remove-card")?.addEventListener("click", () => {
    discardRuleCard(card);
  });

  onDimensionChange();
  if (window.NlRuleEntry?.enhanceRuleCard) {
    window.NlRuleEntry.enhanceRuleCard(card, { entryMode: card.dataset.entryMode });
  }
  return card;
}

function discardRuleCard(card) {
  if (!card) return;
  card.remove();
  const container = document.getElementById("rules-container");
  if (container && typeof renderRulesEditorEmpty === "function") {
    renderRulesEditorEmpty(container);
  }
}

/** 在已有卡片（如 DI #rule-form-card）上挂载规则编辑器绘图区条件行并绑定级联。 */
function ensureDrawingRuleBody(card) {
  if (!card) return null;
  let body = card.querySelector(".rule-drawing-body");
  if (!body) {
    body = document.createElement("div");
    body.className = "rule-drawing-body hidden";
    body.innerHTML = `
      <div class="rule-row hide-category">
        <div class="field col-category">
          <span class="field-label">目标类别</span>
          <select class="sel-dimension control"></select>
        </div>
        <div class="field col-param">
          <span class="field-label label-param">参数说明</span>
          <select class="sel-param control"></select>
        </div>
        <div class="field col-audit">
          <span class="field-label">审核项</span>
          <select class="sel-level2 control"></select>
        </div>
        <div class="field col-operator">
          <span class="field-label">条件</span>
          <select class="sel-operator control"></select>
        </div>
        <div class="field col-value">
          <span class="field-label">条件描述</span>
          <div class="value-container"></div>
        </div>
        <div class="rule-actions di-hide-rule-actions">
          <button type="button" class="btn btn-primary btn-save" tabindex="-1" aria-hidden="true">保存</button>
        </div>
      </div>
    `;
    const structuredWrap = card.querySelector(".rule-structured-body");
    const textBody = card.querySelector(".rule-text-body");
    if (structuredWrap) {
      const host = structuredWrap.querySelector("#rule-drawing-editor-host");
      if (host) host.appendChild(body);
      else structuredWrap.appendChild(body);
    } else if (textBody) {
      textBody.before(body);
    } else {
      card.appendChild(body);
    }
  }

  if (body.dataset.drawingBound === "1") return body;

  const selDim = body.querySelector(".sel-dimension");
  const selParam = body.querySelector(".sel-param");
  const selLevel2 = body.querySelector(".sel-level2");
  const opSel = body.querySelector(".sel-operator");

  populateDimensionTypeSelect(selDim, "");
  setSelectPlaceholder(selLevel2, "选择审核项", true);
  resetConditionFields(card, "请先选择目标类型", "请先选择条件");

  function onDimensionChange() {
    fillParamSelect(selParam, selDim.value);
    syncTargetTypeFromDimension(card);
    updateParamUI(card);
  }

  selDim.addEventListener("change", onDimensionChange);
  selParam.addEventListener("change", () => updateParamUI(card));
  selLevel2.addEventListener("change", () => updateConditionUI(card));
  opSel.addEventListener("change", () => updateValueUI(card, true));

  const selTarget = card.querySelector(".sel-target-type");
  if (selTarget && selTarget.dataset.drawingTargetBound !== "1") {
    selTarget.dataset.drawingTargetBound = "1";
    selTarget.addEventListener("change", () => {
      syncDimensionFromTargetType(card);
    });
  }

  body.dataset.drawingBound = "1";
  onDimensionChange();
  return body;
}

window.RuleEditorApi = {
  applyDrawingCondition,
  applyDrawingPreflightHints,
  tryBuildStructuredPayload,
  buildRulePayload,
  readRuleMetaFromCard,
  readAnnotationTypeFromCard,
  getAllDimensionTypes,
  getEditableDimensionTypes,
  getTargetTypeOptions,
  getSubtypeEnumValues,
  dimensionHasSubtypes,
  syncNlSubtypeField,
  populateSubtypeSelect,
  refreshTargetTypeField: syncTargetTypeField,
  supportsStructuredEntry,
  structuredEntryHint,
  getReviewAreaOption,
  createRuleCard,
  ensureDrawingRuleBody,
  loadConfig,
  loadRuleDataModel,
  syncCardReviewAreaUI,
};

window.supportsStructuredEntry = supportsStructuredEntry;
window.structuredEntryHint = structuredEntryHint;
window.createRuleCard = createRuleCard;

async function initRuleEditorCore() {
  if (window.__ruleEditorCoreInited) return;
  window.__ruleEditorCoreInited = true;
  await loadRuleDataModel();
  await loadConfig();
  if (window.TextRuleEditor?.loadTemplateConfig) {
    await window.TextRuleEditor.loadTemplateConfig();
  }
  if (window.NlRuleEntry?.initModal) window.NlRuleEntry.initModal();
}

window.initRuleEditorCore = initRuleEditorCore;

async function initRulesEditor() {
  // DI 使用 DiRuleEntry；保留函数以免误引用报错
  await initRuleEditorCore();
}

window.initRulesEditor = initRulesEditor;

})(typeof window !== "undefined" ? window : globalThis);
