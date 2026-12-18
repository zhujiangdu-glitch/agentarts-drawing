/**
 * 文本区规则编辑器（标题栏 / 明细栏 / 变更栏 / 附加栏）
 * 规则分为：区域存在性检查 | 字段必填性检查 | 内容检查 | 格式检查
 */
(function () {
  const TEXT_REVIEW_AREAS = new Set(["title_block", "bom", "revisions", "additional_block"]);

  const DEFAULT_RULE_CATEGORIES = [
    { id: "area_existence", label: "区域存在性检查" },
    { id: "field_required", label: "字段必填性检查" },
    { id: "content", label: "内容检查" },
    { id: "format", label: "格式检查" },
  ];

  const DEFAULT_CONTENT_OPERATORS = [
    { id: "eq", label_zh: "等于" },
    { id: "ne", label_zh: "不等于" },
    { id: "contains", label_zh: "包含" },
    { id: "not_contains", label_zh: "不包含" },
  ];

  const DEFAULT_FORMAT_EQ_OPERATORS = [
    { id: "eq", label_zh: "等于" },
    { id: "ne", label_zh: "不等于" },
  ];

  const DEFAULT_FORMAT_CONTAINS_OPERATORS = [
    { id: "contains", label_zh: "包含" },
    { id: "not_contains", label_zh: "不包含" },
  ];

  const SEGMENT_ATTRIBUTE = "segment_left_to_right";

  const DEFAULT_FORMAT_ATTRIBUTE_GROUPS = [
    {
      label: "字符组成",
      items: [{ id: "char_type", label: "字符类型", operatorSet: "contains" }],
    },
    {
      label: "样式与数值",
      items: [
        { id: "font", label: "字体", operatorSet: "eq" },
        { id: "font_size", label: "字高", operatorSet: "eq" },
        { id: "color", label: "颜色", operatorSet: "eq" },
        { id: "decimal_places", label: "小数点位数", operatorSet: "eq" },
      ],
    },
    {
      label: "结构模板",
      items: [{ id: SEGMENT_ATTRIBUTE, label: "格式从左到右", operatorSet: "segment" }],
    },
  ];

  const DEFAULT_CHAR_TYPE_OPTIONS = [
    { value: "chinese", label_zh: "汉字" },
    { value: "uppercase", label_zh: "大写字母" },
    { value: "lowercase", label_zh: "小写字母" },
    { value: "digit", label_zh: "数字" },
    { value: "special", label_zh: "特殊符号" },
    { value: "date", label_zh: "日期" },
  ];

  const DEFAULT_FONT_OPTIONS = [
    { value: "仿宋", label_zh: "仿宋" },
    { value: "宋体", label_zh: "宋体" },
    { value: "黑体", label_zh: "黑体" },
    { value: "楷体", label_zh: "楷体" },
    { value: "Arial", label_zh: "Arial" },
    { value: "Times New Roman", label_zh: "Times New Roman" },
  ];

  const DEFAULT_COLOR_OPTIONS = [
    { value: "#000000", label_zh: "#000000", hex: "#000000" },
    { value: "#ff0000", label_zh: "#ff0000", hex: "#ff0000" },
    { value: "#0000ff", label_zh: "#0000ff", hex: "#0000ff" },
    { value: "#008000", label_zh: "#008000", hex: "#008000" },
  ];

  const DEFAULT_SEGMENT_SEPARATOR_OPTIONS = [
    { value: "---", label_zh: "---" },
    { value: "-", label_zh: "-" },
    { value: "", label_zh: "无" },
    { value: " ", label_zh: "空格" },
    { value: ".", label_zh: "." },
  ];

  let RULE_CATEGORIES = DEFAULT_RULE_CATEGORIES.slice();
  let CONTENT_OPERATORS = DEFAULT_CONTENT_OPERATORS.slice();
  let FORMAT_EQ_OPERATORS = DEFAULT_FORMAT_EQ_OPERATORS.slice();
  let FORMAT_CONTAINS_OPERATORS = DEFAULT_FORMAT_CONTAINS_OPERATORS.slice();
  let FORMAT_ATTRIBUTE_GROUPS = DEFAULT_FORMAT_ATTRIBUTE_GROUPS.map((g) => ({
    ...g,
    items: g.items.map((item) => ({ ...item })),
  }));
  let FORMAT_ATTRIBUTES = FORMAT_ATTRIBUTE_GROUPS.flatMap((g) => g.items);
  let CHAR_TYPE_OPTIONS = DEFAULT_CHAR_TYPE_OPTIONS.slice();
  let FONT_OPTIONS = DEFAULT_FONT_OPTIONS.slice();
  let COLOR_OPTIONS = DEFAULT_COLOR_OPTIONS.slice();
  let SEGMENT_SEPARATOR_OPTIONS = DEFAULT_SEGMENT_SEPARATOR_OPTIONS.slice();
  let MAX_SEGMENT_PARTS = 8;
  let areaLabels = { title_block: "标题栏", bom: "明细栏", revisions: "变更栏", additional_block: "附加栏" };
  let textAuditSchemaVersion = "";
  let textFieldLibraryMeta = null;
  let textFontLibraryMeta = null;
  let textColorLibraryMeta = null;

  const FIELD_VALUE_PREFIX = "field:";
  const ALL_PROPERTIES = "__all__";
  const ALL_PROPERTIES_LABEL = "全部属性";

  function propertyDisplayLabel(prop) {
    return prop === ALL_PROPERTIES ? ALL_PROPERTIES_LABEL : prop;
  }

  function isAllPropertiesValue(value) {
    return value === ALL_PROPERTIES || value === `${FIELD_VALUE_PREFIX}${ALL_PROPERTIES}`;
  }

  function createPropertyOption(label, value, { isAll = false } = {}) {
    const opt = new Option(label, value);
    if (isAll) opt.className = "option-all-properties";
    return opt;
  }

  function syncPropertySelectStyle(sel) {
    if (!sel) return;
    sel.classList.toggle("is-all-selected", isAllPropertiesValue(sel.value));
  }

  function appendPropertyScopeAndFields(
    sel,
    areaId,
    { valueForAll, labelForField, emptyFieldsHint = null, valueForField = (name) => name } = {},
  ) {
    const area = areaLabel(areaId);
    const scopeGroup = document.createElement("optgroup");
    scopeGroup.label = "范围";
    scopeGroup.className = "optgroup-property-scope";
    scopeGroup.appendChild(createPropertyOption(ALL_PROPERTIES_LABEL, valueForAll, { isAll: true }));
    sel.appendChild(scopeGroup);

    const fields = fieldsForArea(areaId);
    if (!fields.length && !emptyFieldsHint) return;

    const fieldGroup = document.createElement("optgroup");
    fieldGroup.label = "字段";
    fieldGroup.className = "optgroup-property-fields";
    if (fields.length) {
      fields.forEach((name) => {
        fieldGroup.appendChild(new Option(labelForField(area, name), valueForField(name)));
      });
    } else {
      const hint = new Option(emptyFieldsHint, "");
      hint.disabled = true;
      fieldGroup.appendChild(hint);
    }
    sel.appendChild(fieldGroup);
  }

  function buildAreaExistenceOptions() {
    return [
      { value: "first_page_table", label: "首页" },
      { value: "every_page_table", label: "每页" },
    ];
  }

  function areaExistenceAssertionLabel(areaId) {
    return `必须包含${areaLabel(areaId)}`;
  }

  function areaExistenceScopeLabel(targetId) {
    if (targetId === "first_page_table") return "首页";
    if (targetId === "every_page_table") return "每页";
    return "";
  }

  function areaExistenceTargetLabel(areaId, targetId) {
    const scope = areaExistenceScopeLabel(targetId);
    const area = areaLabel(areaId);
    return scope ? `${scope} - ${area}` : area;
  }

  function buildFieldRequiredOptions(areaId) {
    const area = areaLabel(areaId);
    const options = [
      {
        value: `${FIELD_VALUE_PREFIX}${ALL_PROPERTIES}`,
        label: ALL_PROPERTIES_LABEL,
        property: ALL_PROPERTIES,
        isAll: true,
      },
    ];
    fieldsForArea(areaId).forEach((name) => {
      options.push({
        value: `${FIELD_VALUE_PREFIX}${name}`,
        label: `${area} - ${name}`,
        property: name,
      });
    });
    return options;
  }

  function appendAreaExistenceOptions(sel) {
    sel.innerHTML = "";
    sel.appendChild(new Option("首页", "first_page_table"));
    sel.appendChild(new Option("每页", "every_page_table"));
  }

  function appendFieldRequiredOptions(sel, areaId) {
    sel.innerHTML = "";
    appendPropertyScopeAndFields(sel, areaId, {
      valueForAll: `${FIELD_VALUE_PREFIX}${ALL_PROPERTIES}`,
      valueForField: (name) => `${FIELD_VALUE_PREFIX}${name}`,
      labelForField: (area, name) => `${area} - ${name}`,
      emptyFieldsHint: "（字段库暂无字段）",
    });
  }

  function parseFieldRequiredValue(value) {
    if (!value || !value.startsWith(FIELD_VALUE_PREFIX)) return null;
    const property = value.slice(FIELD_VALUE_PREFIX.length);
    if (!property) return null;
    return { existence_target: "field_required", property };
  }

  function labelForAreaExistenceValue(value) {
    return buildAreaExistenceOptions().find((o) => o.value === value)?.label || value;
  }

  function syncAreaExistenceAssertion(wrap, areaId) {
    const el = wrap.querySelector(".text-panel-area-existence .text-existence-assertion");
    if (!el) return;
    el.textContent = TEXT_REVIEW_AREAS.has(areaId)
      ? areaExistenceAssertionLabel(areaId)
      : AREA_ASSERTION_LABEL;
  }

  function labelForFieldRequiredValue(areaId, value) {
    if (isAllPropertiesValue(value)) {
      return `${areaLabel(areaId)} - ${ALL_PROPERTIES_LABEL}`;
    }
    return buildFieldRequiredOptions(areaId).find((o) => o.value === value)?.label || value;
  }

  const AREA_ASSERTION_LABEL = "必须包含";
  const FIELD_ASSERTION_LABEL = "必须填写";

  let templateConfig = { fields: {} };
  let templateConfigError = "";

  function mapOperatorList(items) {
    return (items || []).map((o) => ({
      id: o.id,
      label_zh: o.label_zh || o.label || o.id,
    }));
  }

  function mapEnumOptions(items) {
    return (items || []).map((o) => ({
      value: o.value,
      label_zh: o.label_zh || o.label || o.value,
    }));
  }

  function mapStyleLibraryOptions(items, kind) {
    if (kind === "font") {
      return (items || []).map((o) => {
        const name = o.name || o.label_zh || o.value || "";
        return { value: name, label_zh: name };
      }).filter((o) => o.value);
    }
    return (items || []).map((o) => {
      const hex = String(o.hex || o.color || o.value || "").toLowerCase();
      return { value: hex, label_zh: hex, hex };
    }).filter((o) => o.value);
  }

  function applyStyleConfig(data) {
    if (!data) return;
    if (Array.isArray(data.fonts) && data.fonts.length) {
      FONT_OPTIONS = mapStyleLibraryOptions(data.fonts, "font");
    }
    if (Array.isArray(data.colors) && data.colors.length) {
      COLOR_OPTIONS = mapStyleLibraryOptions(data.colors, "color");
    }
    mountedTextBodies.forEach((wrap) => {
      const attrSel = wrap.querySelector(".sel-format-attribute");
      const attributeId = attrSel?.value || "";
      if (attributeId === "font" || attributeId === "color") {
        renderFormatValueWidget(wrap, attributeId);
      }
    });
  }

  function applyTextAuditSchema(doc) {
    if (!doc?.ruleEditor) return;
    const re = doc.ruleEditor;
    textAuditSchemaVersion = doc.version || doc.meta?.version || "";
    textFieldLibraryMeta = doc.fieldLibrary || null;
    textFontLibraryMeta = doc.fontLibrary || null;
    textColorLibraryMeta = doc.colorLibrary || null;

    if (re.areas?.length) {
      areaLabels = {
        title_block: "标题栏",
        bom: "明细栏",
        revisions: "变更栏",
        additional_block: "附加栏",
        technical_requirements: "技术要求",
        ...Object.fromEntries(
          re.areas.map((a) => [a.id, a.label_zh || a.label || a.id]),
        ),
      };
    }
    if (re.ruleCategories?.length) {
      RULE_CATEGORIES = re.ruleCategories.map((c) => ({
        id: c.id,
        label: c.label_zh || c.label || c.id,
      }));
    }
    if (re.contentOperators?.length) {
      CONTENT_OPERATORS = mapOperatorList(re.contentOperators);
    }
    const fmtSets = re.formatOperatorSets || {};
    if (fmtSets.eq?.length) FORMAT_EQ_OPERATORS = mapOperatorList(fmtSets.eq);
    if (fmtSets.contains?.length) FORMAT_CONTAINS_OPERATORS = mapOperatorList(fmtSets.contains);
    if (re.formatAttributes?.length) {
      FORMAT_ATTRIBUTE_GROUPS = re.formatAttributes.map((g) => ({
        label: g.group,
        items: (g.items || []).map((item) => ({
          id: item.id,
          label: item.label_zh || item.label || item.id,
          operatorSet: item.operator_set || item.operatorSet,
        })),
      }));
      FORMAT_ATTRIBUTES = FORMAT_ATTRIBUTE_GROUPS.flatMap((g) => g.items);
      re.formatAttributes.forEach((g) => {
        (g.items || []).forEach((item) => {
          if (item.id === "char_type" && item.options?.length) {
            CHAR_TYPE_OPTIONS = mapEnumOptions(item.options);
          }
        });
      });
    }
    const seg = re.segmentTemplate || {};
    if (seg.max_parts) MAX_SEGMENT_PARTS = Number(seg.max_parts) || MAX_SEGMENT_PARTS;
    if (seg.separator_options?.length) {
      SEGMENT_SEPARATOR_OPTIONS = mapEnumOptions(seg.separator_options);
    }
  }

  async function loadTextAuditSchema() {
    try {
      const res = await fetch("/api/text-rule-editor/schema");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const doc = await res.json();
      if (doc.ok === false) throw new Error(doc.error || "schema error");
      applyTextAuditSchema(doc);
      return doc;
    } catch (_err) {
      return null;
    }
  }

  function isTextReviewArea(areaId) {
    return TEXT_REVIEW_AREAS.has(areaId);
  }

  /** @type {Set<HTMLElement>} */
  const mountedTextBodies = new Set();

  async function loadTemplateConfig() {
    const [configResult, schemaResult, styleResult] = await Promise.allSettled([
      fetch("/api/template-config"),
      fetch("/api/text-rule-editor/schema"),
      fetch("/api/style-config"),
    ]);

    if (configResult.status === "fulfilled") {
      try {
        const res = configResult.value;
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        templateConfig = await res.json();
        templateConfigError = "";
      } catch (err) {
        templateConfig = { fields: {} };
        templateConfigError = err.message || "加载失败";
      }
    } else {
      templateConfig = { fields: {} };
      templateConfigError = configResult.reason?.message || "加载失败";
    }

    if (schemaResult.status === "fulfilled") {
      try {
        const res = schemaResult.value;
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const doc = await res.json();
        if (doc.ok === false) throw new Error(doc.error || "schema error");
        applyTextAuditSchema(doc);
      } catch (_err) {
        /* 保留内置默认值 */
      }
    }

    if (styleResult.status === "fulfilled") {
      try {
        const res = styleResult.value;
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        applyStyleConfig(await res.json());
      } catch (_err) {
        /* 保留 DEFAULT_FONT/COLOR_OPTIONS */
      }
    }

    mountedTextBodies.forEach((wrap) => {
      const card = wrap.closest(".rule-card");
      const areaId = card?.querySelector(".sel-review-area")?.value || "";
      const selCategory = wrap.querySelector(".sel-text-category");
      if (selCategory) {
        const cur = selCategory.value;
        selCategory.innerHTML = "";
        RULE_CATEGORIES.forEach((c) => {
          const opt = new Option(c.label, c.id, false, !c.disabled);
          opt.disabled = Boolean(c.disabled);
          selCategory.appendChild(opt);
        });
        if (cur && RULE_CATEGORIES.some((c) => c.id === cur)) selCategory.value = cur;
      }
      const selContentOp = wrap.querySelector(".sel-content-operator");
      if (selContentOp) {
        const curOp = selContentOp.value;
        selContentOp.innerHTML = "";
        selContentOp.appendChild(new Option("选择运算符", ""));
        CONTENT_OPERATORS.forEach((op) => selContentOp.appendChild(new Option(op.label_zh, op.id)));
        if (curOp && CONTENT_OPERATORS.some((o) => o.id === curOp)) selContentOp.value = curOp;
      }
      initFormatPanel(wrap);
      refreshAreaExistenceSelect(wrap, areaId);
      refreshFieldRequiredSelect(wrap, areaId);
      refreshContentFieldSelect(wrap, areaId);
      refreshFormatFieldSelect(wrap, areaId);
    });
    return templateConfig;
  }

  function fieldsForArea(areaId) {
    return (templateConfig.fields?.[areaId] || []).filter(Boolean);
  }

  function areaLabel(areaId) {
    return areaLabels[areaId] || areaId;
  }

  function nlPropertyFieldHintEl(sel) {
    if (!sel) return null;
    if (sel.id === "rule-text-property") {
      return document.getElementById("rule-text-property-load-hint");
    }
    const field = sel.closest(".col-text-property");
    return field?.querySelector(".nl-property-field-hint") || null;
  }

  function syncNlPropertyFieldHint(sel, areaId) {
    const hint = nlPropertyFieldHintEl(sel);
    if (!hint) return;
    const area = areaId || "title_block";
    const fields = fieldsForArea(area);
    if (fields.length) {
      hint.textContent = "";
      hint.classList.add("hidden");
      hint.classList.remove("fail-text");
      return;
    }
    hint.classList.remove("hidden");
    if (templateConfigError) {
      hint.textContent = `字段库加载失败：${templateConfigError}。请刷新页面或检查配置服务后重试。`;
      hint.classList.add("fail-text");
    } else {
      hint.textContent = `${areaLabel(area)}在配置管理中尚无字段，可先选「全部属性」，或前往配置管理上传模板 / 手动添加字段。`;
      hint.classList.remove("fail-text");
    }
  }

  /** 供自然语言规则：标题栏/附加栏 item 时填充「全部属性 / 字段」下拉 */
  async function fillNlPropertySelect(sel, areaId, selected) {
    if (!sel) return;
    // 防止连续打开多条规则时，上一次异步填充覆盖当前规则的审核字段
    const gen = Number(sel.dataset.nlPropFillGen || 0) + 1;
    sel.dataset.nlPropFillGen = String(gen);
    if (selected != null && String(selected) !== "") {
      const incoming = String(selected);
      const existing = sel.dataset.desiredProperty;
      // 编辑回填已有具体字段时，勿被中间 sync 的「全部属性」冲掉
      const keepExisting =
        existing &&
        existing !== ALL_PROPERTIES &&
        (incoming === ALL_PROPERTIES || incoming === "");
      if (!keepExisting) {
        sel.dataset.desiredProperty = incoming;
      }
    }
    await loadTemplateConfig();
    if (Number(sel.dataset.nlPropFillGen) !== gen) return;
    // 以最新 desiredProperty 为准（中间若又触发 sync，不会被旧请求盖掉）
    let prev =
      (sel.dataset.desiredProperty != null && String(sel.dataset.desiredProperty) !== ""
        ? String(sel.dataset.desiredProperty)
        : null) ||
      (selected != null ? String(selected) : null) ||
      sel.value ||
      ALL_PROPERTIES;
    if (prev.includes(" - ")) {
      const idx = prev.indexOf(" - ");
      const left = prev.slice(0, idx).trim();
      const right = prev.slice(idx + 3).trim();
      if (
        ["title_block", "additional_block", "标题栏", "附加栏"].includes(left) &&
        right
      ) {
        prev = right;
      }
    }
    sel.innerHTML = "";
    appendPropertyScopeAndFields(sel, areaId || "title_block", {
      valueForAll: ALL_PROPERTIES,
      labelForField: (area, name) => `${area} - ${name}`,
      emptyFieldsHint: "（字段库暂无该区域字段，可先选全部属性）",
    });
    if (Number(sel.dataset.nlPropFillGen) !== gen) return;
    const ok = [...sel.options].some((o) => o.value === prev);
    if (ok) {
      sel.value = prev;
    } else if (prev && prev !== ALL_PROPERTIES) {
      // 字段库暂无该 label 时仍保留已存审核字段，避免被回退成「全部属性」
      const area = areaLabel(areaId || "title_block");
      sel.appendChild(new Option(`${area} - ${prev}`, prev));
      sel.value = prev;
    } else {
      sel.value = ALL_PROPERTIES;
    }
    syncPropertySelectStyle(sel);
    syncNlPropertyFieldHint(sel, areaId);
    // 仅当本代填充仍最新、且已落到 desired 时再清除，避免后续 sync 读到空 value 回退成全部属性
    if (
      Number(sel.dataset.nlPropFillGen) === gen &&
      sel.dataset.desiredProperty &&
      sel.value === sel.dataset.desiredProperty
    ) {
      delete sel.dataset.desiredProperty;
    }
    if (!sel._nlPropStyled) {
      sel._nlPropStyled = true;
      sel.addEventListener("change", () => {
        syncPropertySelectStyle(sel);
        // 用户手动改选后以当前值为准
        if (sel.value) sel.dataset.desiredProperty = sel.value;
      });
    }
  }

  function mountTextRuleBody(card) {
    const stale = card.querySelector(".rule-text-body");
    if (
      stale &&
      (!stale.querySelector(".sel-text-category") ||
        !stale.querySelector(".sel-area-existence-target") ||
        !stale.querySelector(".sel-field-required-target") ||
        !stale.querySelector(".sel-content-field") ||
        !stale.querySelector(".sel-format-field"))
    ) {
      stale.remove();
    }
    if (card.querySelector(".rule-text-body")) return;

    const wrap = document.createElement("div");
    wrap.className = "rule-text-body hidden";
    wrap.innerHTML = `
      <div class="text-rule-status muted sm hidden"></div>
      <div class="field col-text-category">
        <span class="field-label">规则分类</span>
        <select class="sel-text-category control"></select>
      </div>
      <div class="text-category-panels">
        <div class="text-panel text-panel-area-existence" data-category="area_existence">
          <div class="text-existence-clause">
            <div class="field col-existence-target">
              <span class="field-label">检查项</span>
              <select class="sel-area-existence-target control"></select>
            </div>
            <span class="text-existence-assertion area-existence-assertion" aria-hidden="true">${AREA_ASSERTION_LABEL}</span>
          </div>
          <p class="text-panel-hint muted sm area-existence-hint">检查页面是否包含该区域；区域存在即可，内容可为空。</p>
        </div>
        <div class="text-panel text-panel-field-required hidden" data-category="field_required">
          <div class="text-existence-clause">
            <div class="field col-existence-target">
              <span class="field-label">检查项</span>
              <select class="sel-field-required-target control sel-property-field"></select>
            </div>
            <span class="text-existence-assertion" aria-hidden="true">${FIELD_ASSERTION_LABEL}</span>
          </div>
          <p class="text-panel-hint muted sm field-required-hint hidden"></p>
        </div>
        <div class="text-panel text-panel-content hidden" data-category="content">
          <div class="text-content-clause">
            <div class="field col-content-field">
              <span class="field-label">字段</span>
              <select class="sel-content-field control sel-property-field"></select>
            </div>
            <div class="field col-content-operator">
              <span class="field-label">运算符</span>
              <select class="sel-content-operator control"></select>
            </div>
            <div class="field col-content-keyword">
              <span class="field-label">关键字</span>
              <input type="text" class="inp-content-keyword control" placeholder="输入关键字" autocomplete="off" />
            </div>
          </div>
          <p class="text-panel-hint muted sm content-fields-hint hidden"></p>
        </div>
        <div class="text-panel text-panel-format hidden" data-category="format">
          <div class="text-format-clause">
            <div class="field col-format-field">
              <span class="field-label">字段</span>
              <select class="sel-format-field control sel-property-field"></select>
            </div>
            <div class="field col-format-attribute">
              <span class="field-label">检查维度</span>
              <select class="sel-format-attribute control"></select>
            </div>
            <div class="field col-format-operator format-attribute-row">
              <span class="field-label">运算符</span>
              <select class="sel-format-operator control"></select>
            </div>
            <div class="field col-format-value format-attribute-row">
              <span class="field-label">期望值</span>
              <div class="format-value-container"></div>
            </div>
          </div>
          <div class="text-format-segment hidden">
            <div class="text-format-segment-meta">
              <div class="field col-segment-count">
                <span class="field-label">段数</span>
                <select class="sel-segment-count control"></select>
              </div>
              <div class="field col-segment-separator">
                <span class="field-label">段间连接符</span>
                <select class="sel-segment-separator control"></select>
              </div>
            </div>
            <div class="text-segment-table-wrap">
              <table class="text-segment-table">
                <thead>
                  <tr>
                    <th>部分</th>
                    <th>位数</th>
                    <th>字符类型</th>
                  </tr>
                </thead>
                <tbody class="text-segment-list"></tbody>
              </table>
            </div>
          </div>
          <p class="text-panel-hint muted sm format-fields-hint hidden"></p>
        </div>
      </div>
    `;

    const structuredWrap = card.querySelector(".rule-structured-body");
    const drawingBody = card.querySelector(".rule-drawing-body");
    if (structuredWrap) {
      structuredWrap.appendChild(wrap);
    } else if (drawingBody) {
      drawingBody.before(wrap);
    } else {
      card.appendChild(wrap);
    }

    const selCategory = wrap.querySelector(".sel-text-category");
    selCategory.innerHTML = "";
    RULE_CATEGORIES.forEach((c) => {
      const opt = new Option(c.label, c.id, false, !c.disabled);
      opt.disabled = Boolean(c.disabled);
      selCategory.appendChild(opt);
    });
    selCategory.value = "area_existence";

    selCategory.addEventListener("change", () => syncCategoryPanels(wrap));

    const selContentOp = wrap.querySelector(".sel-content-operator");
    if (selContentOp) {
      selContentOp.innerHTML = "";
      selContentOp.appendChild(new Option("选择运算符", ""));
      CONTENT_OPERATORS.forEach((op) => selContentOp.appendChild(new Option(op.label_zh, op.id)));
    }

    initFormatPanel(wrap);

    ["sel-field-required-target", "sel-content-field", "sel-format-field"].forEach((cls) => {
      wrap.querySelector(`.${cls}`)?.addEventListener("change", (e) => syncPropertySelectStyle(e.target));
    });

    syncCategoryPanels(wrap);
    mountedTextBodies.add(wrap);
    const areaId = card.querySelector(".sel-review-area")?.value || "";
    refreshAreaExistenceSelect(wrap, areaId);
    refreshFieldRequiredSelect(wrap, areaId);
    refreshContentFieldSelect(wrap, areaId);
    refreshFormatFieldSelect(wrap, areaId);
    updateTextStatus(wrap);
  }

  function syncCategoryPanels(wrap) {
    const cat = wrap.querySelector(".sel-text-category")?.value || "area_existence";
    wrap.querySelectorAll(".text-panel[data-category]").forEach((p) => {
      p.classList.toggle("hidden", p.dataset.category !== cat);
    });
  }

  function refreshAreaExistenceSelect(wrap, areaId) {
    const sel = wrap.querySelector(".sel-area-existence-target");
    if (!sel) return;
    const cur = sel.value;
    if (!TEXT_REVIEW_AREAS.has(areaId)) {
      sel.innerHTML = "";
      sel.appendChild(new Option("请先选择审查区域", ""));
      sel.disabled = true;
      syncAreaExistenceAssertion(wrap, areaId);
      return;
    }
    sel.disabled = false;
    appendAreaExistenceOptions(sel);
    const validValues = buildAreaExistenceOptions().map((o) => o.value);
    if (cur && validValues.includes(cur)) sel.value = cur;
    syncAreaExistenceAssertion(wrap, areaId);
    updateTextStatus(wrap);
  }

  function refreshFieldRequiredSelect(wrap, areaId) {
    const sel = wrap.querySelector(".sel-field-required-target");
    if (!sel) return;
    const cur = sel.value;
    if (!TEXT_REVIEW_AREAS.has(areaId)) {
      sel.innerHTML = "";
      sel.appendChild(new Option("请先选择审查区域", ""));
      sel.disabled = true;
      syncFieldRequiredHint(wrap, areaId);
      return;
    }
    appendFieldRequiredOptions(sel, areaId);
    sel.disabled = false;
    const validValues = buildFieldRequiredOptions(areaId).map((o) => o.value);
    if (cur && validValues.includes(cur)) sel.value = cur;
    syncFieldRequiredHint(wrap, areaId);
    syncPropertySelectStyle(sel);
    updateTextStatus(wrap);
  }

  function syncFieldRequiredHint(wrap, areaId) {
    const hint = wrap.querySelector(".field-required-hint");
    if (!hint) return;
    const fields = fieldsForArea(areaId);
    if (fields.length) {
      hint.classList.add("hidden");
      hint.textContent = "";
      return;
    }
    hint.textContent = templateConfigError
      ? `字段库不可用：${templateConfigError}`
      : "字段库为空，无法配置字段必填性检查。";
    hint.classList.remove("hidden");
  }

  function syncContentFieldsHint(wrap, areaId) {
    const hint = wrap.querySelector(".content-fields-hint");
    const sel = wrap.querySelector(".sel-content-field");
    if (!hint || !sel) return;
    const fields = fieldsForArea(areaId);
    if (fields.length) {
      hint.classList.add("hidden");
      hint.textContent = "";
      return;
    }
    hint.textContent = templateConfigError
      ? `字段库不可用：${templateConfigError}`
      : "字段库为空，无法配置内容检查。";
    hint.classList.remove("hidden");
  }

  function appendPropertyFieldOptions(sel, areaId) {
    sel.innerHTML = "";
    sel.appendChild(new Option("选择字段", ""));
    appendPropertyScopeAndFields(sel, areaId, {
      valueForAll: ALL_PROPERTIES,
      labelForField: (area, name) => `${area} - ${name}`,
    });
  }

  function refreshContentFieldSelect(wrap, areaId) {
    const sel = wrap.querySelector(".sel-content-field");
    if (!sel) return;
    const cur = sel.value;
    if (!TEXT_REVIEW_AREAS.has(areaId)) {
      sel.innerHTML = "";
      sel.appendChild(new Option("请先选择审查区域", ""));
      sel.disabled = true;
      syncContentFieldsHint(wrap, areaId);
      return;
    }
    appendPropertyFieldOptions(sel, areaId);
    sel.disabled = false;
    const fields = fieldsForArea(areaId);
    const valid = [ALL_PROPERTIES, ...fields];
    if (cur && valid.includes(cur)) {
      sel.value = cur;
    }
    syncContentFieldsHint(wrap, areaId);
    syncPropertySelectStyle(sel);
  }

  function getFormatAttributeDef(attributeId) {
    return FORMAT_ATTRIBUTES.find((a) => a.id === attributeId) || null;
  }

  function formatAttributeLabel(attributeId) {
    return getFormatAttributeDef(attributeId)?.label || attributeId;
  }

  function charTypeLabel(value) {
    return CHAR_TYPE_OPTIONS.find((o) => o.value === value)?.label_zh || value;
  }

  function optionLabel(options, value) {
    return options.find((o) => o.value === value)?.label_zh || value;
  }

  function appendFormatAttributeOptions(sel) {
    sel.innerHTML = "";
    sel.appendChild(new Option("选择检查维度", ""));
    FORMAT_ATTRIBUTE_GROUPS.forEach((group) => {
      const og = document.createElement("optgroup");
      og.label = group.label;
      group.items.forEach((item) => og.appendChild(new Option(item.label, item.id)));
      sel.appendChild(og);
    });
  }

  function initFormatPanel(wrap) {
    const selAttr = wrap.querySelector(".sel-format-attribute");
    if (selAttr) {
      appendFormatAttributeOptions(selAttr);
    }

    const selCount = wrap.querySelector(".sel-segment-count");
    if (selCount) {
      selCount.innerHTML = "";
      for (let i = 1; i <= MAX_SEGMENT_PARTS; i += 1) {
        selCount.appendChild(new Option(String(i), String(i)));
      }
      selCount.value = "2";
    }

    const selSep = wrap.querySelector(".sel-segment-separator");
    if (selSep) {
      selSep.innerHTML = "";
      SEGMENT_SEPARATOR_OPTIONS.forEach((o) => selSep.appendChild(new Option(o.label_zh, o.value)));
      selSep.value = "---";
    }

    wrap.querySelector(".sel-format-attribute")?.addEventListener("change", () => onFormatAttributeChange(wrap));
    wrap.querySelector(".sel-segment-count")?.addEventListener("change", () => renderSegmentRows(wrap));
    onFormatAttributeChange(wrap);
  }

  function syncFormatFieldsHint(wrap, areaId) {
    const hint = wrap.querySelector(".format-fields-hint");
    if (!hint) return;
    const fields = fieldsForArea(areaId);
    if (fields.length) {
      hint.classList.add("hidden");
      hint.textContent = "";
      return;
    }
    hint.textContent = templateConfigError
      ? `字段库不可用：${templateConfigError}`
      : "字段库为空，无法配置格式检查。";
    hint.classList.remove("hidden");
  }

  function refreshFormatFieldSelect(wrap, areaId) {
    const sel = wrap.querySelector(".sel-format-field");
    if (!sel) return;
    const cur = sel.value;
    if (!TEXT_REVIEW_AREAS.has(areaId)) {
      sel.innerHTML = "";
      sel.appendChild(new Option("请先选择审查区域", ""));
      sel.disabled = true;
      syncFormatFieldsHint(wrap, areaId);
      return;
    }
    const attributeId = wrap.querySelector(".sel-format-attribute")?.value || "";
    appendPropertyFieldOptions(sel, areaId);
    sel.disabled = false;
    const fields = fieldsForArea(areaId);
    const valid = [ALL_PROPERTIES, ...fields];
    if (cur && valid.includes(cur)) {
      sel.value = cur;
    }
    syncFormatFieldsHint(wrap, areaId);
    syncPropertySelectStyle(sel);
  }

  function onFormatAttributeChange(wrap) {
    const attributeId = wrap.querySelector(".sel-format-attribute")?.value || "";
    const isSegment = attributeId === SEGMENT_ATTRIBUTE;
    wrap.querySelectorAll(".format-attribute-row").forEach((el) => {
      el.classList.toggle("hidden", isSegment);
    });
    wrap.querySelector(".text-format-segment")?.classList.toggle("hidden", !isSegment);
    const card = wrap.closest(".rule-card");
    const areaId = card?.querySelector(".sel-review-area")?.value || "";
    if (areaId) refreshFormatFieldSelect(wrap, areaId);
    if (isSegment) {
      renderSegmentRows(wrap);
      return;
    }
    syncFormatOperatorSelect(wrap, attributeId);
    renderFormatValueWidget(wrap, attributeId);
  }

  function syncFormatOperatorSelect(wrap, attributeId) {
    const sel = wrap.querySelector(".sel-format-operator");
    if (!sel) return;
    const def = getFormatAttributeDef(attributeId);
    const ops =
      def?.operatorSet === "contains"
        ? FORMAT_CONTAINS_OPERATORS
        : def?.operatorSet === "eq"
          ? FORMAT_EQ_OPERATORS
          : [];
    const cur = sel.value;
    sel.innerHTML = "";
    if (!ops.length) {
      sel.appendChild(new Option("—", ""));
      sel.disabled = true;
      return;
    }
    sel.disabled = false;
    sel.appendChild(new Option("选择运算符", ""));
    ops.forEach((op) => sel.appendChild(new Option(op.label_zh, op.id)));
    if (cur && ops.some((o) => o.id === cur)) {
      sel.value = cur;
    } else if (ops.length) {
      sel.value = ops[0].id;
    }
  }

  function fillSelectOptions(sel, options, placeholder) {
    sel.innerHTML = "";
    if (placeholder) sel.appendChild(new Option(placeholder, ""));
    options.forEach((o) => sel.appendChild(new Option(o.label_zh, o.value)));
  }

  function renderFormatValueWidget(wrap, attributeId) {
    const container = wrap.querySelector(".format-value-container");
    if (!container) return;
    container.innerHTML = "";
    if (!attributeId || attributeId === SEGMENT_ATTRIBUTE) {
      container.innerHTML = `<input type="text" class="control is-placeholder" disabled placeholder="—" />`;
      return;
    }
    if (attributeId === "char_type") {
      const box = document.createElement("div");
      box.className = "format-char-type-checks";
      CHAR_TYPE_OPTIONS.forEach((opt) => {
        const label = document.createElement("label");
        label.className = "format-char-type-check";
        const inp = document.createElement("input");
        inp.type = "checkbox";
        inp.value = opt.value;
        label.appendChild(inp);
        label.appendChild(document.createTextNode(opt.label_zh));
        box.appendChild(label);
      });
      container.appendChild(box);
      return;
    }
    if (attributeId === "font") {
      const sel = document.createElement("select");
      sel.className = "sel-format-value control";
      fillSelectOptions(sel, FONT_OPTIONS, "选择字体");
      container.appendChild(sel);
      return;
    }
    if (attributeId === "color") {
      const sel = document.createElement("select");
      sel.className = "sel-format-value control";
      sel.innerHTML = "";
      sel.appendChild(new Option("选择颜色", ""));
      COLOR_OPTIONS.forEach((o) => {
        const opt = new Option(o.label_zh || o.value, o.value);
        sel.appendChild(opt);
      });
      container.appendChild(sel);
      return;
    }
    if (attributeId === "font_size" || attributeId === "decimal_places") {
      const inp = document.createElement("input");
      inp.type = "number";
      inp.min = "0";
      inp.step = "1";
      inp.className = "inp-format-value control";
      inp.placeholder = attributeId === "decimal_places" ? "如 3" : "如 3.5";
      if (attributeId === "decimal_places") inp.step = "1";
      else inp.step = "any";
      container.appendChild(inp);
      return;
    }
    container.innerHTML = `<input type="text" class="control is-placeholder" disabled placeholder="暂不支持" />`;
  }

  function renderSegmentRows(wrap, seedSegments) {
    const tbody = wrap.querySelector(".text-segment-list");
    const countSel = wrap.querySelector(".sel-segment-count");
    if (!tbody || !countSel) return;

    const seeds = Array.isArray(seedSegments)
      ? seedSegments.map((seg) => ({
          length: String(seg?.length ?? 1),
          charType: String(seg?.char_type || seg?.charType || ""),
        }))
      : null;

    if (seeds?.length) {
      const n = Math.max(1, Math.min(MAX_SEGMENT_PARTS, seeds.length));
      countSel.value = String(n);
    }

    const count = Math.max(1, Math.min(MAX_SEGMENT_PARTS, parseInt(countSel.value, 10) || 2));
    countSel.value = String(count);

    const prev = seeds?.length
      ? seeds
      : [...tbody.querySelectorAll(".text-segment-row")].map((row) => ({
          length: row.querySelector(".inp-segment-length")?.value || "1",
          charType: row.querySelector(".sel-segment-char-type")?.value || "",
        }));

    tbody.innerHTML = "";
    for (let i = 0; i < count; i += 1) {
      const tr = document.createElement("tr");
      tr.className = "text-segment-row";
      tr.dataset.index = String(i + 1);
      const tdLabel = document.createElement("td");
      tdLabel.textContent = `第 ${i + 1} 部分`;
      const tdLen = document.createElement("td");
      const inpLen = document.createElement("input");
      inpLen.type = "number";
      inpLen.min = "1";
      inpLen.step = "1";
      inpLen.className = "inp-segment-length control";
      inpLen.value = prev[i]?.length || "1";
      tdLen.appendChild(inpLen);
      const tdType = document.createElement("td");
      const selType = document.createElement("select");
      selType.className = "sel-segment-char-type control";
      fillSelectOptions(selType, CHAR_TYPE_OPTIONS, "选择字符类型");
      if (prev[i]?.charType && CHAR_TYPE_OPTIONS.some((o) => o.value === prev[i].charType)) {
        selType.value = prev[i].charType;
      }
      tdType.appendChild(selType);
      tr.appendChild(tdLabel);
      tr.appendChild(tdLen);
      tr.appendChild(tdType);
      tbody.appendChild(tr);
    }
  }

  function showFormatSegmentPanel(wrap, visible) {
    wrap.querySelectorAll(".format-attribute-row").forEach((el) => {
      el.classList.toggle("hidden", visible);
    });
    wrap.querySelector(".text-format-segment")?.classList.toggle("hidden", !visible);
  }

  function applySegmentCondition(wrap, condition) {
    const selSep = wrap.querySelector(".sel-segment-separator");
    if (selSep && condition.separator !== undefined) {
      selSep.value = condition.separator;
    }
    const segments = Array.isArray(condition.segments) ? condition.segments : [];
    const partCount = condition.part_count || segments.length || 2;
    const selCount = wrap.querySelector(".sel-segment-count");
    if (selCount) {
      selCount.value = String(Math.max(1, Math.min(MAX_SEGMENT_PARTS, partCount)));
    }
    renderSegmentRows(wrap, segments);
  }

  function readFormatCharTypeValues(container) {
    return [...container.querySelectorAll(".format-char-type-checks input:checked")].map((el) => el.value);
  }

  function readFormatCharTypeLabels(values) {
    return values.map((v) => charTypeLabel(v));
  }

  function readFormatAttributeValue(wrap, attributeId) {
    const container = wrap.querySelector(".format-value-container");
    if (!container) return { ok: false, message: "缺少期望值控件" };
    if (attributeId === "char_type") {
      const values = readFormatCharTypeValues(container);
      if (!values.length) return { ok: false, message: "请至少选择一种字符类型" };
      return {
        ok: true,
        value: values,
        value_labels: readFormatCharTypeLabels(values),
      };
    }
    if (attributeId === "font" || attributeId === "color") {
      const sel = container.querySelector(".sel-format-value");
      const value = sel?.value || "";
      if (!value) return { ok: false, message: "请选择期望值" };
      const options = attributeId === "font" ? FONT_OPTIONS : COLOR_OPTIONS;
      return { ok: true, value, value_label: optionLabel(options, value) };
    }
    if (attributeId === "font_size" || attributeId === "decimal_places") {
      const raw = container.querySelector(".inp-format-value")?.value?.trim() || "";
      if (raw === "") return { ok: false, message: "请输入期望值" };
      const num = Number(raw);
      if (!Number.isFinite(num) || num < 0) return { ok: false, message: "请输入有效的非负数值" };
      if (attributeId === "decimal_places" && !Number.isInteger(num)) {
        return { ok: false, message: "小数点位数必须为整数" };
      }
      return { ok: true, value: num };
    }
    return { ok: false, message: "不支持的检查维度" };
  }

  function readSegmentParts(wrap) {
    const rows = [...wrap.querySelectorAll(".text-segment-row")];
    if (!rows.length) return { ok: false, message: "请配置分段格式" };
    const segments = [];
    for (let i = 0; i < rows.length; i += 1) {
      const lengthRaw = rows[i].querySelector(".inp-segment-length")?.value?.trim() || "";
      const charType = rows[i].querySelector(".sel-segment-char-type")?.value || "";
      const length = parseInt(lengthRaw, 10);
      if (!Number.isFinite(length) || length < 1) {
        return { ok: false, message: `第 ${i + 1} 部分位数无效` };
      }
      if (!charType) {
        return { ok: false, message: `请选择第 ${i + 1} 部分的字符类型` };
      }
      segments.push({
        index: i + 1,
        length,
        char_type: { id: charType, label_zh: charTypeLabel(charType) },
      });
    }
    return { ok: true, segments };
  }

  function formatAttributeNaturalLanguage(reviewArea, condition) {
    const area = areaLabel(reviewArea);
    const prop = propertyDisplayLabel(condition.property || "");
    const attrLabel = formatAttributeLabel(condition.attribute);
    const opLabel = condition.operator?.label_zh || "";
    if (condition.attribute === "char_type") {
      const labels = condition.value_labels || (Array.isArray(condition.value) ? condition.value.map(charTypeLabel) : []);
      return `（${area}）中的（${prop}），（${attrLabel}）${opLabel}（${labels.join("；")}）`;
    }
    const valLabel =
      condition.value_label ??
      (condition.value !== undefined && condition.value !== null ? String(condition.value) : "");
    return `（${area}）中的（${prop}），（${attrLabel}）${opLabel}（${valLabel}）`;
  }

  function formatSegmentNaturalLanguage(reviewArea, condition) {
    const area = areaLabel(reviewArea);
    const prop = propertyDisplayLabel(condition.property || "");
    const partCount = condition.part_count || condition.segments?.length || 0;
    const sepLabel =
      condition.separator_label ??
      optionLabel(SEGMENT_SEPARATOR_OPTIONS, condition.separator ?? "") ??
      condition.separator ??
      "";
    const parts = (condition.segments || [])
      .map((seg, idx) => {
        const n = seg.index ?? idx + 1;
        const len = seg.length;
        const typeLabel = seg.char_type?.label_zh || charTypeLabel(seg.char_type?.id || seg.char_type);
        return `第${n}部分（${len}）位（${typeLabel}）`;
      })
      .join("；");
    return `（${area}）中的（${prop}），格式由（${partCount}）部分组成，${parts}；每部分通过（${sepLabel}）连接`;
  }

  function updateTextStatus(wrap) {
    const el = wrap.querySelector(".text-rule-status");
    if (!el) return;
    const fieldSource = textFieldLibraryMeta?.fetch?.demo_proxy || "/api/template-config";
    if (templateConfigError) {
      el.textContent = `字段库加载失败（${fieldSource}）：${templateConfigError}`;
      el.classList.add("is-error");
      el.classList.remove("hidden");
      return;
    }
    el.textContent = "";
    el.classList.remove("is-error");
    el.classList.add("hidden");
  }

  function resolveExistenceLabel(reviewArea, condition) {
    if (condition.target_label) return condition.target_label;
    if (condition.existence_target === "field_required" && condition.property) {
      return `${areaLabel(reviewArea)} - ${propertyDisplayLabel(condition.property)}`;
    }
    if (condition.existence_target === "first_page_table") {
      return `首页 - ${areaLabel(reviewArea)}`;
    }
    if (condition.existence_target === "every_page_table") {
      return `每页 - ${areaLabel(reviewArea)}`;
    }
    return condition.existence_target || "";
  }

  function normalizeCategoryKind(condition) {
    const kind = condition?.condition_kind || condition?.rule_category_group || "";
    const target = condition?.existence_target || "";
    if (kind === "existence") {
      if (target === "field_required") return "field_required";
      if (target === "first_page_table" || target === "every_page_table") return "area_existence";
    }
    return kind || "area_existence";
  }

  function formatNaturalLanguage(reviewArea, condition) {
    const kind = normalizeCategoryKind(condition);
    if (kind === "area_existence") {
      const scope =
        areaExistenceScopeLabel(condition.existence_target) ||
        String(condition.target_label || "").split("-")[0].trim() ||
        "";
      const assertion =
        condition.operator?.label_zh || areaExistenceAssertionLabel(reviewArea);
      return `${scope}${assertion}`;
    }
    if (kind === "field_required") {
      const label = resolveExistenceLabel(reviewArea, condition);
      const assertion = condition.operator?.label_zh || FIELD_ASSERTION_LABEL;
      return `${label}${assertion}`;
    }
    if (condition.rule_category_group === "content" || condition.condition_kind === "content") {
      const area = areaLabel(reviewArea);
      const prop = propertyDisplayLabel(condition.property || "");
      const opLabel =
        condition.operator?.label_zh ||
        CONTENT_OPERATORS.find((o) => o.id === condition.operator)?.label_zh ||
        condition.operator ||
        "";
      const val = condition.value ?? "";
      return `（${area}）中的（${prop}）${opLabel}（${val}）`;
    }
    if (condition.rule_category_group === "format" || condition.condition_kind === "format") {
      if (condition.format_mode === "segment" || condition.attribute === SEGMENT_ATTRIBUTE) {
        return formatSegmentNaturalLanguage(reviewArea, condition);
      }
      return formatAttributeNaturalLanguage(reviewArea, condition);
    }
    return condition.natural_language || "";
  }

  function buildAreaExistenceCondition(wrap, reviewArea) {
    const targetId = wrap.querySelector(".sel-area-existence-target")?.value || "";
    if (targetId !== "first_page_table" && targetId !== "every_page_table") {
      alert("请选择首页或每页");
      return null;
    }
    const assertion = areaExistenceAssertionLabel(reviewArea);
    const condition = {
      schema_version: 1,
      rule_category_group: "area_existence",
      condition_kind: "area_existence",
      existence_target: targetId,
      target_label: areaExistenceTargetLabel(reviewArea, targetId),
      assertion: "must_exist",
      operator: { id: "exists", label_zh: assertion },
    };
    condition.natural_language = formatNaturalLanguage(reviewArea, condition);
    return condition;
  }

  function buildFieldRequiredCondition(wrap, reviewArea) {
    const targetId = wrap.querySelector(".sel-field-required-target")?.value || "";
    const parsed = parseFieldRequiredValue(targetId);
    if (!parsed) {
      alert("请选择字段检查项");
      return null;
    }
    const label = labelForFieldRequiredValue(reviewArea, targetId);
    const condition = {
      schema_version: 1,
      rule_category_group: "field_required",
      condition_kind: "field_required",
      existence_target: "field_required",
      property: parsed.property,
      target_label: label,
      assertion: "must_fill",
      operator: { id: "not_empty", label_zh: FIELD_ASSERTION_LABEL },
    };
    condition.natural_language = formatNaturalLanguage(reviewArea, condition);
    return condition;
  }

  function buildContentCondition(wrap, reviewArea) {
    const property = wrap.querySelector(".sel-content-field")?.value || "";
    const opId = wrap.querySelector(".sel-content-operator")?.value || "";
    const value = wrap.querySelector(".inp-content-keyword")?.value?.trim() || "";

    if (!property) {
      alert("请选择字段");
      return null;
    }
    if (!opId) {
      alert("请选择运算符");
      return null;
    }
    if (!value) {
      alert("请输入关键字");
      return null;
    }

    const op = CONTENT_OPERATORS.find((o) => o.id === opId);
    const area = areaLabel(reviewArea);
    const propLabel =
      property === ALL_PROPERTIES ? ALL_PROPERTIES_LABEL : `${area} - ${property}`;
    const condition = {
      schema_version: 1,
      rule_category_group: "content",
      condition_kind: "content",
      property,
      property_label: propLabel,
      operator: { id: opId, label_zh: op?.label_zh || opId },
      value,
    };
    condition.natural_language = formatNaturalLanguage(reviewArea, condition);
    return condition;
  }

  function buildFormatCondition(wrap, reviewArea) {
    const property = wrap.querySelector(".sel-format-field")?.value || "";
    const attributeId = wrap.querySelector(".sel-format-attribute")?.value || "";
    if (!property) {
      alert("请选择字段");
      return null;
    }
    if (!attributeId) {
      alert("请选择检查维度");
      return null;
    }

    const area = areaLabel(reviewArea);
    const propLabel =
      property === ALL_PROPERTIES ? ALL_PROPERTIES_LABEL : `${area} - ${property}`;

    if (attributeId === SEGMENT_ATTRIBUTE) {
      const separator = wrap.querySelector(".sel-segment-separator")?.value ?? "";
      const partsResult = readSegmentParts(wrap);
      if (!partsResult.ok) {
        alert(partsResult.message);
        return null;
      }
      const condition = {
        schema_version: 1,
        rule_category_group: "format",
        condition_kind: "format",
        format_mode: "segment",
        property,
        property_label: propLabel,
        attribute: SEGMENT_ATTRIBUTE,
        attribute_label: formatAttributeLabel(SEGMENT_ATTRIBUTE),
        part_count: partsResult.segments.length,
        separator,
        separator_label: optionLabel(SEGMENT_SEPARATOR_OPTIONS, separator),
        segments: partsResult.segments,
      };
      condition.natural_language = formatNaturalLanguage(reviewArea, condition);
      return condition;
    }

    const opId = wrap.querySelector(".sel-format-operator")?.value || "";
    if (!opId) {
      alert("请选择运算符");
      return null;
    }
    const valueResult = readFormatAttributeValue(wrap, attributeId);
    if (!valueResult.ok) {
      alert(valueResult.message);
      return null;
    }
    const op =
      (attributeId === "char_type" ? FORMAT_CONTAINS_OPERATORS : FORMAT_EQ_OPERATORS).find((o) => o.id === opId) ||
      CONTENT_OPERATORS.find((o) => o.id === opId);

    const condition = {
      schema_version: 1,
      rule_category_group: "format",
      condition_kind: "format",
      format_mode: "attribute",
      property,
      property_label: propLabel,
      attribute: attributeId,
      attribute_label: formatAttributeLabel(attributeId),
      operator: { id: opId, label_zh: op?.label_zh || opId },
      value: valueResult.value,
    };
    if (valueResult.value_labels) condition.value_labels = valueResult.value_labels;
    if (valueResult.value_label) condition.value_label = valueResult.value_label;
    condition.natural_language = formatNaturalLanguage(reviewArea, condition);
    return condition;
  }

  function buildCondition(card) {
    const wrap = card.querySelector(".rule-text-body");
    const reviewArea = card.querySelector(".sel-review-area")?.value || "";
    const category = wrap?.querySelector(".sel-text-category")?.value || "";

    if (!TEXT_REVIEW_AREAS.has(reviewArea)) {
      alert("请选择标题栏、明细栏、变更栏或附加栏");
      return null;
    }

    if (category === "area_existence") {
      return buildAreaExistenceCondition(wrap, reviewArea);
    }

    if (category === "field_required") {
      return buildFieldRequiredCondition(wrap, reviewArea);
    }

    if (category === "content") {
      return buildContentCondition(wrap, reviewArea);
    }

    if (category === "format") {
      return buildFormatCondition(wrap, reviewArea);
    }

    alert("请选择规则分类");
    return null;
  }

  function buildPayload(card, meta) {
    const condition = buildCondition(card);
    if (!condition) return null;
    const suggestion =
      window.NlRuleEntry?.getModificationSuggestion?.(card) ||
      card.querySelector(".txt-suggestion-text")?.value.trim() ||
      card.querySelector(".txt-suggestion")?.value.trim() ||
      "";
    return {
      rule_category: "structured",
      name: (() => {
        const trimmed = String(meta.name || "").trim();
        if (trimmed) return trimmed;
        const nl = String(condition.natural_language || "").trim();
        return nl || "未命名规则";
      })(),
      review_area: meta.review_area,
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

  function onReviewAreaChange(card) {
    const wrap = card.querySelector(".rule-text-body");
    if (!wrap) return;
    const areaId = card.querySelector(".sel-review-area")?.value || "";
    refreshAreaExistenceSelect(wrap, areaId);
    refreshFieldRequiredSelect(wrap, areaId);
    refreshContentFieldSelect(wrap, areaId);
    refreshFormatFieldSelect(wrap, areaId);
  }

  function isKnownField(areaId, propertyName) {
    if (!propertyName) return false;
    if (propertyName === ALL_PROPERTIES) return true;
    return fieldsForArea(areaId).includes(propertyName);
  }

  function applyFormatCharTypeValues(container, values) {
    if (!container) return;
    const vals = Array.isArray(values) ? values : values != null ? [values] : [];
    container.querySelectorAll(".format-char-type-checks input[type=checkbox]").forEach((cb) => {
      cb.checked = vals.includes(cb.value);
    });
  }

  function applyTextCondition(card, condition, partial = false) {
    const wrap = card.querySelector(".rule-text-body");
    if (!wrap || !condition) return;

    const areaId = card.querySelector(".sel-review-area")?.value || "";
    refreshAreaExistenceSelect(wrap, areaId);
    refreshFieldRequiredSelect(wrap, areaId);
    refreshContentFieldSelect(wrap, areaId);
    refreshFormatFieldSelect(wrap, areaId);

    const kind = normalizeCategoryKind(condition);
    const selCategory = wrap.querySelector(".sel-text-category");
    if (selCategory) {
      selCategory.value = kind;
      selCategory.dispatchEvent(new Event("change"));
    }

    if (kind === "area_existence") {
      const selTarget = wrap.querySelector(".sel-area-existence-target");
      if (selTarget && condition.existence_target) selTarget.value = condition.existence_target;
    } else if (kind === "field_required") {
      const selTarget = wrap.querySelector(".sel-field-required-target");
      if (selTarget && condition.property && isKnownField(areaId, condition.property)) {
        selTarget.value = isAllPropertiesValue(condition.property)
          ? `${FIELD_VALUE_PREFIX}${ALL_PROPERTIES}`
          : `${FIELD_VALUE_PREFIX}${condition.property}`;
      }
    } else if (kind === "content") {
      const selField = wrap.querySelector(".sel-content-field");
      const selOp = wrap.querySelector(".sel-content-operator");
      const inp = wrap.querySelector(".inp-content-keyword");
      if (selField && isKnownField(areaId, condition.property)) selField.value = condition.property;
      if (selOp && condition.operator?.id) selOp.value = condition.operator.id;
      if (inp && condition.value !== undefined) inp.value = condition.value;
    } else if (kind === "format") {
      const selField = wrap.querySelector(".sel-format-field");
      const selAttr = wrap.querySelector(".sel-format-attribute");
      const isSegment =
        condition.format_mode === "segment" || condition.attribute === SEGMENT_ATTRIBUTE;

      if (selField && isKnownField(areaId, condition.property)) selField.value = condition.property;

      if (selAttr && condition.attribute) {
        selAttr.value = condition.attribute;
        if (isSegment) {
          showFormatSegmentPanel(wrap, true);
        } else {
          selAttr.dispatchEvent(new Event("change"));
        }
      }

      if (isSegment) {
        applySegmentCondition(wrap, condition);
      } else {
        const selOp = wrap.querySelector(".sel-format-operator");
        if (selOp && condition.operator?.id) selOp.value = condition.operator.id;
        const valueContainer = wrap.querySelector(".format-value-container");
        if (condition.attribute === "char_type") {
          applyFormatCharTypeValues(valueContainer, condition.value);
        } else {
          const inp = valueContainer?.querySelector("input, select");
          if (inp && condition.value !== undefined) {
            if (inp.multiple) {
              const vals = Array.isArray(condition.value) ? condition.value : [condition.value];
              Array.from(inp.options || []).forEach((opt) => {
                opt.selected = vals.includes(opt.value);
              });
            } else {
              inp.value = Array.isArray(condition.value) ? condition.value.join(",") : condition.value;
            }
          }
        }
      }
    }

    updateTextStatus(wrap);
    card.classList.toggle("is-partial-fill", partial);
  }

  function syncCardVisibility(card) {
    mountTextRuleBody(card);
    const area = card.querySelector(".sel-review-area")?.value || "";
    const isDrawing = area === "drawing_area";
    const isText = TEXT_REVIEW_AREAS.has(area);
    card.querySelector(".rule-drawing-body")?.classList.toggle("hidden", !isDrawing);
    card.querySelector(".rule-text-body")?.classList.toggle("hidden", !isText);
    const hint = card.querySelector(".rule-area-hint");
    if (hint) {
      const supportsStructured =
        typeof window.supportsStructuredEntry === "function"
          ? window.supportsStructuredEntry(area)
          : area !== "technical_requirements";
      const tip =
        !supportsStructured && typeof window.structuredEntryHint === "function"
          ? window.structuredEntryHint(area)
          : !supportsStructured
            ? "当前审查区域建议使用自然语言录入；结构化编辑不可用。"
            : "";
      hint.textContent = tip;
      hint.classList.toggle("hidden", !tip);
    }
    if (isText) onReviewAreaChange(card);
  }

  window.TextRuleEditor = {
    TEXT_REVIEW_AREAS,
    CONTENT_OPERATORS,
    FORMAT_ATTRIBUTES,
    FORMAT_ATTRIBUTE_GROUPS,
    CHAR_TYPE_OPTIONS,
    ALL_PROPERTIES,
    ALL_PROPERTIES_LABEL,
    isTextReviewArea,
    loadTemplateConfig,
    loadTextAuditSchema,
    applyStyleConfig,
    mountTextRuleBody,
    syncCardVisibility,
    onReviewAreaChange,
    buildPayload,
    buildCondition,
    applyTextCondition,
    formatNaturalLanguage,
    fillNlPropertySelect,
    fieldsForArea,
    getTextCondition(rule) {
      const conds = rule?.payload?.conditions;
      if (!Array.isArray(conds) || !conds.length) return null;
      const c = conds[0];
      return c?.condition_kind || c?.rule_category_group ? c : null;
    },
  };
})();
