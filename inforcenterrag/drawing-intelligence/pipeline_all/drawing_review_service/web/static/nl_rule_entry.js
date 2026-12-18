/**
 * 自然语言规则录入 + 预检/解析分步弹窗 + 智能理解
 *
 * 配置（/api/meta → ui）：
 * - nl_rule_preflight_to_structured_enabled：预检→结构化（默认 true）
 * - nl_rule_smart_validate_enabled：智能理解门禁（默认 true；false 时录入后可直接保存 NL）
 *
 * - true（默认）nl：draft → 解析弹窗(预检→解析) →
 *     parse_ok / parse_partial（回填，可存结构化 / 智能理解 / 放弃）|
 *     parse_failed（仅智能理解后存 NL）|
 *     预检失败（非 unsupported：禁智能理解，需改文再解析；unsupported：可智能理解并存 NL）
 * - 两开关均 false：录入自然语言后直接保存
 * - structured：直接结构化表单，仅保存结构化规则
 */
(function () {
  const FLOW = {
    DRAFT: "draft",
    PARSING: "parsing",
    PARSE_OK: "parse_ok",
    PARSE_PARTIAL: "parse_partial",
    PARSE_FAILED: "parse_failed",
    VALIDATING: "validating",
    VALIDATE_CONFIRMED: "validate_confirmed",
  };

  const GATE = {
    NONE: "",
    PREFLIGHT_BLOCKED: "preflight_blocked",
    UNSUPPORTED: "unsupported",
  };

  const PARSE_PIPELINE_BTN = "规则预检与解析";
  const PARSE_PIPELINE_BTN_BUSY = "预检/解析中…";

  /** 配置：是否开启「规则预检 → 结构化」。false 时跳过预检/结构化。默认 true。 */
  function isPreflightToStructuredEnabled() {
    const v = window.state?.meta?.ui?.nl_rule_preflight_to_structured_enabled;
    return v !== false;
  }

  /** 配置：是否开启「智能理解」门禁。false 时录入后可直接保存 NL。默认 true。 */
  function isSmartValidateEnabled() {
    const v = window.state?.meta?.ui?.nl_rule_smart_validate_enabled;
    return v !== false;
  }

  const OPERATOR_PATTERNS = [
    { id: "gte", re: /大于等于|≥/ },
    { id: "lte", re: /小于等于|≤/ },
    { id: "gt", re: /大于(?!等于)/ },
    { id: "lt", re: /小于(?!等于)/ },
    { id: "ne", re: /不等于|≠/ },
    { id: "eq", re: /等于/ },
    { id: "contains", re: /包含(?!不)/ },
    { id: "not_contains", re: /不包含/ },
    { id: "not_empty", re: /必须填写|不为空|不得为空/ },
    { id: "empty", re: /必须为空|为空/ },
  ];

  const AREA_ALIASES = {
    标题栏: "title_block",
    明细栏: "bom",
    变更栏: "revisions",
    技术要求: "technical_requirements",
    附加栏: "additional_block",
    绘图区: "drawing_area",
  };

  const REVIEW_AREA_LABELS_ZH = {
    title_block: "标题栏",
    bom: "明细栏",
    revisions: "变更栏",
    additional_block: "附加栏",
    technical_requirements: "技术要求",
    drawing_area: "绘图区",
  };

  function _propertyLabelZh(prop) {
    const p = String(prop || "").trim();
    if (!p || p === "__all__") return "全部属性";
    return p;
  }

  function _dimensionTypeLabelZh(id) {
    const typeId = String(id || "").trim();
    if (!typeId) return "";
    if (typeof window.dimensionTypeLabelById === "function") {
      return window.dimensionTypeLabelById(typeId) || typeId;
    }
    const schema = window.state?.ruleEditorSchema?.dimensionTypes || [];
    const hit = schema.find((t) => t.id === typeId);
    return hit?.label_zh || typeId;
  }

  function _schemaParamLabelZh(token, dimensionTypeId) {
    if (typeof window.schemaParamLabelZh === "function") {
      return window.schemaParamLabelZh(token, dimensionTypeId);
    }
    return "";
  }

  function _annotationLabelZh(id, dimId) {
    const val = String(id || "").trim();
    if (!val) return "";
    const fromSchema = _schemaParamLabelZh(val, dimId);
    if (fromSchema) return fromSchema;
    const opts =
      window.state?.meta?.annotation_attributes ||
      window.state?.meta?.annotation_targets ||
      [];
    const hit = opts.find((x) => x.id === val || x.value === val);
    return hit?.label || hit?.label_zh || val;
  }

  function _overlapScopeDisplayForItem(item) {
    const rid = String(item?.rule_id || "").trim();
    if (
      rid &&
      Array.isArray(window.state?.rules) &&
      typeof window.reviewAreaDisplayForRule === "function"
    ) {
      const rule = window.state.rules.find((r) => r.rule_id === rid);
      if (rule) return window.reviewAreaDisplayForRule(rule);
    }
    return (
      formatScopeLabelZh(item.scope_label, item.scope_key) ||
      REVIEW_AREA_LABELS_ZH[item.review_area] ||
      String(item.review_area || "").trim()
    );
  }

  function formatScopeKeyZh(key) {
    if (!Array.isArray(key) || !key.length) return "";
    const area = String(key[0] || "").trim();
    const grain = String(key[1] || "").trim();
    const prop = String(key[2] || "").trim();
    const dim = String(key[3] || "").trim();
    const anno = String(key[4] || "").trim();
    const parts = [];
    if (area) parts.push(REVIEW_AREA_LABELS_ZH[area] || area);
    if (grain === "item") parts.push(_propertyLabelZh(prop));
    if (dim) parts.push(`目标：${_dimensionTypeLabelZh(dim)}`);
    if (anno) parts.push(`子类型：${_annotationLabelZh(anno, dim)}`);
    return parts.join(" · ");
  }

  function formatScopeLabelZh(scopeLabel, scopeKey) {
    const fromKey = formatScopeKeyZh(scopeKey);
    if (fromKey) return fromKey;
    const raw = String(scopeLabel || "").trim();
    if (!raw) return "";
    const tokens = raw.split(" · ");
    let currentDim = "";
    const parts = [];
    tokens.forEach((part) => {
      const token = String(part || "").trim();
      if (!token) return;
      if (REVIEW_AREA_LABELS_ZH[token]) {
        parts.push(REVIEW_AREA_LABELS_ZH[token]);
      } else if (token.startsWith("item/")) {
        parts.push(_propertyLabelZh(token.slice(5)));
      } else if (token.startsWith("目标:")) {
        currentDim = token.slice(3);
        parts.push(`目标：${_dimensionTypeLabelZh(currentDim)}`);
      } else if (token.startsWith("子类型:")) {
        parts.push(`子类型：${_annotationLabelZh(token.slice(4), currentDim)}`);
      } else {
        parts.push(token);
      }
    });
    return parts.join(" · ");
  }

  /** @type {WeakMap<HTMLElement, object>} */
  const lastParseResultByCard = new WeakMap();
  /** @type {WeakMap<HTMLElement, object>} */
  const lastValidateResultByCard = new WeakMap();
  /** 当前打开智能理解弹窗的规则卡片 */
  let validationTargetCard = null;
  /** 当前打开预检/解析弹窗的规则卡片 */
  let pipelineTargetCard = null;
  /** 弹窗内待应用的解析结果 */
  let pipelinePendingResult = null;

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /** 解析待补全项：优先展示后端 missing_labels_zh */
  function formatParseMissingList(result) {
    if (!result) return "";
    const zh = result.missing_labels_zh;
    if (Array.isArray(zh) && zh.length) return zh.join("、");
    const raw = result.missing;
    if (Array.isArray(raw) && raw.length) return raw.join("、");
    return "";
  }

  function normalizeText(text) {
    return String(text || "")
      .replace(/\s+/g, "")
      .replace(/[，,。.；;：:]/g, "，")
      .trim();
  }

  function matchOperator(text) {
    for (const item of OPERATOR_PATTERNS) {
      const m = text.match(item.re);
      if (m) {
        const idx = text.indexOf(m[0]);
        const before = text.slice(0, idx);
        const after = text.slice(idx + m[0].length);
        return { id: item.id, label: m[0], before, after };
      }
    }
    return null;
  }

  function findDimensionTypeByLabel(label, config) {
    if (!config?.dimensionTypes) return null;
    const normalized = normalizeText(label);
    return (
      config.dimensionTypes.find((t) => normalizeText(t.label_zh) === normalized) ||
      config.dimensionTypes.find((t) => normalized.includes(normalizeText(t.label_zh))) ||
      null
    );
  }

  function findParamByLabel(dimType, label) {
    const params = (dimType.parameters || []).filter((p) => p.level === 1);
    const normalized = normalizeText(label);
    return (
      params.find((p) => normalizeText(p.label_zh) === normalized) ||
      params.find((p) => normalized.includes(normalizeText(p.label_zh))) ||
      null
    );
  }

  function findChildParam(param, label) {
    const normalized = normalizeText(label);
    return (param.children || []).find(
      (c) => normalizeText(c.label_zh) === normalized || normalized.includes(normalizeText(c.label_zh))
    );
  }

  function parseDrawingRule(text, config) {
    const raw = text.trim();
    if (!raw) return { status: "none", reason: "请输入自然语言规则" };

    const areaMatch = raw.match(/绘图区(?:的)?(.+?)，(.+)/);
    if (!areaMatch) return { status: "none", reason: "未识别为绘图区规则格式" };

    const dimLabel = areaMatch[1].trim();
    let clause = areaMatch[2].trim();

    const dimType = findDimensionTypeByLabel(dimLabel, config);
    if (!dimType) {
      return {
        status: "partial",
        review_area: "drawing_area",
        reason: `已识别绘图区，但未匹配尺寸类别「${dimLabel}」`,
        partial: { dimensionType: null, dimensionLabel: dimLabel },
        missing: ["dimensionType"],
      };
    }

    let annotationType = null;
    let auditParam = null;
    const annoMatch = clause.match(/标注类型为(.+?)时，(.+)/);
    if (annoMatch) {
      const enumParam = findParamByLabel(dimType, "指定标注类型") || findParamByLabel(dimType, annoMatch[1]);
      const enumValueParam =
        (dimType.parameters || []).find((p) => p.kind === "enum_value" && normalizeText(p.label_zh).includes(normalizeText(annoMatch[1]))) ||
        (dimType.parameters || []).find((p) => p.kind === "enum_value");
      if (enumValueParam) {
        annotationType = findChildParam(enumValueParam, annoMatch[1]) || {
          id: enumValueParam.id,
          label_zh: annoMatch[1],
          value: enumValueParam.value,
        };
        clause = annoMatch[2];
        const parentEnum = (dimType.parameters || []).find((p) => p.kind === "enum_value");
        if (parentEnum && annotationType.id === parentEnum.id) {
          auditParam = parentEnum;
        }
      }
    }

    const opMatch = matchOperator(clause);
    if (!opMatch) {
      return {
        status: "partial",
        review_area: "drawing_area",
        reason: "已识别尺寸类别，但未识别运算符",
        partial: { dimensionType: dimType.id, dimensionLabel: dimType.label_zh, annotationType },
        missing: ["operator", "value"],
      };
    }

    if (!auditParam) {
      const paramLabel = opMatch.before.replace(/[，,]$/, "").trim();
      auditParam = findParamByLabel(dimType, paramLabel);
    }

    if (!auditParam && annotationType) {
      const enumParent = (dimType.parameters || []).find((p) => p.kind === "enum_value");
      auditParam = enumParent?.children?.[0] || null;
    }

    if (!auditParam) {
      return {
        status: "partial",
        review_area: "drawing_area",
        reason: `已识别运算符，但未匹配审核项「${opMatch.before}」`,
        partial: {
          dimensionType: dimType.id,
          dimensionLabel: dimType.label_zh,
          annotationType,
          operator: opMatch.id,
        },
        missing: ["auditItem", "value"],
      };
    }

    let value = null;
    let valueLabels = null;
    const after = opMatch.after.replace(/^[，,\s]+/, "").trim();
    if (opMatch.id !== "empty" && opMatch.id !== "not_empty") {
      if (!after) {
        return {
          status: "partial",
          review_area: "drawing_area",
          reason: "已识别运算符，缺少条件值",
          partial: {
            dimensionType: dimType.id,
            annotationType,
            auditItem: auditParam.kind === "enum_value" ? null : auditParam.id,
            level2: auditParam.kind === "enum_value" ? auditParam.id : null,
            operator: opMatch.id,
          },
          missing: ["value"],
        };
      }
      if (after.includes("、")) {
        valueLabels = after.split("、").map((s) => s.trim()).filter(Boolean);
        value = valueLabels.slice();
      } else {
        const num = Number(after);
        value = Number.isNaN(num) ? after : num;
      }
    }

    const condition = {
      schema_version: 1,
      dimensionType: dimType.id,
      operator: { id: opMatch.id, label_zh: opMatch.label },
    };

    if (annotationType && annotationType.id !== auditParam.id) {
      const enumParent = (dimType.parameters || []).find((p) => p.kind === "enum_value");
      if (enumParent) {
        condition.annotationType = {
          id: enumParent.id,
          label_zh: annotationType.label_zh || enumParent.label_zh,
          value: enumParent.value,
        };
        condition.auditItem = {
          id: auditParam.id,
          label_zh: auditParam.label_zh,
          kind: auditParam.kind,
          level: auditParam.level,
          type: auditParam.type,
        };
      }
    } else if (auditParam.kind === "enum_value") {
      condition.annotationType = {
        id: auditParam.id,
        label_zh: auditParam.label_zh,
        value: auditParam.value,
      };
      const child = auditParam.children?.[0];
      if (child) {
        condition.auditItem = {
          id: child.id,
          label_zh: child.label_zh,
          kind: child.kind,
          level: child.level,
          type: child.type,
        };
      }
    } else {
      condition.auditItem = {
        id: auditParam.id,
        label_zh: auditParam.label_zh,
        kind: auditParam.kind,
        level: auditParam.level,
        type: auditParam.type,
      };
    }

    if (value !== null) {
      condition.value = value;
      if (valueLabels) condition.valueLabels = valueLabels;
    }

    return {
      status: "full",
      review_area: "drawing_area",
      reason: "已成功解析为结构化绘图区规则",
      condition,
    };
  }

  function parseTextExistence(text, areaId) {
    const raw = text.trim();
    const areaLabel = Object.entries(AREA_ALIASES).find(([, id]) => id === areaId)?.[0] || "";
    const fieldPattern = areaLabel
      ? new RegExp(`${areaLabel}\\s*[-—]\\s*(.+?)必须填写`)
      : null;
    const areaExist =
      /必须包含|必须有|都有/.test(raw) ||
      ((/必须填写|不得为空|不为空/.test(raw) && /首页|每页/.test(raw) && !(fieldPattern && fieldPattern.test(raw))));
    const mustFill = /必须填写|不得为空|不为空/.test(raw);

    if (areaExist && /首页/.test(raw) && areaLabel && raw.includes(areaLabel)) {
      return {
        status: "full",
        review_area: areaId,
        reason: "已解析为区域存在性检查（首页）",
        textCondition: {
          condition_kind: "area_existence",
          rule_category_group: "area_existence",
          existence_target: "first_page_table",
          target_label: `首页 - ${areaLabel}`,
          assertion: "must_exist",
          operator: { id: "exists", label_zh: `必须包含${areaLabel}` },
        },
      };
    }
    if (areaExist && /每页/.test(raw) && areaLabel && raw.includes(areaLabel)) {
      return {
        status: "full",
        review_area: areaId,
        reason: "已解析为区域存在性检查（每页）",
        textCondition: {
          condition_kind: "area_existence",
          rule_category_group: "area_existence",
          existence_target: "every_page_table",
          target_label: `每页 - ${areaLabel}`,
          assertion: "must_exist",
          operator: { id: "exists", label_zh: `必须包含${areaLabel}` },
        },
      };
    }

    if (!mustFill || !fieldPattern) return null;
    const fieldMatch = raw.match(fieldPattern);
    if (fieldMatch) {
      const field = fieldMatch[1].trim();
      return {
        status: "full",
        review_area: areaId,
        reason: "已解析为字段必填性检查",
        textCondition: {
          condition_kind: "field_required",
          rule_category_group: "field_required",
          existence_target: "field_required",
          property: field,
          target_label: `${areaLabel} - ${field}`,
          assertion: "must_fill",
          operator: { id: "not_empty", label_zh: "必须填写" },
        },
      };
    }
    return null;
  }

  function parseTextContent(text, areaId) {
    const m = text.match(/[（(]([^）)]+)[）)]中的[（(]([^）)]+)[）)]([^（(]+)[（(]([^）)]+)[）)]/);
    if (!m) return null;
    const areaLabel = m[1].trim();
    const expectedArea = AREA_ALIASES[areaLabel];
    if (expectedArea && expectedArea !== areaId) return null;

    const opMatch = matchOperator(m[3]);
    if (!opMatch) return null;

    return {
      status: "full",
      review_area: areaId || expectedArea,
      reason: "已解析为文本内容检查",
      textCondition: {
        condition_kind: "content",
        rule_category_group: "content",
        property: m[2].trim(),
        operator: { id: opMatch.id, label_zh: opMatch.label },
        value: m[4].trim(),
      },
    };
  }

  function parseNaturalLanguage(text, context) {
    const raw = text.trim();
    if (!raw) return { status: "none", reason: "请输入自然语言规则" };

    const config = context?.config;
    const preferredArea = context?.reviewArea || "";

    if (/绘图区/.test(raw)) {
      return parseDrawingRule(raw, config);
    }

    for (const [label, areaId] of Object.entries(AREA_ALIASES)) {
      if (areaId === "drawing_area") continue;
      if (raw.includes(label) || preferredArea === areaId) {
        const existence = parseTextExistence(raw, areaId);
        if (existence) return existence;
        const content = parseTextContent(raw, areaId);
        if (content) return content;
      }
    }

    if (/技术要求|表面处理|热处理|不得|应|必须|应当|禁止/.test(raw)) {
      return {
        status: "none",
        review_area: preferredArea || "technical_requirements",
        reason: "该描述适合作为自然语言规则（LLM 审核），无法转为结构化条件",
      };
    }

    return {
      status: "none",
      reason: "无法识别为可结构化的规则格式，将保留为自然语言规则",
    };
  }

  function requireReviewArea(card) {
    const reviewArea = card.querySelector(".sel-review-area")?.value || "";
    if (!reviewArea) {
      alert("请先选择审查图纸区域，再进行解析或智能理解");
      return "";
    }
    return reviewArea;
  }

  function requireDrawingTargetType(card, reviewArea) {
    if (reviewArea !== "drawing_area") return "";
    const dimId = card.querySelector(".sel-target-type")?.value || "";
    if (!dimId) {
      alert("请先选择目标类型，再进行解析或智能理解");
      return null;
    }
    return dimId;
  }

  /** 与 collectNlOverlapPayloadFromCard 一致的审核粒度/字段，供预检注入 LLM。 */
  function collectNlPreflightContext(card) {
    const reviewArea =
      document.getElementById("rule-review-area")?.value ||
      card?.querySelector(".sel-review-area")?.value ||
      "";
    const grain =
      document.getElementById("rule-text-audit-grain")?.value ||
      card?.querySelector(".sel-text-audit-grain")?.value ||
      "area";
    let property = "";
    if (
      (reviewArea === "title_block" || reviewArea === "additional_block") &&
      grain === "item"
    ) {
      property =
        document.getElementById("rule-text-property")?.value?.trim() ||
        card?.querySelector(".sel-text-property")?.value?.trim() ||
        "__all__";
    }
    return {
      text_audit_grain: grain || "area",
      property,
    };
  }

  async function requestCheckNlOverlap(payload) {
    const res = await fetch("/api/rules/check-nl-overlap", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.error || `重复/冲突检查失败（HTTP ${res.status}）`);
    }
    return data;
  }

  function collectNlOverlapPayloadFromCard(card) {
    const name =
      document.getElementById("rule-name")?.value?.trim() ||
      card?.querySelector("#rule-name, .inp-rule-name")?.value?.trim() ||
      "";
    const prompt = card?.querySelector(".txt-nl-prompt")?.value?.trim() || "";
    const reviewArea =
      document.getElementById("rule-review-area")?.value ||
      card?.querySelector(".sel-review-area")?.value ||
      "";
    const grain =
      document.getElementById("rule-text-audit-grain")?.value ||
      card?.querySelector(".sel-text-audit-grain")?.value ||
      "area";
    let property = "";
    if ((reviewArea === "title_block" || reviewArea === "additional_block") && grain === "item") {
      property =
        document.getElementById("rule-text-property")?.value?.trim() ||
        card?.querySelector(".sel-text-property")?.value?.trim() ||
        "__all__";
    }
    const formats =
      (typeof window.readDrawingFormatsFromForm === "function"
        ? window.readDrawingFormatsFromForm()
        : null) ||
      (document.getElementById("rule-drawing-formats")?._getFormats?.() || []);
    const formatList = Array.isArray(formats) && formats.length ? formats : ["PDF"];
    const isDrawing = reviewArea === "drawing_area";
    const dimId = isDrawing
      ? card?.querySelector(".sel-target-type")?.value ||
        document.getElementById("rule-target-type")?.value ||
        ""
      : "";
    const annotationType = isDrawing
      ? window.RuleEditorApi?.readAnnotationTypeFromCard?.(card) || null
      : null;
    const editId = document.getElementById("rule-edit-id")?.value?.trim() || "";
    const packageId =
      (window.state && window.state.selectedPackageId) ||
      document.querySelector(".rule-package-item.active")?.dataset?.packageId ||
      "all_rules";
    const existingRule =
      editId && window.state?.rules
        ? window.state.rules.find((r) => r.rule_id === editId)
        : null;
    const packageIds =
      existingRule && typeof window.rulePackageIds === "function"
        ? window.rulePackageIds(existingRule)
        : [packageId];
    return {
      name,
      audit_prompt: prompt,
      review_area: reviewArea,
      target_area_or_class: isDrawing ? dimId || reviewArea : reviewArea,
      rule_type: isDrawing ? "KNOWN_ANNOTATION" : "TEXT_AREA",
      text_audit_grain: grain || "area",
      property,
      package_id: packageId,
      package_ids: packageIds,
      drawing_formats: formatList,
      annotation_type: annotationType,
      rule_category: "natural_language",
      exclude_rule_id: editId || undefined,
      enabled_only: false,
      same_package_only: true,
      skip_all_rules_package: false,
    };
  }

  /** 从即将保存的 body 构造 overlap 检查入参（结构化 / 自然语言均可）。 */
  function collectOverlapPayloadFromSaveBody(body) {
    const b = body || {};
    const editId = document.getElementById("rule-edit-id")?.value?.trim() || "";
    const packageId =
      b.package_id ||
      (window.state && window.state.selectedPackageId) ||
      "all_rules";
    const reviewArea = String(b.review_area || "").trim();
    const isDrawing = reviewArea === "drawing_area";
    const conditions = Array.isArray(b.conditions) ? b.conditions : [];
    const c0 = conditions[0] || {};
    let target = String(b.target_area_or_class || "").trim();
    if (!target && isDrawing) {
      const dim = c0.dimensionType;
      target =
        (typeof dim === "object" && dim ? String(dim.id || "").trim() : String(dim || "").trim()) ||
        reviewArea;
    }
    if (!target) target = reviewArea;
    const annotationType =
      b.annotation_type ||
      c0.annotationType ||
      c0.annotation_type ||
      null;
    return {
      name: String(b.name || "").trim(),
      audit_prompt: String(b.audit_prompt || "").trim(),
      review_area: reviewArea,
      target_area_or_class: target,
      rule_type:
        b.rule_type || (isDrawing ? "KNOWN_ANNOTATION" : "TEXT_AREA"),
      text_audit_grain: b.text_audit_grain || "area",
      property: b.property || "",
      package_id: packageId,
      drawing_formats:
        Array.isArray(b.drawing_formats) && b.drawing_formats.length
          ? b.drawing_formats
          : ["PDF"],
      annotation_type: annotationType,
      rule_category: b.rule_category || "natural_language",
      conditions: conditions.length ? conditions : undefined,
      exclude_rule_id: editId || undefined,
      enabled_only: false,
      same_package_only: true,
      skip_all_rules_package: false,
    };
  }

  function _overlapDetailHint(item) {
    const kind = String(item?.kind || "");
    if (kind === "duplicate_name") {
      return "规则名称相同，可能造成混淆。";
    }
    if (kind === "duplicate_prompt" || kind === "semantic_duplicate") {
      return "判定逻辑相同或高度相似，可能造成重复审核。";
    }
    if (kind === "semantic_overlap") {
      const reasonZh = String(item.reason_zh || "").trim();
      return reasonZh
        ? `判定逻辑部分重叠（弱重复）：${reasonZh}`
        : "判定逻辑部分重叠（弱重复），请核对是否与当前规则互补。";
    }
    if (kind === "semantic_conflict") {
      const reasonZh = String(item.reason_zh || "").trim();
      return reasonZh
        ? `语义冲突：${reasonZh}。正文不同，可能互相覆盖或结论不一致，请人工核对。`
        : "语义冲突：正文不同，可能互相覆盖或结论不一致，请人工核对。";
    }
    if (kind === "scope_overlap") {
      if (item.llm_failed) {
        return "同作用域正文不同；语义判定暂时失败。可能互相覆盖或结论不一致，请人工核对。";
      }
      return "同作用域正文不同，可能互相覆盖或结论不一致，请人工核对。";
    }
    return String(item.summary || "").trim();
  }

  function buildOverlapIntroText(overlap, options = {}) {
    const scopeLabel = options.scopeLabel || "本规则包";
    const question = options.question || "是否仍要保存？";
    const dups = Array.isArray(overlap?.duplicates) ? overlap.duplicates.length : 0;
    const confs = Array.isArray(overlap?.conflicts) ? overlap.conflicts.length : 0;
    const lines = [`${scopeLabel}内检测到重复或冲突，${question}`];
    if (dups || confs) {
      lines.push(`共 ${dups} 条重复/弱重叠、${confs} 条冲突。`);
    }
    return lines.join("");
  }

  function buildOverlapActionPrompt(confirmText, cancelText) {
    return `选「${confirmText}」将继续；选「${cancelText}」可先返回修改。`;
  }

  function _overlapKindLabel(kind) {
    const k = String(kind || "");
    if (k === "duplicate_name") return "同名";
    if (k === "duplicate_prompt") return "正文完全相同";
    if (k === "semantic_duplicate") return "语义高度相似";
    if (k === "semantic_overlap") return "部分重叠";
    if (k === "semantic_conflict") return "语义冲突";
    if (k === "scope_overlap") return "同区域可能不一致";
    return "提示";
  }

  function _overlapKindBadgeClass(kind) {
    const k = String(kind || "");
    if (k === "semantic_conflict" || k === "scope_overlap") return "is-conflict";
    if (k === "semantic_overlap") return "is-info";
    return "is-dup";
  }

  function _overlapPromptText(item) {
    if (!item || typeof item !== "object") return "";
    const p = String(item.comparable_prompt || "").trim();
    if (p) return p;
    const rid = String(item.rule_id || "").trim();
    const rules = window.state?.rules;
    if (rid && Array.isArray(rules)) {
      const rule = rules.find((r) => r.rule_id === rid);
      if (rule) {
        const cat = String(rule.rule_category || "").toLowerCase();
        if (cat === "structured") {
          const c0 = Array.isArray(rule.conditions) ? rule.conditions[0] : null;
          return String(c0?.natural_language || "").trim();
        }
        return String(rule.audit_prompt || rule.text || "").trim();
      }
    }
    return "";
  }

  function _promptBlockLabel(item) {
    if (item?.rule_category === "structured") return "判定逻辑（natural_language）";
    return "判定逻辑";
  }

  function _renderOverlapPromptBlock(label, text) {
    const body = String(text || "").trim();
    if (!body) {
      return `<div class="nl-overlap-prompt is-empty muted sm">（无可比对正文，仅名称或作用域重复）</div>`;
    }
    const long = body.length > 120 || body.split("\n").length > 3;
    return `<div class="nl-overlap-prompt${long ? " is-clamped" : ""}" data-nl-overlap-prompt>
      <div class="nl-overlap-prompt-label">${escapeHtml(label)}</div>
      <div class="nl-overlap-prompt-text">${escapeHtml(body)}</div>
      ${long ? `<button type="button" class="nl-overlap-prompt-toggle linkish sm">展开</button>` : ""}
    </div>`;
  }

  function _renderOverlapBadges(item) {
    const kind = _overlapKindLabel(item.kind);
    const kindCls = _overlapKindBadgeClass(item.kind);
    const en = item.enabled_label || (item.enabled === false ? "未启用" : "已启用");
    const enCls = item.enabled === false ? "is-disabled" : "is-enabled";
    const cat = item.rule_category_label || "";
    let html = `<span class="nl-overlap-badge ${kindCls}">${escapeHtml(kind)}</span>`;
    html += `<span class="nl-overlap-badge ${enCls}">${escapeHtml(en)}</span>`;
    if (cat) html += `<span class="nl-overlap-badge is-cat">${escapeHtml(cat)}</span>`;
    return html;
  }

  function _renderOverlapPackageBadges(item) {
    const ids = Array.isArray(item.package_ids) && item.package_ids.length
      ? item.package_ids
      : [item.package_id || "all_rules"];
    const nameFn = typeof window.packageNameById === "function" ? window.packageNameById : (id) => id;
    const labels = ids
      .filter((id) => id && id !== "all_rules")
      .map((id) => `<span class="nl-overlap-badge is-pkg">${escapeHtml(nameFn(id))}</span>`);
    if (!labels.length) {
      return `<span class="nl-overlap-badge is-pkg">${escapeHtml(nameFn("all_rules"))}</span>`;
    }
    return labels.join("");
  }

  function _renderOverlapHitCard(item) {
    const name = String(item.name || item.rule_id || "（未命名）").trim();
    const scope = _overlapScopeDisplayForItem(item);
    const summary = _overlapDetailHint(item);
    const prompt = _overlapPromptText(item);
    const promptLabel = _promptBlockLabel(item);
    return `<article class="nl-overlap-card">
      <div class="nl-overlap-card-head">
        <strong class="nl-overlap-card-name">${escapeHtml(name)}</strong>
        <div class="nl-overlap-card-badges">${_renderOverlapBadges(item)}</div>
      </div>
      <div class="nl-overlap-card-packages">${_renderOverlapPackageBadges(item)}</div>
      ${scope ? `<div class="nl-overlap-card-meta muted sm">作用域：${escapeHtml(scope)}</div>` : ""}
      ${summary ? `<div class="nl-overlap-card-summary">${escapeHtml(summary)}</div>` : ""}
      ${_renderOverlapPromptBlock(promptLabel, prompt)}
    </article>`;
  }

  function _renderOverlapHitGroup(title, items, groupClass, { limit = 5, collapsedExtra = true } = {}) {
    if (!items.length) return "";
    const showAll = !collapsedExtra || items.length <= limit;
    const visible = showAll ? items : items.slice(0, limit);
    let html = `<div class="nl-overlap-group ${groupClass}">`;
    html += `<div class="nl-overlap-group-title">${escapeHtml(title)}（${items.length}）</div>`;
    html += `<div class="nl-overlap-card-list">`;
    visible.forEach((x) => {
      html += _renderOverlapHitCard(x);
    });
    html += `</div>`;
    if (!showAll) {
      html += `<button type="button" class="nl-overlap-show-all linkish sm" data-show-count="${items.length - limit}">展开全部 ${items.length} 条</button>`;
      html += `<div class="nl-overlap-card-list nl-overlap-card-list-extra hidden">`;
      items.slice(limit).forEach((x) => {
        html += _renderOverlapHitCard(x);
      });
      html += `</div>`;
    }
    html += `</div>`;
    return html;
  }

  function _renderOverlapCandidateBlock({ title, name, prompt, scopeLabel, categoryLabel } = {}) {
    const sectionTitle = String(title || "正在保存的规则").trim();
    const n = String(name || "").trim();
    const p = String(prompt || "").trim();
    if (!n && !p) return "";
    let html = `<section class="nl-overlap-candidate">`;
    html += `<div class="nl-overlap-section-title">${escapeHtml(sectionTitle)}</div>`;
    if (n) html += `<div class="nl-overlap-candidate-name"><strong>${escapeHtml(n)}</strong>`;
    if (categoryLabel) html += ` <span class="nl-overlap-badge is-cat">${escapeHtml(categoryLabel)}</span>`;
    if (n) html += `</div>`;
    if (scopeLabel) html += `<div class="nl-overlap-card-meta muted sm">作用域：${escapeHtml(scopeLabel)}</div>`;
    if (p) html += _renderOverlapPromptBlock("判定逻辑", p);
    html += `</section>`;
    return html;
  }

  function _collectOverlapSemanticAlert(overlap) {
    const sem = overlap?.semantic || {};
    const errs = Array.isArray(sem.errors) ? sem.errors.filter(Boolean) : [];
    if (!errs.length) return "";
    return `<div class="nl-overlap-alert">语义检测部分失败，相关条目已回退为「同区域可能不一致」，请人工核对。</div>`;
  }

  function renderOverlapContentHtml(overlap, options = {}) {
    if (!overlap) return "";
    if (overlap.skipped) {
      return `<div class="nl-overlap-ok muted sm">${escapeHtml(
        overlap.skip_reason || "当前已跳过重复/冲突检测。"
      )}</div>`;
    }
    const dups = Array.isArray(overlap.duplicates) ? overlap.duplicates : [];
    const confs = Array.isArray(overlap.conflicts) ? overlap.conflicts : [];
    if (!dups.length && !confs.length) {
      return `<div class="nl-overlap-ok muted sm">相关规则包内未发现重复或冲突。</div>`;
    }

    const scope = overlap.scope || {};
    const candidateTitle = options.candidateTitle || "正在保存的规则";
    const candidateName = options.candidateName || "";
    const candidatePrompt =
      options.candidatePrompt || scope.prompt_normalized || "";
    const candidateScope = formatScopeLabelZh(scope.label, scope.key);
    const candidateCat =
      scope.candidate_category === "structured"
        ? "结构化"
        : scope.candidate_category === "natural_language"
          ? "自然语言"
          : "";

    let html = `<div class="nl-overlap-block">`;
    html += _renderOverlapCandidateBlock({
      title: candidateTitle,
      name: candidateName,
      prompt: candidatePrompt,
      scopeLabel: candidateScope,
      categoryLabel: candidateCat,
    });
    html += _collectOverlapSemanticAlert(overlap);
    html += _renderOverlapHitGroup("重复 / 弱重叠", dups, "is-dup");
    html += _renderOverlapHitGroup("冲突", confs, "is-conflict");
    html += `</div>`;
    return html;
  }

  function buildOverlapModalModel(overlap, options = {}) {
    return {
      intro:
        options.intro ||
        buildOverlapIntroText(overlap, {
          scopeLabel: options.scopeLabel || "本规则包",
          question: options.question || "是否仍要保存？",
        }),
      footnote:
        options.footnote ||
        "在规则所属全部规则包内检测（含未启用规则）。以上为参考提示，不会阻止保存。",
      sections: [
        {
          title: options.sectionTitle || "",
          overlap,
          candidateName: options.candidateName || "",
          candidatePrompt: options.candidatePrompt || "",
        },
      ],
    };
  }

  function buildOverlapModalModelFromSections(sections, options = {}) {
    const merged = (Array.isArray(sections) ? sections : []).reduce(
      (acc, sec) => {
        const ov = sec?.overlap || {};
        acc.duplicates.push(...(Array.isArray(ov.duplicates) ? ov.duplicates : []));
        acc.conflicts.push(...(Array.isArray(ov.conflicts) ? ov.conflicts : []));
        return acc;
      },
      { duplicates: [], conflicts: [] },
    );
    return {
      intro:
        options.intro ||
        buildOverlapIntroText(merged, {
          scopeLabel: options.scopeLabel || "目标规则包",
          question: options.question || "是否仍要发布？",
        }),
      footnote:
        options.footnote ||
        "仅检测目标规则包（含未启用规则；本批草稿互检）。以上为参考提示，不会阻止发布。",
      sections: Array.isArray(sections) ? sections : [],
    };
  }

  function renderOverlapModalHtml(model) {
    const m = model || {};
    const sections = Array.isArray(m.sections) ? m.sections : [];
    let html = "";
    sections.forEach((sec) => {
      if (sec.title) {
        html += `<section class="nl-overlap-section">`;
        html += `<div class="nl-overlap-section-title">${escapeHtml(sec.title)}</div>`;
      }
      const scope = sec.overlap?.scope || {};
      html += renderOverlapContentHtml(sec.overlap, {
        candidateTitle: sec.title ? "规则内容" : "正在保存的规则",
        candidateName: sec.candidateName || "",
        candidatePrompt: sec.candidatePrompt || scope.prompt_normalized || "",
      });
      if (sec.title) html += `</section>`;
    });
    return html;
  }

  function overlapHasIssues(overlap) {
    if (!overlap || overlap.skipped) return false;
    const dups = Array.isArray(overlap.duplicates) ? overlap.duplicates : [];
    const confs = Array.isArray(overlap.conflicts) ? overlap.conflicts : [];
    return dups.length > 0 || confs.length > 0;
  }

  let _overlapConfirmResolve = null;

  function closeOverlapConfirm(result) {
    document.getElementById("nl-overlap-confirm-modal")?.classList.add("hidden");
    if (_overlapConfirmResolve) {
      _overlapConfirmResolve(result);
      _overlapConfirmResolve = null;
    }
  }

  function bindOverlapConfirmModalOnce() {
    const modal = document.getElementById("nl-overlap-confirm-modal");
    if (!modal || modal.dataset.initialized === "1") return;
    modal.dataset.initialized = "1";
    modal.querySelector("#nl-overlap-confirm-cancel")?.addEventListener("click", () => closeOverlapConfirm(false));
    modal.querySelector("#nl-overlap-confirm-ok")?.addEventListener("click", () => closeOverlapConfirm(true));
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeOverlapConfirm(false);
    });
    modal.addEventListener("click", (e) => {
      const toggle = e.target.closest(".nl-overlap-prompt-toggle");
      if (toggle) {
        const box = toggle.closest(".nl-overlap-prompt");
        if (!box) return;
        const expanded = box.classList.toggle("is-expanded");
        box.classList.toggle("is-clamped", !expanded);
        toggle.textContent = expanded ? "收起" : "展开";
        return;
      }
      const showAll = e.target.closest(".nl-overlap-show-all");
      if (showAll) {
        const group = showAll.closest(".nl-overlap-group");
        group?.querySelector(".nl-overlap-card-list-extra")?.classList.remove("hidden");
        showAll.remove();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (modal.classList.contains("hidden")) return;
      closeOverlapConfirm(false);
    });
  }

  function showOverlapConfirm(model, { title = "重复/冲突检测", confirmText = "仍要保存", cancelText = "取消" } = {}) {
    bindOverlapConfirmModalOnce();
    return new Promise((resolve) => {
      const modal = document.getElementById("nl-overlap-confirm-modal");
      const titleEl = document.getElementById("nl-overlap-confirm-title");
      const introEl = document.getElementById("nl-overlap-confirm-intro");
      const bodyEl = document.getElementById("nl-overlap-confirm-body");
      const footEl = document.getElementById("nl-overlap-confirm-footnote");
      const actionEl = document.getElementById("nl-overlap-confirm-action");
      const okBtn = document.getElementById("nl-overlap-confirm-ok");
      const cancelBtn = document.getElementById("nl-overlap-confirm-cancel");
      if (!modal || !bodyEl || !okBtn) {
        resolve(window.confirm("检测到重复或冲突，是否仍要继续？"));
        return;
      }
      if (titleEl) titleEl.textContent = title;
      okBtn.textContent = confirmText;
      if (cancelBtn) cancelBtn.textContent = cancelText;
      const introText =
        model?.intro ||
        buildOverlapIntroText(
          model?.sections?.[0]?.overlap || {},
          { question: confirmText.includes("发布") ? "是否仍要发布？" : "是否仍要保存？" },
        );
      if (introEl) {
        introEl.textContent = introText;
        introEl.classList.remove("hidden");
      }
      bodyEl.innerHTML = renderOverlapModalHtml(model);
      if (footEl) {
        footEl.textContent = model?.footnote || "";
        footEl.classList.toggle("hidden", !model?.footnote);
      }
      if (actionEl) {
        actionEl.textContent =
          model?.actionPrompt || buildOverlapActionPrompt(confirmText, cancelText);
        actionEl.classList.remove("hidden");
      }
      _overlapConfirmResolve = resolve;
      modal.classList.remove("hidden");
      okBtn.focus();
    });
  }

  function formatOverlapHtml(overlap) {
    return renderOverlapContentHtml(overlap, {
      candidateName: "",
      candidatePrompt: overlap?.scope?.prompt_normalized || "",
    });
  }

  async function confirmNlOverlapBeforeSave(card, saveBody) {
    let busyShown = false;
    try {
      const payload =
        saveBody && typeof saveBody === "object"
          ? collectOverlapPayloadFromSaveBody(saveBody)
          : collectNlOverlapPayloadFromCard(card);
      const hasText =
        payload.audit_prompt ||
        payload.name ||
        (Array.isArray(payload.conditions) &&
          payload.conditions.some((c) => String(c?.natural_language || "").trim()));
      if (!hasText) return true;
      setNlOverlapBusyVisible(true);
      busyShown = true;
      const overlap = await requestCheckNlOverlap(payload);
      setNlOverlapBusyVisible(false);
      busyShown = false;
      if (!overlapHasIssues(overlap)) return true;
      const scope = overlap.scope || {};
      const candidatePrompt =
        scope.prompt_normalized ||
        payload.audit_prompt ||
        (Array.isArray(payload.conditions)
          ? String(payload.conditions[0]?.natural_language || "").trim()
          : "");
      const model = buildOverlapModalModel(overlap, {
        candidateName: payload.name || "",
        candidatePrompt,
      });
      return showOverlapConfirm(model, {
        title: "重复/冲突检测",
        confirmText: "仍要保存",
        cancelText: "取消",
      });
    } catch (e) {
      console.warn("nl overlap check failed", e);
      return true;
    } finally {
      if (busyShown) setNlOverlapBusyVisible(false);
    }
  }

  function setNlOverlapBusyVisible(visible) {
    const el = document.getElementById("nl-overlap-busy-modal");
    if (!el) return;
    el.classList.toggle("hidden", !visible);
  }

  async function requestPreflightNaturalLanguage(
    text,
    reviewArea,
    dimensionTypeId,
    annotationType,
    preflightContext,
  ) {
    const body = {
      text,
      review_area: reviewArea || "",
    };
    if (dimensionTypeId) body.dimension_type_id = dimensionTypeId;
    if (annotationType?.value) body.annotation_type = annotationType;
    const ctx = preflightContext && typeof preflightContext === "object" ? preflightContext : {};
    if (ctx.text_audit_grain) body.text_audit_grain = ctx.text_audit_grain;
    if (ctx.property) body.property = ctx.property;
    const res = await fetch("/api/rules/preflight-natural-language", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `预检请求失败（HTTP ${res.status}）`);
    }
    return data.preflight || {};
  }

  /** 未选手类型时：预检猜到了则自动填入下拉。已选手动值不覆盖。 */
  function applySuggestedAnnotationTypeFromPreflight(card, preflight) {
    if (!card || !preflight || preflight.passed === false) return false;
    const sel = card.querySelector(".sel-annotation-subtype");
    const wrap = card.querySelector(".col-annotation-subtype");
    if (!sel || wrap?.classList.contains("hidden")) return false;
    if (String(sel.value || "").trim()) return false;
    const suggested =
      preflight.suggested_annotation_type ||
      preflight.preferred_annotation_type ||
      null;
    const value = String(suggested?.value || "").trim();
    if (!value) return false;
    window.RuleEditorApi?.syncNlSubtypeField?.(card, value);
    if (String(sel.value || "").trim() === value) {
      card.dataset.subtypeAutofilled = value;
      return true;
    }
    return false;
  }

  async function requestParseNaturalLanguage(
    text,
    reviewArea,
    dimensionTypeId,
    preflight,
    preflightContext,
  ) {
    const body = {
      text,
      review_area: reviewArea || "",
    };
    if (dimensionTypeId) body.dimension_type_id = dimensionTypeId;
    if (preflight && typeof preflight === "object") body.preflight = preflight;
    const ctx =
      preflightContext && typeof preflightContext === "object" ? preflightContext : {};
    if (ctx.text_audit_grain) body.text_audit_grain = ctx.text_audit_grain;
    if (ctx.property) body.property = ctx.property;
    const res = await fetch("/api/rules/parse-natural-language", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `解析请求失败（HTTP ${res.status}）`);
    }
    const { ok, ...result } = data;
    return result;
  }

  async function requestSmartValidate(text, reviewArea, parseContext, dimensionTypeId) {
    const payload = {
      text,
      review_area: reviewArea || "",
    };
    if (dimensionTypeId) payload.dimension_type_id = dimensionTypeId;
    if (parseContext && typeof parseContext === "object") {
      payload.parse_context = {
        status: parseContext.status,
        reason: parseContext.reason,
        condition: parseContext.condition,
        textCondition: parseContext.textCondition,
        missing: parseContext.missing,
        preflight: parseContext.preflight,
      };
    }
    const res = await fetch("/api/rules/smart-validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `智能理解请求失败（HTTP ${res.status}）`);
    }
    const { ok, ...result } = data;
    return result;
  }

  function getEnumContextFieldLabel(dimensionTypeId) {
    const config = window.__ruleEditorConfig;
    if (!dimensionTypeId || !config?.dimensionTypes) return "具体类型";
    const dimType = config.dimensionTypes.find((t) => t.id === dimensionTypeId);
    if (!dimType) return "具体类型";
    const enumParam = (dimType.parameters || []).find((p) => p.kind === "enum_value");
    if (!enumParam?.parentField) return "具体类型";
    const parent = (dimType.parameters || []).find((p) => p.id === enumParam.parentField);
    return parent?.label_zh || "具体类型";
  }

  function buildPreflightMetaHtml(preflight) {
    if (!preflight) return "";
    let html = "";
    if (preflight.preflight_kind === "drawing" || preflight.dimension_type_id) {
      const dimLabel =
        preflight.dimension_type_label_zh || preflight.dimension_type_id || "—";
      html += `<div class="parse-feedback-meta">识别尺寸类别：${escapeHtml(dimLabel)}</div>`;
      if (preflight.parse_mode === "subtype_enum" && preflight.subtype_value_hint) {
        const ctxLabel = getEnumContextFieldLabel(preflight.dimension_type_id);
        html += `<div class="parse-feedback-meta muted sm">${escapeHtml(ctxLabel)}：${escapeHtml(preflight.subtype_value_hint)}</div>`;
      } else if (preflight.enum_context_hint) {
        const ctxLabel = getEnumContextFieldLabel(preflight.dimension_type_id);
        html += `<div class="parse-feedback-meta muted sm">${escapeHtml(ctxLabel)}：${escapeHtml(preflight.enum_context_hint)}</div>`;
      } else if (preflight.parse_mode === "unsupported" || preflight.nl_only) {
        html += `<div class="parse-feedback-meta muted sm">暂不支持结构化编辑</div>`;
      }
    } else if (preflight.parse_mode === "unsupported" || preflight.nl_only || preflight.structured_entry === false) {
      html += `<div class="parse-feedback-meta muted sm">暂不支持结构化编辑</div>`;
    } else if (preflight.detected_areas?.length) {
      const labels = preflight.detected_areas.map((a) => a.label_zh || a.id).join("、");
      html += `<div class="parse-feedback-meta muted sm">识别区域：${escapeHtml(labels)}</div>`;
    }
    return html;
  }

  function shouldShowPreflightSuggestions(result) {
    const suggestions = result?.preflight?.suggestions;
    if (!Array.isArray(suggestions) || !suggestions.length) return false;
    if (result.preflight?.passed === false) return true;
    if (result.status === "partial" || result.status === "none") return true;
    return false;
  }

  function buildPreflightSuggestionsHtml(result) {
    if (!shouldShowPreflightSuggestions(result)) return "";
    return `<ul class="parse-feedback-suggestions">${result.preflight.suggestions
      .map((s) => `<li>${escapeHtml(s)}</li>`)
      .join("")}</ul>`;
  }

  function isParseSuccess(result) {
    if (!result || result.status !== "full") return false;
    if (Array.isArray(result.missing) && result.missing.length) return false;
    return Boolean(result.condition || result.textCondition);
  }

  function isPartialFillable(result) {
    if (!result || result.status !== "partial") return false;
    if (result.condition || result.textCondition) return true;
    const dimId =
      result.preflight?.dimension_type_id ||
      result.preflight?.preferred_dimension_type_id ||
      "";
    return Boolean(dimId);
  }

  function buildFillCondition(result, card) {
    if (result?.condition) return result.condition;
    const dimId =
      result?.preflight?.dimension_type_id ||
      result?.preflight?.preferred_dimension_type_id ||
      card?.querySelector(".sel-target-type")?.value ||
      "";
    if (!dimId) return null;
    return { schema_version: 1, dimensionType: dimId };
  }

  function applyStructuredFill(card, result, { partial = false } = {}) {
    // DI 弹窗：解析回填前先挂载结构化编辑器
    if (typeof window.prepareDiStructuredEditors === "function") {
      window.prepareDiStructuredEditors(card, result?.review_area);
    }
    if (result.review_area === "drawing_area" && window.RuleEditorApi?.applyDrawingCondition) {
      const condition = buildFillCondition(result, card);
      if (condition) {
        window.RuleEditorApi.ensureDrawingRuleBody?.(card);
        window.RuleEditorApi.refreshTargetTypeField?.(card);
        window.RuleEditorApi.applyDrawingCondition(card, condition, partial);
        const dimId = condition.dimensionType || card.querySelector(".sel-target-type")?.value;
        const selTarget = card.querySelector(".sel-target-type");
        if (selTarget && dimId && [...selTarget.options].some((o) => o.value === dimId)) {
          selTarget.value = dimId;
        }
      }
    } else if (result.textCondition && window.TextRuleEditor?.applyTextCondition) {
      if (window.TextRuleEditor.syncCardVisibility) {
        window.TextRuleEditor.syncCardVisibility(card);
      }
      window.TextRuleEditor.applyTextCondition(card, result.textCondition, partial);
    }
  }

  function getNlGate(card) {
    return card?.dataset?.nlGate || GATE.NONE;
  }

  function setNlGate(card, gate) {
    if (!card) return;
    card.dataset.nlGate = gate || GATE.NONE;
  }

  function isUnsupportedPreflight(preflight) {
    if (!preflight) return false;
    if (String(preflight.parse_mode || "").trim() === "unsupported") return true;
    if (preflight.nl_only === true) return true;
    if (
      preflight.structured_entry === false &&
      preflight.is_rule_like !== false &&
      preflight.area_consistent !== false
    ) {
      return true;
    }
    return false;
  }

  function setBtnState(btn, { enabled, title = "", label } = {}) {
    if (!btn) return;
    btn.classList.remove("hidden");
    btn.disabled = !enabled;
    btn.title = title || "";
    if (label) btn.textContent = label;
  }

  function getFlow(card) {
    return card?.dataset?.nlFlow || FLOW.DRAFT;
  }

  function setFlow(card, flow) {
    if (!card) return;
    card.dataset.nlFlow = flow;
    syncNlFlowUI(card);
  }

  function getEntryMode(card) {
    return card?.dataset?.entryMode === "structured" ? "structured" : "nl";
  }

  function canSaveNaturalLanguage(card) {
    if (getEntryMode(card) !== "nl") return false;
    const flow = getFlow(card);
    if (flow === FLOW.PARSING || flow === FLOW.VALIDATING) return false;
    if (!isSmartValidateEnabled()) {
      const prompt = card.querySelector(".txt-nl-prompt")?.value?.trim() || "";
      return Boolean(prompt);
    }
    return flow === FLOW.VALIDATE_CONFIRMED;
  }

  function canSaveStructured(card) {
    const mode = getEntryMode(card);
    if (mode === "structured") return true;
    const flow = getFlow(card);
    return mode === "nl" && (flow === FLOW.PARSE_OK || flow === FLOW.PARSE_PARTIAL);
  }

  function getActiveEntryTab(card) {
    if (getEntryMode(card) === "structured") return "structured";
    return card?.dataset?.activeEntryTab === "structured" ? "structured" : "nl";
  }

  function updateSaveButtonLabel(card) {
    syncNlFlowUI(card);
  }

  function syncNlFlowUI(card) {
    if (!card) return;
    const mode = getEntryMode(card);
    const flow = getFlow(card);
    const gate = getNlGate(card);
    const hint = card.querySelector(".nl-flow-hint");
    const parseBtn = card.querySelector(".btn-nl-parse");
    const validateBtn = card.querySelector(".btn-nl-validate");
    const saveNlBtn = card.querySelector(".btn-nl-save-nl");
    const saveStructBtn = card.querySelector(".btn-nl-save-structured");
    const abandonBtns = card.querySelectorAll(".btn-nl-abandon");
    const steps = card.querySelector(".nl-flow-steps");
    const shell = card.querySelector(".rule-entry-shell");
    const preflightOn = isPreflightToStructuredEnabled();
    const smartOn = isSmartValidateEnabled();
    shell?.classList.toggle("is-nl-direct", mode === "nl" && !preflightOn);
    shell?.classList.toggle("is-nl-no-smart", mode === "nl" && !smartOn);
    const structuredTab = card.querySelector('.rule-entry-tab[data-entry-tab="structured"]');
    if (structuredTab) {
      structuredTab.classList.toggle("hidden", !preflightOn);
    }
    const busy = flow === FLOW.PARSING || flow === FLOW.VALIDATING;
    const flowBeforeValidate = card.dataset.nlFlowBeforeValidate || "";
    const onStructuredResult =
      preflightOn &&
      (flow === FLOW.PARSE_OK ||
        flow === FLOW.PARSE_PARTIAL ||
        (flow === FLOW.VALIDATING &&
          (flowBeforeValidate === FLOW.PARSE_OK || flowBeforeValidate === FLOW.PARSE_PARTIAL)));

    if (mode === "structured") {
      if (steps) steps.classList.add("hidden");
      if (hint) {
        hint.textContent = "直接结构化录入：填写条件后保存即可。";
        hint.classList.remove("hidden");
      }
      setBtnState(parseBtn, { enabled: false, title: "结构化录入无需解析" });
      parseBtn?.classList.add("hidden");
      setBtnState(validateBtn, { enabled: false, title: "结构化录入无需智能理解" });
      validateBtn?.classList.add("hidden");
      setBtnState(saveNlBtn, { enabled: false, title: "结构化录入请保存结构化规则" });
      saveNlBtn?.classList.add("hidden");
      abandonBtns.forEach((btn) => btn.classList.add("hidden"));
      if (saveStructBtn) {
        setBtnState(saveStructBtn, {
          enabled: true,
          title: "",
          label: "保存结构化规则",
        });
      }
      return;
    }

    if (steps) {
      steps.classList.remove("hidden");
      // 关闭预检：隐藏「预检与解析」步骤
      steps.querySelectorAll("[data-flow-step='parse'], .nl-flow-arrow-parse").forEach((el) => {
        el.classList.toggle("hidden", !preflightOn);
      });
      // 关闭智能理解：隐藏「智能理解」步骤；开启且关闭预检时显示
      const showUnderstandStep = !preflightOn && smartOn;
      const understandStep = steps.querySelector("[data-flow-step='understand']");
      if (understandStep) {
        understandStep.classList.toggle("hidden", !showUnderstandStep);
      }
      steps.querySelectorAll(".nl-flow-arrow-understand").forEach((el) => {
        el.classList.toggle("hidden", !showUnderstandStep);
      });
      const saveStep = steps.querySelector("[data-flow-step='save']");
      if (saveStep) {
        if (!preflightOn && !smartOn) {
          saveStep.textContent = "② 保存自然语言规则";
        } else if (!preflightOn) {
          saveStep.textContent = "③ 保存自然语言规则";
        } else {
          saveStep.textContent = "③ 保存（结构化或理解后的自然语言）";
        }
      }
    }
    steps?.querySelectorAll("[data-flow-step]").forEach((el) => {
      const step = el.dataset.flowStep;
      if (!preflightOn && !smartOn) {
        el.classList.toggle("is-active", step === "draft" || step === "save");
        el.classList.toggle("is-done", false);
        return;
      }
      if (!preflightOn) {
        el.classList.toggle(
          "is-active",
          (step === "draft" && (flow === FLOW.DRAFT || flow === FLOW.VALIDATING)) ||
            (step === "understand" &&
              (flow === FLOW.VALIDATING || flow === FLOW.VALIDATE_CONFIRMED)) ||
            (step === "save" && flow === FLOW.VALIDATE_CONFIRMED)
        );
        el.classList.toggle(
          "is-done",
          (step === "draft" && flow !== FLOW.DRAFT) ||
            (step === "understand" && flow === FLOW.VALIDATE_CONFIRMED)
        );
        return;
      }
      el.classList.toggle(
        "is-active",
        (step === "draft" && (flow === FLOW.DRAFT || flow === FLOW.PARSING)) ||
          (step === "parse" &&
            (flow === FLOW.PARSE_OK ||
              flow === FLOW.PARSE_PARTIAL ||
              flow === FLOW.PARSE_FAILED ||
              flow === FLOW.VALIDATING ||
              flow === FLOW.VALIDATE_CONFIRMED)) ||
          (step === "save" &&
            (flow === FLOW.PARSE_OK ||
              flow === FLOW.PARSE_PARTIAL ||
              flow === FLOW.VALIDATE_CONFIRMED ||
              (!smartOn && flow === FLOW.DRAFT)))
      );
      el.classList.toggle("is-done", step === "draft" && flow !== FLOW.DRAFT && flow !== FLOW.PARSING);
    });

    let hints;
    if (!preflightOn && !smartOn) {
      hints = {
        [FLOW.DRAFT]: "直接录入自然语言：填写规则后即可「保存自然语言规则」。",
        [FLOW.PARSING]: "正在预检/解析，请稍候…",
        [FLOW.PARSE_OK]: "可保存自然语言规则。",
        [FLOW.PARSE_PARTIAL]: "可保存自然语言规则。",
        [FLOW.PARSE_FAILED]: "可保存自然语言规则。",
        [FLOW.VALIDATING]: "正在智能理解，请稍候…",
        [FLOW.VALIDATE_CONFIRMED]: "可以「保存自然语言规则」。",
      };
    } else if (!preflightOn) {
      hints = {
        [FLOW.DRAFT]:
          "直接录入自然语言：填写规则后点击「智能理解」，确认后即可「保存自然语言规则」。",
        [FLOW.PARSING]: "正在预检/解析，请稍候…",
        [FLOW.PARSE_OK]: "解析成功（当前已关闭预检转结构化，请改用智能理解后保存自然语言）。",
        [FLOW.PARSE_PARTIAL]: "部分解析（当前已关闭预检转结构化，请改用智能理解后保存自然语言）。",
        [FLOW.PARSE_FAILED]: "可「智能理解」后保存为自然语言规则。",
        [FLOW.VALIDATING]: "正在智能理解，请稍候…",
        [FLOW.VALIDATE_CONFIRMED]:
          "已确认智能理解结果，可以「保存自然语言规则」。修改文本后需重新智能理解。",
      };
    } else {
      hints = {
        [FLOW.DRAFT]: smartOn
          ? `点击「${PARSE_PIPELINE_BTN}」打开预检→解析弹窗。预检通过后才会解析；解析成功可保存结构化，失败可走智能理解后保存自然语言。`
          : `点击「${PARSE_PIPELINE_BTN}」打开预检→解析弹窗；也可直接「保存自然语言规则」。`,
        [FLOW.PARSING]: "正在预检/解析，请稍候…",
        [FLOW.PARSE_OK]:
          "解析成功。可「保存结构化规则」，也可「智能理解」后改存自然语言；或「放弃」回到自然语言后重新解析。",
        [FLOW.PARSE_PARTIAL]:
          "已部分解析并回填。请补全后「保存结构化规则」，也可「智能理解」后改存自然语言，或「放弃」返回。",
        [FLOW.PARSE_FAILED]:
          gate === GATE.PREFLIGHT_BLOCKED
            ? `预检未通过。请根据弹窗提示修改规则后重新「${PARSE_PIPELINE_BTN}」。`
            : gate === GATE.UNSUPPORTED
              ? smartOn
                ? "当前区域/类型暂不支持结构化。可「智能理解」后保存为自然语言规则。"
                : "当前区域/类型暂不支持结构化。可直接「保存自然语言规则」。"
              : smartOn
                ? `未能解析为完整结构化规则。可「智能理解」后保存自然语言，或修改后重新「${PARSE_PIPELINE_BTN}」。`
                : `未能解析为完整结构化规则。可直接「保存自然语言规则」，或修改后重新「${PARSE_PIPELINE_BTN}」。`,
        [FLOW.VALIDATING]: "正在智能理解，请稍候…",
        [FLOW.VALIDATE_CONFIRMED]:
          "已确认智能理解结果，可以「保存自然语言规则」。修改文本或区域后需重新解析。",
      };
    }
    if (hint) {
      hint.textContent = hints[flow] || hints[FLOW.DRAFT];
      hint.classList.remove("hidden");
    }

    // 解析成功/部分成功：隐藏「预检与解析」「保存自然语言」；保留「智能理解」+ 放弃/存结构化
    if (onStructuredResult) {
      parseBtn?.classList.add("hidden");
      saveNlBtn?.classList.add("hidden");
      if (!smartOn) {
        validateBtn?.classList.add("hidden");
      } else {
        setBtnState(validateBtn, {
          enabled: !busy,
          title: busy ? "请等待当前操作完成" : "",
          label: flow === FLOW.VALIDATING ? "理解中…" : "智能理解",
        });
        validateBtn?.classList.remove("hidden");
      }
      abandonBtns.forEach((btn) => {
        btn.classList.remove("hidden");
        btn.disabled = busy;
        btn.title = busy ? "请等待当前操作完成" : "";
      });
      if (saveStructBtn) {
        setBtnState(saveStructBtn, {
          enabled: !busy,
          title:
            flow === FLOW.PARSE_PARTIAL
              ? "请先补全结构化字段后再保存"
              : "",
          label: "保存结构化规则",
        });
      }
      return;
    }

    // 解析按钮（关闭预检转结构化时始终隐藏）
    if (!preflightOn) {
      parseBtn?.classList.add("hidden");
      setBtnState(parseBtn, { enabled: false, title: "已关闭规则预检转结构化" });
    } else {
      parseBtn?.classList.remove("hidden");
      let parseEnabled = !busy;
      let parseTitle = "";
      if (busy) parseTitle = flow === FLOW.PARSING ? "正在预检/解析中…" : "正在智能理解中…";
      setBtnState(parseBtn, {
        enabled: parseEnabled,
        title: parseTitle,
        label: flow === FLOW.PARSING ? PARSE_PIPELINE_BTN_BUSY : PARSE_PIPELINE_BTN,
      });
    }

    // 智能理解
    if (!smartOn) {
      validateBtn?.classList.add("hidden");
      setBtnState(validateBtn, { enabled: false, title: "已关闭智能理解" });
    } else {
      let understandEnabled = false;
      let understandTitle = "";
      if (busy) {
        understandTitle = flow === FLOW.VALIDATING ? "正在智能理解中…" : "请等待当前操作完成";
      } else if (preflightOn && gate === GATE.PREFLIGHT_BLOCKED) {
        understandTitle = "预检未通过，请修改规则并重新解析后再进行智能理解";
      } else if (preflightOn && flow === FLOW.DRAFT) {
        understandTitle = "请先完成规则预检与解析";
      } else if (
        (!preflightOn && (flow === FLOW.DRAFT || flow === FLOW.VALIDATE_CONFIRMED)) ||
        flow === FLOW.PARSE_FAILED ||
        flow === FLOW.VALIDATE_CONFIRMED ||
        gate === GATE.UNSUPPORTED
      ) {
        understandEnabled = true;
      } else {
        understandTitle = "当前状态不可进行智能理解";
      }
      setBtnState(validateBtn, {
        enabled: understandEnabled,
        title: understandTitle,
        label: flow === FLOW.VALIDATING ? "理解中…" : "智能理解",
      });
      validateBtn?.classList.remove("hidden");
    }

    // 保存自然语言
    const hasPrompt = Boolean(card.querySelector(".txt-nl-prompt")?.value?.trim());
    let saveNlEnabled = false;
    let saveNlTitle = "";
    if (busy) {
      saveNlTitle = "请等待当前操作完成";
    } else if (!smartOn) {
      saveNlEnabled = hasPrompt;
      saveNlTitle = hasPrompt ? "" : "请先输入自然语言规则";
    } else if (preflightOn && gate === GATE.PREFLIGHT_BLOCKED) {
      saveNlTitle = "预检未通过，请修改规则并重新解析";
    } else if (flow === FLOW.VALIDATE_CONFIRMED) {
      saveNlEnabled = true;
    } else {
      saveNlTitle = "请先完成「智能理解」并确认后再保存自然语言规则";
    }
    setBtnState(saveNlBtn, {
      enabled: saveNlEnabled,
      title: saveNlTitle,
      label: "保存自然语言规则",
    });
    saveNlBtn?.classList.remove("hidden");

    // 放弃：仅结构化结果页显示（上方已处理）
    abandonBtns.forEach((btn) => {
      btn.classList.add("hidden");
      btn.disabled = true;
    });
    if (saveStructBtn) {
      saveStructBtn.classList.add("hidden");
      saveStructBtn.disabled = true;
    }
  }

  function resetNlDraft(card, { keepPrompt = true } = {}) {
    lastParseResultByCard.delete(card);
    lastValidateResultByCard.delete(card);
    setParseStatus(card, null);
    setNlGate(card, GATE.NONE);
    const feedback = card.querySelector(".rule-parse-feedback");
    if (feedback) feedback.classList.add("hidden");
    if (!keepPrompt) {
      const ta = card.querySelector(".txt-nl-prompt");
      if (ta) ta.value = "";
    }
    card.classList.remove("is-partial-fill");
    switchEntryView(card, "nl");
    setFlow(card, FLOW.DRAFT);
  }

  function resetNlFlowForForm(card, options = {}) {
    if (!card?.querySelector(".rule-entry-shell")) return;
    resetNlDraft(card, options);
  }

  function abandonParsedStructured(card) {
    if (!confirm("放弃当前解析结果，回到自然语言重新编辑？")) return;
    resetNlDraft(card, { keepPrompt: true });
  }

  function onReviewAreaChanged(card) {
    if (getEntryMode(card) !== "nl") return;
    window.RuleEditorApi?.syncNlSubtypeField?.(card, "");
    const flow = getFlow(card);
    if (flow === FLOW.DRAFT || flow === FLOW.PARSING) {
      syncNlFlowUI(card);
      return;
    }
    resetNlDraft(card, { keepPrompt: true });
  }

  function onTargetTypeChanged(card) {
    if (getEntryMode(card) !== "nl") return;
    window.RuleEditorApi?.syncNlSubtypeField?.(card, "");
    const flow = getFlow(card);
    if (flow === FLOW.DRAFT || flow === FLOW.PARSING) {
      syncNlFlowUI(card);
      return;
    }
    resetNlDraft(card, { keepPrompt: true });
  }

  function onNlPromptChanged(card) {
    if (getEntryMode(card) !== "nl") return;
    const flow = getFlow(card);
    if (flow === FLOW.DRAFT || flow === FLOW.PARSING) {
      syncNlFlowUI(card);
      return;
    }
    resetNlDraft(card, { keepPrompt: true });
  }

  function applyParseResult(card, result) {
    lastParseResultByCard.set(card, result);
    setParseStatus(card, result);

    if (result.review_area) {
      const sel = card.querySelector(".sel-review-area");
      if (sel && sel.value !== result.review_area) {
        sel.value = result.review_area;
        sel.dispatchEvent(new Event("change"));
      }
    }

    const pf = result.preflight || {};
    const auditArea = result.review_area || pf.review_area || "";
    const grain = result.text_audit_grain || pf.text_audit_grain;
    const auditProp = result.text_audit_property || pf.text_audit_property;
    if (
      grain &&
      (auditArea === "title_block" || auditArea === "additional_block")
    ) {
      const grainEl =
        document.getElementById("rule-text-audit-grain") ||
        card.querySelector(".sel-text-audit-grain");
      if (grainEl && grainEl.value !== grain) {
        grainEl.value = grain;
        grainEl.dispatchEvent(new Event("change"));
      }
      if (grain === "item") {
        const propVal = auditProp || "__all__";
        const propEl =
          document.getElementById("rule-text-property") ||
          card.querySelector(".sel-text-property");
        if (propEl && propEl.value !== propVal) {
          propEl.value = propVal;
          propEl.dispatchEvent(new Event("change"));
        }
      }
    }

    syncNlSourcePreview(card);
    syncStructuredParseFeedback(card);

    // 关闭弹窗落结果时再补一次：未选手类型则用预检建议自动填入
    if (!window.RuleEditorApi?.readAnnotationTypeFromCard?.(card)?.value) {
      applySuggestedAnnotationTypeFromPreflight(card, pf);
    }
    if (pf.passed === false) {
      switchEntryView(card, "nl");
      if (isUnsupportedPreflight(pf)) {
        setNlGate(card, GATE.UNSUPPORTED);
      } else {
        setNlGate(card, GATE.PREFLIGHT_BLOCKED);
      }
      setFlow(card, FLOW.PARSE_FAILED);
      return;
    }

    setNlGate(card, GATE.NONE);

    if (isParseSuccess(result)) {
      applyStructuredFill(card, result, { partial: false });
      switchEntryView(card, "structured");
      setFlow(card, FLOW.PARSE_OK);
      return;
    }

    if (isPartialFillable(result)) {
      applyStructuredFill(card, result, { partial: true });
      switchEntryView(card, "structured");
      setFlow(card, FLOW.PARSE_PARTIAL);
      return;
    }

    switchEntryView(card, "nl");
    setFlow(card, FLOW.PARSE_FAILED);
  }

  function buildExampleRow(kind) {
    const row = document.createElement("div");
    row.className = "nl-example-row";
    row.dataset.kind = kind;
    row.innerHTML = `
      <input type="file" class="nl-example-file" accept="image/*" hidden />
      <button type="button" class="btn btn-secondary btn-sm nl-example-pick">选择图片</button>
      <input type="text" class="control nl-example-desc" placeholder="示例说明（可选）" />
      <button type="button" class="btn btn-icon nl-example-remove" title="移除">×</button>
      <div class="nl-example-preview muted sm">未选择图片</div>
    `;
    const fileInput = row.querySelector(".nl-example-file");
    const preview = row.querySelector(".nl-example-preview");
    row.querySelector(".nl-example-pick").addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
      const file = fileInput.files?.[0];
      if (!file) {
        preview.textContent = "未选择图片";
        preview.classList.remove("has-image");
        return;
      }
      preview.textContent = file.name;
      preview.classList.add("has-image");
      row.dataset.fileName = file.name;
    });
    row.querySelector(".nl-example-remove").addEventListener("click", () => row.remove());
    return row;
  }

  function readExamples(card) {
    const examples = { reference: [], positive: [], negative: [] };
    card.querySelectorAll(".nl-example-row").forEach((row) => {
      const kind = row.dataset.kind || "reference";
      const desc = row.querySelector(".nl-example-desc")?.value?.trim() || "";
      const file = row.querySelector(".nl-example-file")?.files?.[0];
      examples[kind].push({
        description: desc,
        file_name: file?.name || row.dataset.fileName || "",
        has_file: Boolean(file),
      });
    });
    return examples;
  }

  function setParseStatus(card, result) {
    const el = card.querySelector(".nl-parse-status");
    if (!el) return;
    el.classList.remove("is-full", "is-partial", "is-none", "hidden");
    if (!result) {
      el.classList.add("hidden");
      el.textContent = "";
      return;
    }
    const effectiveStatus =
      result.status === "full" && result.missing?.length ? "partial" : result.status;
    const map = { full: "is-full", partial: "is-partial", none: "is-none" };
    el.classList.add(map[effectiveStatus] || "is-none");
    const icon =
      effectiveStatus === "full" ? "✓" : effectiveStatus === "partial" ? "!" : "i";
    el.innerHTML = `<span class="nl-parse-icon">${icon}</span><span class="nl-parse-text">${escapeHtml(result.reason || "")}</span>`;
    const missingText = formatParseMissingList(result);
    if (missingText) {
      el.innerHTML += `<span class="nl-parse-missing">待补全：${escapeHtml(missingText)}</span>`;
    }
    if (shouldShowPreflightSuggestions(result)) {
      el.innerHTML += buildPreflightSuggestionsHtml(result);
    }
    const pfMeta = buildPreflightMetaHtml(result.preflight);
    if (pfMeta) {
      el.innerHTML += `<div class="nl-parse-preflight-meta">${pfMeta}</div>`;
    }
    card.dataset.parseStatus = result.status || "";
    if (result.preflight?.dimension_type_id) {
      card.dataset.preflightDimensionType = result.preflight.dimension_type_id;
    } else {
      delete card.dataset.preflightDimensionType;
    }
  }

  function syncNlSourcePreview(card) {
    const preview = card.querySelector(".rule-nl-source-preview");
    const textEl = preview?.querySelector(".nl-source-text");
    const prompt = card.querySelector(".txt-nl-prompt")?.value?.trim() || "";
    if (!preview || !textEl) return;
    if (prompt) {
      textEl.textContent = prompt;
      preview.classList.remove("hidden");
    } else {
      textEl.textContent = "";
      preview.classList.add("hidden");
    }
  }

  function ensureNlSourcePreview(structuredWrap) {
    if (structuredWrap.querySelector(".rule-nl-source-preview")) return;
    const preview = document.createElement("div");
    preview.className = "rule-nl-source-preview hidden";
    preview.innerHTML = `
      <span class="field-label">判定逻辑（原文）</span>
      <div class="nl-source-text" aria-readonly="true"></div>
    `;
    structuredWrap.insertBefore(preview, structuredWrap.firstChild);
  }

  function ensureParseFeedbackPreview(structuredWrap) {
    if (structuredWrap.querySelector(".rule-parse-feedback")) return;
    const block = document.createElement("div");
    block.className = "rule-parse-feedback hidden";
    block.innerHTML = `
      <div class="parse-feedback-section parse-feedback-preflight">
        <span class="field-label">预检结果</span>
        <div class="parse-feedback-body parse-feedback-preflight-body"></div>
      </div>
      <div class="parse-feedback-section parse-feedback-parse">
        <span class="field-label">解析结果</span>
        <div class="parse-feedback-body parse-feedback-parse-body"></div>
      </div>
    `;
    const sourcePreview = structuredWrap.querySelector(".rule-nl-source-preview");
    if (sourcePreview) sourcePreview.after(block);
    else structuredWrap.insertBefore(block, structuredWrap.firstChild);
  }

  function syncStructuredParseFeedback(card) {
    const block = card.querySelector(".rule-parse-feedback");
    if (!block) return;
    const result = lastParseResultByCard.get(card);
    if (!result) {
      block.classList.add("hidden");
      return;
    }

    const preflight = result.preflight || {};
    const preBody = block.querySelector(".parse-feedback-preflight-body");
    const parseBody = block.querySelector(".parse-feedback-parse-body");
    if (!preBody || !parseBody) return;

    const pfPassed = preflight.passed !== false;
    const pfUnsupported = isUnsupportedPreflight(preflight);
    // unsupported：规则校验通过，仅不能结构化——卡片反馈也显示通过
    let pfStatusClass = "is-fail";
    let pfStatusLabel = "未通过";
    if (pfPassed) {
      pfStatusClass = "is-pass";
      pfStatusLabel = "通过";
    } else if (pfUnsupported) {
      pfStatusClass = "is-partial";
      pfStatusLabel = "通过（不支持结构化）";
    }
    let preHtml = `<div class="parse-feedback-status ${pfStatusClass}">${pfStatusLabel}</div>`;
    if (preflight.reason) {
      preHtml += `<div class="parse-feedback-detail">${escapeHtml(preflight.reason)}</div>`;
    }
    preHtml += buildPreflightSuggestionsHtml(result);
    preHtml += buildPreflightMetaHtml(preflight);
    preBody.innerHTML = preHtml;

    const parseStatus = result.status || "none";
    const parseStatusMap = {
      full: { className: "is-pass", label: "完整解析" },
      partial: { className: "is-partial", label: "部分解析" },
      none: { className: "is-fail", label: "未结构化" },
    };
    const parseMeta = parseStatusMap[parseStatus] || parseStatusMap.none;
    let parseHtml = `<div class="parse-feedback-status ${parseMeta.className}">${parseMeta.label}</div>`;
    if (result.reason) {
      parseHtml += `<div class="parse-feedback-detail">${escapeHtml(result.reason)}</div>`;
    }
    const missingText = formatParseMissingList(result);
    if (missingText) {
      parseHtml += `<div class="parse-feedback-meta is-warn">待补全：${escapeHtml(missingText)}</div>`;
    }
    parseBody.innerHTML = parseHtml;

    block.classList.remove("hidden");
  }

  function ensureStructuredSidecars(structuredWrap) {
    ensureNlSourcePreview(structuredWrap);
    ensureParseFeedbackPreview(structuredWrap);
  }

  function switchEntryView(card, tab) {
    if (tab === "structured") {
      const area = card.querySelector(".sel-review-area")?.value || "";
      const structuredOk =
        typeof window.supportsStructuredEntry === "function"
          ? window.supportsStructuredEntry(area)
          : area !== "technical_requirements";
      if (!structuredOk && getEntryMode(card) === "nl") {
        return;
      }
      syncNlSourcePreview(card);
      syncStructuredParseFeedback(card);
    }
    card.querySelectorAll(".rule-entry-tab").forEach((btn) => {
      const active = btn.dataset.entryTab === tab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    card.querySelector(".rule-nl-body")?.classList.toggle("hidden", tab !== "nl");
    card.querySelector(".rule-structured-body")?.classList.toggle("hidden", tab !== "structured");
    card.dataset.activeEntryTab = tab;
    // DI：解析结果页隐藏说明图/正反例，避免与结构化编辑区叠在一起
    if (card.id === "rule-form-card" && card.querySelector(".rule-entry-shell.is-di-form")) {
      if (tab === "structured") {
        card.querySelector("#few-shot-block")?.classList.add("hidden");
        card.querySelector("#reference-block")?.classList.add("hidden");
      } else if (typeof window.syncRuleReviewAreaUI === "function") {
        window.syncRuleReviewAreaUI();
      } else {
        card.querySelector("#reference-block")?.classList.remove("hidden");
      }
    }
    updateSaveButtonLabel(card);
  }

  /** @deprecated 兼容旧名 */
  function switchEntryTab(card, tab) {
    switchEntryView(card, tab);
  }

  function showSmartValidationModal(card) {
    if (!isSmartValidateEnabled()) {
      alert("已关闭「智能理解」。填写自然语言后可直接保存规则。");
      return;
    }
    const prompt = card.querySelector(".txt-nl-prompt")?.value?.trim() || "";
    if (!prompt) {
      alert("请先输入自然语言规则后再进行智能理解");
      return;
    }
    const gate = getNlGate(card);
    const flow = getFlow(card);
    const preflightOn = isPreflightToStructuredEnabled();
    if (preflightOn && gate === GATE.PREFLIGHT_BLOCKED) {
      alert("预检未通过。请根据预检结果修改规则，并重新解析后再进行智能理解。");
      return;
    }
    if (preflightOn && flow === FLOW.DRAFT) {
      alert("请先完成规则预检与解析后再进行智能理解");
      return;
    }
    if (
      !(
        (!preflightOn && (flow === FLOW.DRAFT || flow === FLOW.VALIDATE_CONFIRMED)) ||
        flow === FLOW.PARSE_FAILED ||
        flow === FLOW.PARSE_PARTIAL ||
        flow === FLOW.PARSE_OK ||
        flow === FLOW.VALIDATE_CONFIRMED ||
        gate === GATE.UNSUPPORTED
      )
    ) {
      alert("当前状态不可进行智能理解");
      return;
    }
    const reviewArea = requireReviewArea(card);
    if (!reviewArea) return;
    const dimensionTypeId = requireDrawingTargetType(card, reviewArea);
    if (dimensionTypeId === null) return;

    const modal = document.getElementById("nl-smart-validation-modal");
    if (!modal) return;
    validationTargetCard = card;

    const thinkingEl = modal.querySelector(".nl-validation-thinking");
    const passEl = modal.querySelector(".nl-validation-pass-list");
    const failEl = modal.querySelector(".nl-validation-fail-list");
    const skipEl = modal.querySelector(".nl-validation-skip-list");
    const summaryEl = modal.querySelector(".nl-validation-summary");
    const alertEl = modal.querySelector(".nl-validation-alert");
    const columnsEl = modal.querySelector(".nl-validation-columns");
    const confirmBtn = modal.querySelector(".btn-nl-validation-confirm");

    thinkingEl.innerHTML = `<div class="nl-thinking-line">正在进行智能理解，请稍候…</div>`;
    passEl.innerHTML = "";
    failEl.innerHTML = "";
    if (skipEl) skipEl.innerHTML = "";
    summaryEl.textContent = "";
    if (alertEl) {
      alertEl.className = "nl-validation-alert hidden";
      alertEl.innerHTML = "";
    }
    if (confirmBtn) {
      confirmBtn.classList.add("hidden");
      confirmBtn.disabled = true;
    }
    columnsEl?.classList.remove("is-disabled");
    modal.classList.remove("hidden");
    modal.setAttribute("aria-hidden", "false");

    const flowBeforeValidate = getFlow(card);
    card.dataset.nlFlowBeforeValidate = [
      FLOW.DRAFT,
      FLOW.PARSE_OK,
      FLOW.PARSE_PARTIAL,
      FLOW.PARSE_FAILED,
      FLOW.VALIDATE_CONFIRMED,
    ].includes(flowBeforeValidate)
      ? flowBeforeValidate
      : isPreflightToStructuredEnabled()
        ? FLOW.PARSE_FAILED
        : FLOW.DRAFT;
    setFlow(card, FLOW.VALIDATING);

    const parseContext = lastParseResultByCard.get(card) || null;
    requestSmartValidate(prompt, reviewArea, parseContext, dimensionTypeId)
      .then((result) => {
        lastValidateResultByCard.set(card, result);
        renderSmartValidationContent(modal, result);
        if (getFlow(card) === FLOW.VALIDATING) {
          setFlow(card, card.dataset.nlFlowBeforeValidate || FLOW.PARSE_FAILED);
        }
      })
      .catch((err) => {
        thinkingEl.innerHTML = `<div class="nl-thinking-line">智能理解失败：${escapeHtml(err.message)}</div>`;
        summaryEl.textContent = "无法完成智能理解，请检查服务与 LLM 配置后重试。";
        if (alertEl) {
          alertEl.className = "nl-validation-alert is-error";
          alertEl.innerHTML = `<div class="nl-validation-alert-title">请求失败</div><div>${escapeHtml(err.message)}</div>`;
        }
        if (confirmBtn) confirmBtn.classList.add("hidden");
        setFlow(card, card.dataset.nlFlowBeforeValidate || FLOW.PARSE_FAILED);
      })
      .finally(() => {
        syncNlFlowUI(card);
      });
  }

  function renderExampleList(listEl, examples, kind) {
    if (!listEl) return;
    const badgeMap = { pass: "通过", fail: "不通过", skip: "跳过" };
    const clsMap = { pass: "is-pass", fail: "is-fail", skip: "is-skip" };
    const badge = badgeMap[kind] || "样例";
    const cls = clsMap[kind] || "";
    const items = Array.isArray(examples) ? examples : [];
    if (!items.length) {
      listEl.innerHTML = `<li class="nl-validation-item ${cls}"><div class="nl-validation-sample muted">暂无样例</div></li>`;
      return;
    }
    listEl.innerHTML = items
      .map(
        (ex) => `
        <li class="nl-validation-item ${cls}">
          <span class="nl-validation-badge">${badge}</span>
          <div>
            <div class="nl-validation-label">${escapeHtml(ex.label || "样例")}</div>
            <div class="nl-validation-sample">${escapeHtml(ex.sample || "")}</div>
          </div>
        </li>`
      )
      .join("");
  }

  function renderValidationAlert(alertEl, result) {
    if (!alertEl) return;
    // 智能理解不做校验门禁；仅在有非空建议时作提示展示（正常应为空）
    const suggestions = Array.isArray(result?.suggestions) ? result.suggestions.filter(Boolean) : [];
    if (!suggestions.length) {
      alertEl.className = "nl-validation-alert hidden";
      alertEl.innerHTML = "";
      return;
    }
    alertEl.className = "nl-validation-alert is-warn";
    alertEl.innerHTML = `
      <div class="nl-validation-alert-title">补充说明</div>
      <ul>${suggestions.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>
    `;
  }

  function renderSmartValidationContent(modal, result) {
    const thinkingEl = modal.querySelector(".nl-validation-thinking");
    const passEl = modal.querySelector(".nl-validation-pass-list");
    const failEl = modal.querySelector(".nl-validation-fail-list");
    const skipEl = modal.querySelector(".nl-validation-skip-list");
    const summaryEl = modal.querySelector(".nl-validation-summary");
    const alertEl = modal.querySelector(".nl-validation-alert");
    const columnsEl = modal.querySelector(".nl-validation-columns");
    const confirmBtn = modal.querySelector(".btn-nl-validation-confirm");

    renderValidationAlert(alertEl, result);

    const thinking = Array.isArray(result.thinking) ? result.thinking : [];
    thinkingEl.innerHTML = thinking.length
      ? thinking.map((line) => `<div class="nl-thinking-line">${escapeHtml(line)}</div>`).join("")
      : `<div class="nl-thinking-line">模型未返回思考过程</div>`;

    columnsEl?.classList.remove("is-disabled");
    renderExampleList(passEl, result.pass_examples, "pass");
    renderExampleList(failEl, result.fail_examples, "fail");
    renderExampleList(skipEl, result.skip_examples, "skip");
    summaryEl.textContent =
      result.summary || "已完成智能理解。请确认边界理解无误后，再保存自然语言规则。";
    if (confirmBtn) {
      confirmBtn.classList.remove("hidden");
      confirmBtn.disabled = false;
    }
  }

  function confirmSmartValidation() {
    const card = validationTargetCard;
    const result = card ? lastValidateResultByCard.get(card) : null;
    if (!card || !result) {
      alert("请先完成智能理解后再确认");
      return;
    }
    setFlow(card, FLOW.VALIDATE_CONFIRMED);
    switchEntryView(card, "nl");
    hideSmartValidationModal();
  }

  function hideSmartValidationModal() {
    const modal = document.getElementById("nl-smart-validation-modal");
    if (!modal) return;
    modal.classList.add("hidden");
    modal.setAttribute("aria-hidden", "true");
    validationTargetCard = null;
  }

  function resetParsePipelineModal(modal) {
    pipelinePendingResult = null;
    const banner = modal.querySelector(".nl-parse-pipeline-banner");
    if (banner) {
      banner.className = "nl-parse-pipeline-banner muted sm";
      banner.textContent = "";
    }
    modal.querySelectorAll("[data-pipeline-step]").forEach((el) => {
      el.classList.remove("is-active", "is-done", "is-error");
    });
    const pfStatus = modal.querySelector('[data-role="preflight-status"]');
    const pfDetail = modal.querySelector('[data-role="preflight-detail"]');
    const parseStatus = modal.querySelector('[data-role="parse-status"]');
    const parseDetail = modal.querySelector('[data-role="parse-detail"]');
    if (pfStatus) {
      pfStatus.className = "nl-parse-pipeline-status is-muted";
      pfStatus.textContent = "等待开始…";
    }
    if (pfDetail) pfDetail.innerHTML = "";
    if (parseStatus) {
      parseStatus.className = "nl-parse-pipeline-status is-muted";
      parseStatus.textContent = "等待预检通过…";
    }
    if (parseDetail) parseDetail.innerHTML = "";
  }

  function setPipelineStepState(modal, step, state) {
    const el = modal.querySelector(`[data-pipeline-step="${step}"]`);
    if (!el) return;
    el.classList.remove("is-active", "is-done", "is-error");
    if (state) el.classList.add(state);
  }

  function renderPreflightPanel(modal, preflight) {
    const statusEl = modal.querySelector('[data-role="preflight-status"]');
    const detailEl = modal.querySelector('[data-role="preflight-detail"]');
    const passed = preflight?.passed !== false;
    const unsupported = isUnsupportedPreflight(preflight);
    // unsupported：规则校验已通过，仅不能结构化——展示为「预检通过」，不用「未通过」
    if (statusEl) {
      let statusClass = "is-error";
      let statusText = "预检未通过";
      if (passed) {
        statusClass = "is-ok";
        statusText = "预检通过";
      } else if (unsupported) {
        statusClass = "is-warn";
        statusText = "预检通过（不支持结构化）";
      }
      statusEl.className = `nl-parse-pipeline-status ${statusClass}`;
      statusEl.textContent = statusText;
    }
    let html = "";
    if (preflight?.reason) {
      html += `<div>${escapeHtml(preflight.reason)}</div>`;
    }
    const metaBits = [];
    if (preflight?.dimension_type_label_zh || preflight?.dimension_type_id) {
      metaBits.push(
        `目标类型：${preflight.dimension_type_label_zh || preflight.dimension_type_id}`
      );
    }
    const suggested =
      preflight?.suggested_annotation_type || preflight?.preferred_annotation_type;
    if (suggested?.label_zh || suggested?.value) {
      metaBits.push(`子类型：${suggested.label_zh || suggested.value}`);
    }
    if (preflight?.text_audit_grain === "item") {
      const prop = preflight.text_audit_property;
      metaBits.push(
        prop && prop !== "__all__"
          ? `审核粒度：单字段（${prop}）`
          : "审核粒度：单字段",
      );
    } else if (preflight?.text_audit_grain === "area") {
      metaBits.push("审核粒度：整区");
    }
    if (preflight?.parse_mode) {
      const modeZh =
        {
          simple: "简单参数",
          subtype_enum: "子类型枚举",
          enum_context: "子类型下二级参数",
          unsupported: "不支持结构化",
        }[preflight.parse_mode] || preflight.parse_mode;
      metaBits.push(`解析形态：${modeZh}`);
    }
    if (metaBits.length) {
      html += `<div class="muted sm" style="margin-top:6px">${escapeHtml(metaBits.join(" · "))}</div>`;
    }
    if (Array.isArray(preflight?.suggestions) && preflight.suggestions.length) {
      html += `<ul>${preflight.suggestions
        .map((s) => `<li>${escapeHtml(s)}</li>`)
        .join("")}</ul>`;
    }
    if (detailEl) detailEl.innerHTML = html || "<div class='muted sm'>无更多说明</div>";
  }

  function renderParsePanel(modal, result, { skipped = false, skipReason = "" } = {}) {
    const statusEl = modal.querySelector('[data-role="parse-status"]');
    const detailEl = modal.querySelector('[data-role="parse-detail"]');
    if (skipped) {
      if (statusEl) {
        statusEl.className = "nl-parse-pipeline-status is-muted";
        statusEl.textContent = "已跳过解析";
      }
      if (detailEl) detailEl.innerHTML = `<div>${escapeHtml(skipReason || "预检未通过，未进入解析")}</div>`;
      return;
    }
    const status = result?.status || "none";
    if (statusEl) {
      statusEl.className = `nl-parse-pipeline-status ${
        status === "full" ? "is-ok" : status === "partial" ? "is-warn" : "is-error"
      }`;
      statusEl.textContent =
        status === "full" ? "解析成功" : status === "partial" ? "部分解析成功" : "解析失败";
    }
    let html = "";
    if (result?.reason) html += `<div>${escapeHtml(result.reason)}</div>`;
    const missingText = formatParseMissingList(result);
    if (missingText) {
      html += `<div class="muted sm" style="margin-top:6px">待补全：${escapeHtml(missingText)}</div>`;
    }
    if (detailEl) detailEl.innerHTML = html || "<div class='muted sm'>无更多说明</div>";
  }

  function hideParsePipelineModal() {
    const modal = document.getElementById("nl-parse-pipeline-modal");
    if (!modal) return;
    const card = pipelineTargetCard;
    const pending = pipelinePendingResult;
    modal.classList.add("hidden");
    modal.setAttribute("aria-hidden", "true");
    pipelineTargetCard = null;
    pipelinePendingResult = null;
    if (card && pending) {
      applyParseResult(card, pending);
    } else if (card && getFlow(card) === FLOW.PARSING) {
      setFlow(card, FLOW.DRAFT);
    } else if (card) {
      syncNlFlowUI(card);
    }
  }

  async function runParsePipeline(card) {
    if (!isPreflightToStructuredEnabled()) {
      alert(
        isSmartValidateEnabled()
          ? "已关闭「规则预检转结构化」。请直接使用「智能理解」后保存自然语言规则。"
          : "已关闭「规则预检转结构化」。请直接「保存自然语言规则」。"
      );
      return;
    }
    const prompt = card.querySelector(".txt-nl-prompt")?.value?.trim() || "";
    if (!prompt) {
      alert("请先输入自然语言规则");
      return;
    }
    const reviewArea = requireReviewArea(card);
    if (!reviewArea) return;
    const dimensionTypeId = requireDrawingTargetType(card, reviewArea);
    if (dimensionTypeId === null) return;

    const modal = document.getElementById("nl-parse-pipeline-modal");
    if (!modal) return;
    pipelineTargetCard = card;
    resetParsePipelineModal(modal);
    modal.classList.remove("hidden");
    modal.setAttribute("aria-hidden", "false");
    setFlow(card, FLOW.PARSING);

    const banner = modal.querySelector(".nl-parse-pipeline-banner");
    setPipelineStepState(modal, "preflight", "is-active");
    if (banner) {
      banner.className = "nl-parse-pipeline-banner muted sm";
      banner.textContent = "正在进行规则预检…";
    }
    const pfStatus = modal.querySelector('[data-role="preflight-status"]');
    if (pfStatus) {
      pfStatus.className = "nl-parse-pipeline-status is-muted";
      pfStatus.textContent = "预检进行中…";
    }

    try {
      const annotationType =
        window.RuleEditorApi?.readAnnotationTypeFromCard?.(card) || null;
      const preflight = await requestPreflightNaturalLanguage(
        prompt,
        reviewArea,
        dimensionTypeId || undefined,
        annotationType || undefined,
        collectNlPreflightContext(card),
      );
      if (!annotationType?.value) {
        applySuggestedAnnotationTypeFromPreflight(card, preflight);
      }
      renderPreflightPanel(modal, preflight);

      if (preflight?.passed === false) {
        const unsupported = isUnsupportedPreflight(preflight);
        // unsupported：规则已通过，仅跳过结构化解析；步骤展示为完成而非失败
        setPipelineStepState(modal, "preflight", unsupported ? "is-done" : "is-error");
        setPipelineStepState(modal, "parse", "");
        renderParsePanel(modal, null, {
          skipped: true,
          skipReason: unsupported
            ? "该区域/类型不支持结构化解析，已跳过解析步骤。关闭后可进行智能理解并保存自然语言规则。"
            : "预检未通过，已跳过解析。请修改自然语言规则后重新解析；再次解析前不可进行智能理解。",
        });
        if (banner) {
          banner.className = `nl-parse-pipeline-banner ${unsupported ? "is-warn" : "is-error"}`;
          banner.textContent = unsupported
            ? "预检通过，但该区域/类型不支持结构化。请关闭弹窗后使用「智能理解」并保存自然语言规则。"
            : `预检未通过。请关闭弹窗，按提示修改规则后再次点击「${PARSE_PIPELINE_BTN}」。`;
        }
        pipelinePendingResult = {
          status: "none",
          review_area: reviewArea,
          reason: preflight.reason || (unsupported ? "不支持结构化解析" : "预检未通过"),
          preflight,
        };
        return;
      }

      setPipelineStepState(modal, "preflight", "is-done");
      setPipelineStepState(modal, "parse", "is-active");
      if (banner) {
        banner.className = "nl-parse-pipeline-banner muted sm";
        banner.textContent = "预检通过，正在解析为结构化规则…";
      }
      const parseStatus = modal.querySelector('[data-role="parse-status"]');
      if (parseStatus) {
        parseStatus.className = "nl-parse-pipeline-status is-muted";
        parseStatus.textContent = "解析进行中…";
      }

      const parseContext = collectNlPreflightContext(card);
      const result = await requestParseNaturalLanguage(
        prompt,
        reviewArea,
        dimensionTypeId || undefined,
        preflight,
        parseContext,
      );
      if (!result.preflight) result.preflight = preflight;
      renderParsePanel(modal, result);
      pipelinePendingResult = result;

      const status = result.status || "none";
      setPipelineStepState(
        modal,
        "parse",
        status === "full" ? "is-done" : status === "partial" ? "is-done" : "is-error"
      );
      if (banner) {
        if (status === "full") {
          banner.className = "nl-parse-pipeline-banner is-ok";
          banner.textContent = "解析成功。关闭弹窗后将回填结构化表单。";
        } else if (status === "partial") {
          banner.className = "nl-parse-pipeline-banner is-warn";
          banner.textContent = "部分解析成功。关闭弹窗后将回填已识别字段，请补全后再保存。";
        } else {
          banner.className = "nl-parse-pipeline-banner is-error";
          banner.textContent = "解析失败。关闭弹窗后可进行智能理解，或修改规则后重新解析。";
        }
      }
    } catch (err) {
      setPipelineStepState(modal, "preflight", "is-error");
      if (banner) {
        banner.className = "nl-parse-pipeline-banner is-error";
        banner.textContent = err.message || "预检/解析失败";
      }
      const pfStatusErr = modal.querySelector('[data-role="preflight-status"]');
      if (pfStatusErr) {
        pfStatusErr.className = "nl-parse-pipeline-status is-error";
        pfStatusErr.textContent = "请求失败";
      }
      const pfDetail = modal.querySelector('[data-role="preflight-detail"]');
      if (pfDetail) pfDetail.innerHTML = `<div>${escapeHtml(err.message || "未知错误")}</div>`;
      pipelinePendingResult = {
        status: "none",
        review_area: reviewArea,
        reason: err.message || "预检/解析失败",
      };
      setFlow(card, FLOW.DRAFT);
    } finally {
      if (pipelineTargetCard === card) {
        syncNlFlowUI(card);
      }
    }
  }

  function getModificationSuggestion(card) {
    const el =
      card.querySelector(".rule-shared-suggestion .txt-suggestion") ||
      card.querySelector(".txt-suggestion") ||
      card.querySelector(".txt-suggestion-text");
    return el?.value?.trim() || "";
  }

  function collectExistingSuggestionValue(card) {
    const nodes = card.querySelectorAll(".txt-suggestion, .txt-suggestion-text");
    for (const el of nodes) {
      const v = el.value?.trim();
      if (v) return v;
    }
    return "";
  }

  function dedupeSuggestionBlocks(card) {
    const blocks = Array.from(card.querySelectorAll(".suggestion-block"));
    if (blocks.length <= 1) return;
    const shared = card.querySelector(".rule-shared-suggestion");
    blocks.forEach((b) => {
      if (shared && b === shared) return;
      if (b.classList.contains("rule-shared-suggestion")) return;
      b.remove();
    });
  }

  function ensureSharedSuggestionBlock(shell, card) {
    dedupeSuggestionBlocks(card);

    let block = shell.querySelector(".rule-shared-suggestion");
    if (block) return block;

    const existingValue = collectExistingSuggestionValue(card);
    dedupeSuggestionBlocks(card);

    block = document.createElement("div");
    block.className = "suggestion-block rule-shared-suggestion";
    block.innerHTML = `
      <span class="field-label">修改建议</span>
      <textarea class="txt-suggestion control" placeholder="审核未通过时在报告中固定显示的修改建议"></textarea>
    `;
    if (existingValue) {
      block.querySelector(".txt-suggestion").value = existingValue;
    }
    return block;
  }

  function applyEntryModeLayout(card, mode) {
    const shell = card.querySelector(".rule-entry-shell");
    if (!shell) return;
    shell.classList.toggle("is-direct-structured", mode === "structured");
    shell.classList.toggle("is-nl-flow", mode === "nl");
    const tabs = shell.querySelector(".rule-entry-status-tabs");
    const nlBody = shell.querySelector(".rule-nl-body");
    if (mode === "structured") {
      tabs?.classList.add("hidden");
      nlBody?.classList.add("hidden");
      shell.querySelector(".rule-structured-body")?.classList.remove("hidden");
      shell.querySelector(".rule-nl-source-preview")?.classList.add("hidden");
      shell.querySelector(".rule-parse-feedback")?.classList.add("hidden");
    } else {
      tabs?.classList.remove("hidden");
    }
  }

  function bindNlSaveBar(card, saveBar) {
    saveBar.querySelector(".btn-nl-parse")?.addEventListener("click", () => {
      if (saveBar.querySelector(".btn-nl-parse")?.disabled) return;
      runParsePipeline(card);
    });
    saveBar.querySelector(".btn-nl-validate")?.addEventListener("click", () => {
      if (saveBar.querySelector(".btn-nl-validate")?.disabled) return;
      showSmartValidationModal(card);
    });
    saveBar.querySelectorAll(".btn-nl-abandon").forEach((btn) => {
      btn.addEventListener("click", () => abandonParsedStructured(card));
    });
    saveBar.querySelector(".btn-nl-save-structured")?.addEventListener("click", () => {
      if (saveBar.querySelector(".btn-nl-save-structured")?.disabled) return;
      switchEntryView(card, "structured");
      // 勿用 .btn-save：绘图区条件行里也有同名按钮且无 DI 保存监听
      triggerDiRuleSave();
    });
    saveBar.querySelector(".btn-nl-save-nl")?.addEventListener("click", () => {
      if (saveBar.querySelector(".btn-nl-save-nl")?.disabled) return;
      switchEntryView(card, "nl");
      triggerDiRuleSave();
    });
  }

  function triggerDiRuleSave() {
    if (typeof window.saveDiRuleForm === "function") {
      Promise.resolve(window.saveDiRuleForm()).catch((e) => alert(e?.message || String(e)));
      return;
    }
    document.getElementById("btn-save-rule")?.click();
  }

  function buildFlowChrome() {
    const flowSteps = document.createElement("div");
    flowSteps.className = "nl-flow-steps";
    flowSteps.innerHTML = `
      <span class="nl-flow-step" data-flow-step="draft">① 录入自然语言</span>
      <span class="nl-flow-arrow nl-flow-arrow-parse">→</span>
      <span class="nl-flow-step" data-flow-step="parse">② 预检与解析</span>
      <span class="nl-flow-arrow nl-flow-arrow-understand hidden">→</span>
      <span class="nl-flow-step hidden" data-flow-step="understand">② 智能理解</span>
      <span class="nl-flow-arrow">→</span>
      <span class="nl-flow-step" data-flow-step="save">③ 保存（结构化或理解后的自然语言）</span>
    `;

    const flowHint = document.createElement("p");
    flowHint.className = "nl-flow-hint muted sm";

    const tabsEl = document.createElement("div");
    tabsEl.className = "rule-entry-tabs rule-entry-status-tabs";
    tabsEl.setAttribute("role", "tablist");
    tabsEl.setAttribute("aria-label", "当前编辑视图");
    tabsEl.innerHTML = `
      <button type="button" class="rule-entry-tab active" data-entry-tab="nl" role="tab" aria-selected="true" disabled>自然语言</button>
      <button type="button" class="rule-entry-tab" data-entry-tab="structured" role="tab" aria-selected="false" disabled>结构化结果</button>
    `;

    const saveBar = document.createElement("div");
    saveBar.className = "rule-card-save-bar";
    saveBar.innerHTML = `
      <button type="button" class="btn btn-secondary btn-nl-abandon hidden">放弃，返回自然语言</button>
      <button type="button" class="btn btn-primary btn-nl-save-structured hidden" disabled>保存结构化规则</button>
      <button type="button" class="btn btn-primary btn-nl-parse">规则预检与解析</button>
      <button type="button" class="btn btn-secondary btn-nl-validate">智能理解</button>
      <button type="button" class="btn btn-secondary btn-nl-save-nl" disabled title="请先完成「智能理解」并确认后再保存自然语言规则">保存自然语言规则</button>
    `;
    return { flowSteps, flowHint, tabsEl, saveBar };
  }

  /** 清掉解析回填残留（原文预览 / 预检解析反馈 / 条件编辑器） */
  function clearDiStructuredResiduals(card) {
    if (!card) return;
    lastParseResultByCard.delete(card);
    lastValidateResultByCard.delete(card);
    card.querySelectorAll(".rule-nl-source-preview, .rule-parse-feedback").forEach((el) => el.remove());
    card.querySelector(".rule-text-body")?.remove();
    card.querySelector(".rule-drawing-body")?.remove();
    const host = card.querySelector("#rule-drawing-editor-host");
    if (host) host.innerHTML = "";
    card.classList.remove("is-partial-fill");
    delete card.dataset.nlParseResult;
  }

  /** 拆除 DI NL 壳，恢复卡片 DOM（结构化录入不走 NL enhance） */
  function teardownDiNaturalLanguageShell(card) {
    if (!card) return false;
    const shell = card.querySelector(".rule-entry-shell.is-di-form");
    if (!shell) return false;
    const hint = card.querySelector(".rule-area-hint");
    const metaGrid = card.querySelector(".rule-meta-grid");
    const anchor = hint || metaGrid;
    const nl = shell.querySelector("#rule-nl-body") || shell.querySelector(".rule-nl-body");
    const structured =
      shell.querySelector("#rule-structured-body") || shell.querySelector(".rule-structured-body");
    const saveBar =
      card.querySelector(":scope > .rule-card-save-bar") || shell.querySelector(".rule-card-save-bar");
    const actions = card.querySelector(".actions");
    const cancelBtn =
      saveBar?.querySelector("#btn-cancel-edit") || card.querySelector("#btn-cancel-edit");

    if (nl && anchor) anchor.after(nl);
    else if (nl) card.appendChild(nl);
    if (structured && nl) nl.after(structured);
    else if (structured && anchor) anchor.after(structured);
    else if (structured) card.appendChild(structured);

    if (cancelBtn && actions) {
      const saveRuleBtn = actions.querySelector("#btn-save-rule");
      if (saveRuleBtn) saveRuleBtn.after(cancelBtn);
      else actions.appendChild(cancelBtn);
    }
    saveBar?.remove();
    shell.remove();
    actions?.classList.remove("hidden");
    card.querySelector("#btn-save-rule")?.classList.remove("hidden");
    clearDiStructuredResiduals(card);
    delete card.dataset.nlFlow;
    delete card.dataset.nlGate;
    delete card.dataset.nlFlowBeforeValidate;
    delete card.dataset.activeEntryTab;
    delete card.dataset.nlParseResult;
    return true;
  }

  /** DI #rule-form-card：复用判定逻辑/示例，不加判定逻辑示例提示 */
  function mountDiNaturalLanguageShell(card, mode) {
    if (mode !== "nl") return false;
    const existingNl = card.querySelector("#rule-nl-body") || card.querySelector(".rule-nl-body");
    const existingStructured =
      card.querySelector("#rule-structured-body") || card.querySelector(".rule-structured-body");
    const promptEl = card.querySelector("#rule-prompt") || card.querySelector(".txt-nl-prompt");
    if (!existingNl || !promptEl) return false;

    promptEl.classList.add("txt-nl-prompt", "control");
    existingNl.querySelector(".nl-prompt-hint")?.remove();

    const shell = document.createElement("div");
    shell.className = "rule-entry-shell is-di-form";
    const { saveBar } = buildFlowChrome();

    shell.appendChild(existingNl);
    if (existingStructured) {
      ensureStructuredSidecars(existingStructured);
      shell.appendChild(existingStructured);
    }

    const metaGrid = card.querySelector(".rule-meta-grid");
    const insertAfter = metaGrid?.nextElementSibling?.classList?.contains("rule-area-hint")
      ? metaGrid.nextElementSibling
      : metaGrid;
    if (insertAfter) insertAfter.after(shell);
    else card.appendChild(shell);

    const actions = card.querySelector(".actions");
    const cancelBtn = card.querySelector("#btn-cancel-edit");
    if (actions) {
      actions.before(saveBar);
      // 取消与 NL 操作按钮同一行（靠右）
      if (cancelBtn) saveBar.appendChild(cancelBtn);
      actions.classList.add("hidden");
      card.querySelector("#btn-save-rule")?.classList.add("hidden");
    } else {
      if (cancelBtn) saveBar.appendChild(cancelBtn);
      shell.appendChild(saveBar);
    }

    bindNlSaveBar(card, saveBar);
    promptEl.addEventListener("input", () => onNlPromptChanged(card));

    applyEntryModeLayout(card, mode);
    if (mode === "nl") {
      setFlow(card, FLOW.DRAFT);
      switchEntryView(card, "nl");
    } else {
      card.dataset.nlFlow = FLOW.DRAFT;
      switchEntryView(card, "structured");
      syncNlFlowUI(card);
    }
    return true;
  }

  function mountNaturalLanguageBody(card, entryMode) {
    const mode = entryMode === "structured" ? "structured" : "nl";
    card.dataset.entryMode = mode;

    if (card.querySelector(".rule-entry-shell")) {
      const shell = card.querySelector(".rule-entry-shell");
      dedupeSuggestionBlocks(card);
      const structuredWrap = shell.querySelector(".rule-structured-body");
      if (structuredWrap) ensureStructuredSidecars(structuredWrap);
      if (shell && !shell.querySelector(".rule-shared-suggestion") && !shell.classList.contains("is-di-form")) {
        const sharedSuggestion = ensureSharedSuggestionBlock(shell, card);
        const saveBar = shell.querySelector(".rule-card-save-bar");
        if (saveBar) saveBar.before(sharedSuggestion);
        else shell.appendChild(sharedSuggestion);
      }
      applyEntryModeLayout(card, mode);
      syncNlFlowUI(card);
      const saveRuleBtn = card.querySelector("#btn-save-rule");
      if (shell.classList.contains("is-di-form") && saveRuleBtn) {
        saveRuleBtn.classList.toggle("hidden", mode === "nl");
      }
      return;
    }

    if (card.id === "rule-form-card" && mountDiNaturalLanguageShell(card, mode)) {
      return;
    }

    const shell = document.createElement("div");
    shell.className = "rule-entry-shell";
    const { flowSteps, flowHint, tabsEl, saveBar } = buildFlowChrome();

    const nlBody = document.createElement("div");
    nlBody.className = "rule-nl-body";
    nlBody.innerHTML = `
      <div class="nl-prompt-block">
        <div class="nl-prompt-head">
          <span class="field-label">判定逻辑</span>
        </div>
        <textarea class="txt-nl-prompt control" rows="4" placeholder="请输入自然语言审核要求"></textarea>
        <div class="nl-parse-status hidden" aria-live="polite"></div>
      </div>
      <details class="nl-examples-details">
        <summary>示例图片（可选，帮助说明规则）</summary>
        <div class="nl-examples-grid">
          <div class="nl-example-section">
            <div class="nl-example-section-head">
              <span>说明图</span>
              <button type="button" class="btn btn-secondary btn-sm btn-add-nl-example" data-kind="reference">+ 添加</button>
            </div>
            <div class="nl-example-rows" data-kind="reference"></div>
          </div>
          <div class="nl-example-section">
            <div class="nl-example-section-head">
              <span>正例</span>
              <button type="button" class="btn btn-secondary btn-sm btn-add-nl-example" data-kind="positive">+ 添加</button>
            </div>
            <div class="nl-example-rows" data-kind="positive"></div>
          </div>
          <div class="nl-example-section">
            <div class="nl-example-section-head">
              <span>反例</span>
              <button type="button" class="btn btn-secondary btn-sm btn-add-nl-example" data-kind="negative">+ 添加</button>
            </div>
            <div class="nl-example-rows" data-kind="negative"></div>
          </div>
        </div>
      </details>
    `;

    const structuredWrap = document.createElement("div");
    structuredWrap.className = "rule-structured-body hidden";
    ensureStructuredSidecars(structuredWrap);
    const drawingBody = card.querySelector(".rule-drawing-body");
    const textBody = card.querySelector(".rule-text-body");
    if (drawingBody) structuredWrap.appendChild(drawingBody);
    if (textBody) structuredWrap.appendChild(textBody);

    const sharedSuggestion = ensureSharedSuggestionBlock(shell, card);

    shell.appendChild(flowSteps);
    shell.appendChild(flowHint);
    shell.appendChild(tabsEl);
    shell.appendChild(nlBody);
    shell.appendChild(structuredWrap);
    shell.appendChild(sharedSuggestion);
    shell.appendChild(saveBar);

    const metaGrid = card.querySelector(".rule-meta-grid");
    const insertAfter = metaGrid?.nextElementSibling?.classList?.contains("rule-area-hint")
      ? metaGrid.nextElementSibling
      : metaGrid;
    if (insertAfter) insertAfter.after(shell);
    else card.appendChild(shell);

    bindNlSaveBar(card, saveBar);

    nlBody.querySelectorAll(".btn-add-nl-example").forEach((btn) => {
      btn.addEventListener("click", () => {
        const kind = btn.dataset.kind;
        const container = nlBody.querySelector(`.nl-example-rows[data-kind="${kind}"]`);
        container?.appendChild(buildExampleRow(kind));
      });
    });

    const promptEl = nlBody.querySelector(".txt-nl-prompt");
    promptEl?.addEventListener("input", () => onNlPromptChanged(card));

    applyEntryModeLayout(card, mode);
    if (mode === "nl") {
      setFlow(card, FLOW.DRAFT);
      switchEntryView(card, "nl");
    } else {
      card.dataset.nlFlow = FLOW.DRAFT;
      switchEntryView(card, "structured");
      syncNlFlowUI(card);
    }
  }

  function buildNaturalLanguagePayload(card, meta) {
    const prompt = card.querySelector(".txt-nl-prompt")?.value?.trim() || "";
    if (!prompt) return null;
    const suggestion = getModificationSuggestion(card);
    const payload = {
      audit_prompt: prompt,
      few_shot_examples: readExamples(card),
    };
    if (meta.review_area === "drawing_area" && meta.dimension_type) {
      payload.dimensionType = meta.dimension_type;
    }
    const annotationType =
      meta.annotation_type ||
      window.RuleEditorApi?.readAnnotationTypeFromCard?.(card) ||
      null;
    if (annotationType?.value) {
      payload.annotationType = annotationType;
    }
    return {
      rule_category: "natural_language",
      name: meta.name || prompt.slice(0, 40),
      review_area: meta.review_area,
      drawing_formats: meta.drawing_formats,
      rule_source: meta.rule_source,
      severity: meta.severity,
      text_audit_grain: meta.text_audit_grain || "area",
      property: meta.property || "",
      modification_suggestion: suggestion,
      enabled: true,
      payload,
    };
  }

  function enhanceRuleCard(card, options = {}) {
    const entryMode = options.entryMode || card.dataset.entryMode || "nl";
    if (entryMode === "structured" && card.id === "rule-form-card") {
      teardownDiNaturalLanguageShell(card);
      card.dataset.entryMode = "structured";
      return;
    }
    mountNaturalLanguageBody(card, entryMode);
  }

  function initModal() {
    bindOverlapConfirmModalOnce();

    const understandModal = document.getElementById("nl-smart-validation-modal");
    if (understandModal && understandModal.dataset.initialized !== "1") {
      understandModal.dataset.initialized = "1";
      understandModal
        .querySelector(".modal-backdrop")
        ?.addEventListener("click", hideSmartValidationModal);
      understandModal
        .querySelectorAll(".btn-nl-validation-close")
        .forEach((btn) => btn.addEventListener("click", hideSmartValidationModal));
      understandModal
        .querySelector(".btn-nl-validation-confirm")
        ?.addEventListener("click", confirmSmartValidation);
    }

    const parseModal = document.getElementById("nl-parse-pipeline-modal");
    if (parseModal && parseModal.dataset.initialized !== "1") {
      parseModal.dataset.initialized = "1";
      const onClose = () => hideParsePipelineModal();
      parseModal.querySelector(".modal-backdrop")?.addEventListener("click", onClose);
      parseModal.querySelectorAll(".btn-nl-parse-pipeline-close").forEach((btn) => {
        btn.addEventListener("click", onClose);
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initModal);
  } else {
    initModal();
  }

  window.NlRuleEntry = {
    enhanceRuleCard,
    teardownDiNaturalLanguageShell,
    clearDiStructuredResiduals,
    resetNlFlowForForm,
    requestPreflightNaturalLanguage,
    requestParseNaturalLanguage,
    requestSmartValidate,
    applyParseResult,
    buildNaturalLanguagePayload,
    getModificationSuggestion,
    getActiveEntryTab,
    updateSaveButtonLabel,
    switchEntryTab,
    switchEntryView,
    initModal,
    hideSmartValidationModal,
    canSaveNaturalLanguage,
    canSaveStructured,
    onReviewAreaChanged,
    onTargetTypeChanged,
    getFlow,
    syncNlFlowUI,
    confirmNlOverlapBeforeSave,
    showOverlapConfirm,
    buildOverlapModalModel,
    buildOverlapModalModelFromSections,
    formatScopeLabelZh,
    renderOverlapContentHtml,
    overlapHasIssues,
    requestCheckNlOverlap,
    collectNlOverlapPayloadFromCard,
    collectOverlapPayloadFromSaveBody,
  };
})();
