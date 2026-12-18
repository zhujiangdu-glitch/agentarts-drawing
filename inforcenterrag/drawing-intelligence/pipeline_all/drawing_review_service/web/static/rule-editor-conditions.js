/**
 * 绘图区审核条件编辑器（Schema 驱动，逻辑源自规则编辑器 demo）
 * 依赖服务端 GET /api/rule-editor/schema，无本地 JSON fallback。
 */
(function (global) {
  let config = null;

  const FALLBACK_OPERATORS = [
    { id: "eq", label_zh: "等于", applicable_types: ["number", "integer", "float", "enum", "text"] },
    { id: "ne", label_zh: "不等于", applicable_types: ["number", "integer", "float", "enum", "text"] },
    { id: "contains", label_zh: "包含", applicable_types: ["enum", "text"] },
    { id: "excludes", label_zh: "不包含", applicable_types: ["enum", "text"] },
    { id: "gt", label_zh: "大于", applicable_types: ["number", "integer", "float"] },
    { id: "gte", label_zh: "大于等于", applicable_types: ["number", "integer", "float"] },
    { id: "lt", label_zh: "小于", applicable_types: ["number", "integer", "float"] },
    { id: "lte", label_zh: "小于等于", applicable_types: ["number", "integer", "float"] },
  ];

  const NUMERIC_TYPES = new Set(["number", "integer", "float"]);

  function setSchema(schema) {
    config = schema && typeof schema === "object" ? schema : null;
  }

  function isNumericType(type) {
    return NUMERIC_TYPES.has(type);
  }

  function getParameterTypeDef(type) {
    return config?.ruleEditor?.parameterTypes?.[type] || {};
  }

  function getValueConstraints(param) {
    const typeDef = getParameterTypeDef(param.type);
    const allowNegative = param.allow_negative ?? typeDef.default_allow_negative ?? false;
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
    return { ok: true, value: num };
  }

  function getOperatorDefs() {
    return config?.ruleEditor?.operators?.length ? config.ruleEditor.operators : FALLBACK_OPERATORS;
  }

  function getEditableDimensionTypes() {
    const types = config?.dimensionTypes;
    if (!Array.isArray(types)) return [];
    return types.filter((t) => t && t.id);
  }

  function getLevel1Parameters(dimensionTypeId) {
    const dt = (config?.dimensionTypes || []).find((t) => t.id === dimensionTypeId);
    if (!dt) return [];
    return (dt.parameters || []).filter((p) => p.level === 1);
  }

  function isNoValueOperator(opId) {
    return opId === "empty" || opId === "not_empty";
  }

  function setSelectPlaceholder(sel, placeholder, disabled = true) {
    sel.innerHTML = "";
    sel.appendChild(new Option(placeholder, ""));
    sel.disabled = disabled;
    sel.value = "";
  }

  function setValuePlaceholder(container, placeholder) {
    if (!container) return;
    destroyEnumPicker(container.querySelector(".enum-picker"));
    container.innerHTML = "";
    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "control is-placeholder";
    inp.placeholder = placeholder;
    inp.disabled = true;
    container.appendChild(inp);
  }

  function getActiveAuditParam(card) {
    const dimId = card.querySelector(".sel-dimension")?.value;
    const paramId = card.querySelector(".sel-param")?.value;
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

  function destroyEnumPicker(root) {
    if (!root?._teardown) return;
    root._teardown();
  }

  function createEnumPicker(options, selectedValues = [], pickerConfig = {}) {
    const placeholder =
      typeof pickerConfig === "string" ? pickerConfig : pickerConfig?.placeholder ?? "点击选择";
    const onChange = typeof pickerConfig === "object" && pickerConfig ? pickerConfig.onChange : undefined;
    const selected = new Set(selectedValues);
    const root = document.createElement("div");
    root.className = "enum-picker";

    const trigger = document.createElement("div");
    trigger.className = "enum-picker-trigger";
    trigger.setAttribute("role", "combobox");
    trigger.setAttribute("aria-expanded", "false");
    trigger.tabIndex = 0;

    const chipsEl = document.createElement("div");
    chipsEl.className = "enum-picker-chips";
    const chevron = document.createElement("div");
    chevron.className = "enum-picker-chevron";
    chevron.textContent = "▼";
    const panel = document.createElement("div");
    panel.className = "enum-picker-panel hidden";

    const ac = new AbortController();
    const { signal } = ac;

    function getSelectedList() {
      return options.filter((o) => selected.has(o.value));
    }

    function notifyChange() {
      onChange?.(root.getValues());
    }

    function renderChips() {
      chipsEl.innerHTML = "";
      const list = getSelectedList();
      if (list.length === 0) {
        const ph = document.createElement("span");
        ph.className = "enum-picker-placeholder";
        ph.textContent = placeholder;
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
          btn.addEventListener(
            "click",
            (e) => {
              e.stopPropagation();
              selected.delete(opt.value);
              renderChips();
              renderPanel();
              notifyChange();
            },
            { signal },
          );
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
        row.addEventListener(
          "mousedown",
          (e) => {
            e.preventDefault();
            e.stopPropagation();
          },
          { signal },
        );
        row.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            selected.add(opt.value);
            renderChips();
            renderPanel();
            notifyChange();
          },
          { signal },
        );
        const label = document.createElement("span");
        label.className = "enum-picker-option-label";
        label.textContent = opt.label_zh;
        const addBtn = document.createElement("button");
        addBtn.type = "button";
        addBtn.className = "enum-picker-add-btn";
        addBtn.title = "添加";
        addBtn.textContent = "+";
        addBtn.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            selected.add(opt.value);
            renderChips();
            renderPanel();
            notifyChange();
          },
          { signal },
        );
        row.appendChild(label);
        row.appendChild(addBtn);
        panel.appendChild(row);
      });
    }

    function positionPanel() {
      const rect = trigger.getBoundingClientRect();
      panel.style.position = "fixed";
      panel.style.left = `${Math.max(8, rect.left)}px`;
      panel.style.top = `${rect.bottom + 4}px`;
      panel.style.width = `${Math.max(rect.width, 180)}px`;
      panel.style.right = "auto";
      panel.style.zIndex = "10050";
    }

    function closePanel() {
      root.classList.remove("open");
      panel.classList.add("hidden");
      trigger.setAttribute("aria-expanded", "false");
      if (panel.parentElement === document.body) {
        root.appendChild(panel);
      }
      panel.style.position = "";
      panel.style.left = "";
      panel.style.top = "";
      panel.style.width = "";
      panel.style.right = "";
      panel.style.zIndex = "";
    }

    function openPanel() {
      root.classList.add("open");
      panel.classList.remove("hidden");
      trigger.setAttribute("aria-expanded", "true");
      document.body.appendChild(panel);
      positionPanel();
      renderPanel();
    }

    function togglePanel(e) {
      e.preventDefault();
      e.stopPropagation();
      if (panel.classList.contains("hidden")) openPanel();
      else closePanel();
    }

    trigger.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
    }, { signal });
    trigger.addEventListener("click", togglePanel, { signal });
    trigger.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        togglePanel(e);
      }
      if (e.key === "Escape") closePanel();
    }, { signal });

    document.addEventListener(
      "mousedown",
      (e) => {
        if (root.contains(e.target) || panel.contains(e.target)) return;
        closePanel();
      },
      { signal, capture: true },
    );

    window.addEventListener("resize", closePanel, { signal });
    window.addEventListener(
      "scroll",
      () => {
        if (!panel.classList.contains("hidden")) positionPanel();
      },
      { signal, capture: true },
    );

    trigger.appendChild(chipsEl);
    trigger.appendChild(chevron);
    root.appendChild(trigger);
    root.appendChild(panel);
    renderChips();

    root.getValues = () => [...selected];
    root.getLabels = () => getSelectedList().map((o) => o.label_zh);
    root.setValues = (vals) => {
      selected.clear();
      (vals || []).forEach((v) => selected.add(v));
      renderChips();
      notifyChange();
    };
    root._teardown = () => {
      closePanel();
      ac.abort();
    };
    return root;
  }

  function getEnumOptionsForParam(dimId, param, activeParam) {
    if (param?.kind === "field" && param.type === "enum") {
      return param.options || [];
    }
    const parent = (config?.dimensionTypes || [])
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

  function formatRuleNaturalLanguage(payload) {
    const area = payload.area?.label_zh || "绘图区";
    const dimType = payload.dimensionType?.label_zh || "";
    const scope = area && dimType ? `${area}的${dimType}` : area || dimType;
    const clause = formatConditionClause(
      payload.auditItem?.label_zh,
      payload.operator?.id,
      payload.operator?.label_zh || "",
      formatRuleValueText(payload),
    );
    if (payload.annotationType?.label_zh) {
      return `${scope}，标注类型为${payload.annotationType.label_zh}时，${clause}`;
    }
    return `${scope}，${clause}`;
  }

  function buildRulePayload(card) {
    const dimId = card.querySelector(".sel-dimension")?.value;
    const paramId = card.querySelector(".sel-param")?.value;
    const dt = (config?.dimensionTypes || []).find((t) => t.id === dimId);
    const param = getLevel1Parameters(dimId).find((p) => p.id === paramId);
    const activeParam = getActiveAuditParam(card);
    if (!dt || !param || !activeParam) return null;

    const payload = {
      area: { id: "drawing_area", label_zh: "绘图区" },
      dimensionType: { id: dimId, label_zh: dt.label_zh },
    };

    if (param.kind === "enum_value") {
      payload.annotationType = { id: param.id, label_zh: param.label_zh, value: param.value };
      payload.auditItem = {
        id: activeParam.id,
        label_zh: activeParam.label_zh,
        kind: activeParam.kind,
        level: activeParam.level,
        type: activeParam.type,
      };
    } else {
      payload.auditItem = {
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
    payload.operator = { id: opId, label_zh: op?.label_zh };

    if (!isNoValueOperator(opId)) {
      if (activeParam.type === "enum") {
        const picker = card.querySelector(".enum-picker");
        const values = picker?.getValues?.() || [];
        if (values.length === 0) return null;
        payload.value = values;
        payload.valueLabels = picker.getLabels();
      } else if (isNumericType(activeParam.type)) {
        const raw = card.querySelector(".inp-value")?.value;
        const parsed = parseNumericValue(raw, activeParam);
        if (!parsed.ok) return null;
        payload.value = parsed.value;
        payload.valueConstraints = getValueConstraints(activeParam);
      } else {
        const v = card.querySelector(".inp-value")?.value?.trim();
        if (!v) return null;
        payload.value = v;
      }
    }

    payload.natural_language = formatRuleNaturalLanguage(payload);
    return payload;
  }

  function validateAndBuildPayload(card) {
    const payload = buildRulePayload(card);
    if (payload) return { ok: true, payload };
    const active = getActiveAuditParam(card);
    if (active && isNumericType(active.type)) {
      const raw = card.querySelector(".inp-value")?.value;
      const parsed = parseNumericValue(raw, active);
      if (!parsed.ok) return { ok: false, message: parsed.message };
    }
    return { ok: false, message: "请完整填写条件（目标类别、参数、条件、期望值等）" };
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
    const dimId = card.querySelector(".sel-dimension")?.value;
    const paramId = card.querySelector(".sel-param")?.value;
    const param = getLevel1Parameters(dimId).find((p) => p.id === paramId);
    const row = card.querySelector(".rule-row");
    const typeLabel = card.querySelector(".label-param");
    const l2Sel = card.querySelector(".sel-level2");

    if (!param) {
      row?.classList.remove("mode-hierarchical");
      if (typeLabel) typeLabel.textContent = "参数说明";
      setSelectPlaceholder(l2Sel, "选择审核项", true);
      resetConditionFields(card, "请先选择参数", "请先选择条件");
      return;
    }

    if (param.kind === "enum_value") {
      row?.classList.add("mode-hierarchical");
      if (typeLabel) typeLabel.textContent = "标注类型";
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

    row?.classList.remove("mode-hierarchical");
    if (typeLabel) typeLabel.textContent = "审核项";
    l2Sel.value = "";
    l2Sel.innerHTML = "";
    updateConditionUI(card);
  }

  function updateConditionUI(card) {
    const activeParam = getActiveAuditParam(card);
    const opSel = card.querySelector(".sel-operator");
    const valueContainer = card.querySelector(".value-container");
    const paramId = card.querySelector(".sel-param")?.value;
    const param = getLevel1Parameters(card.querySelector(".sel-dimension")?.value).find(
      (p) => p.id === paramId,
    );

    if (!param) {
      resetConditionFields(card, "请先选择参数", "请先选择条件");
      return;
    }

    if (param.kind === "enum_value" && !card.querySelector(".sel-level2")?.value) {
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
    destroyEnumPicker(valueContainer.querySelector(".enum-picker"));
    valueContainer.innerHTML = "";

    const dimId = card.querySelector(".sel-dimension")?.value;
    const param = getLevel1Parameters(dimId).find(
      (p) => p.id === card.querySelector(".sel-param")?.value,
    );

    if (widgetType === "enum") {
      valueContainer.appendChild(
        createEnumPicker(getEnumOptionsForParam(dimId, param, activeParam)),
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

  function fillParamSelect(selParam, dimId) {
    const params = getLevel1Parameters(dimId);
    selParam.innerHTML = "";
    if (params.length === 0) {
      selParam.appendChild(new Option("无可选参数", ""));
      selParam.disabled = true;
      return;
    }
    selParam.disabled = false;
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
      g2.label = "指定标注类型";
      enumValues.forEach((p) => g2.appendChild(new Option(p.label_zh, p.id)));
      selParam.appendChild(g2);
    }
  }

  function fillDimensionSelect(selDim) {
    selDim.innerHTML = "";
    const types = getEditableDimensionTypes();
    if (!types.length) {
      selDim.appendChild(new Option("暂无可用类别", ""));
      selDim.disabled = true;
      return;
    }
    selDim.disabled = false;
    selDim.appendChild(new Option("请选择", ""));
    types.forEach((t) => selDim.appendChild(new Option(t.label_zh, t.id)));
  }

  function restoreFromPayload(card, payload) {
    if (!payload || !payload.dimensionType?.id) return;
    const selDim = card.querySelector(".sel-dimension");
    const selParam = card.querySelector(".sel-param");
    const selLevel2 = card.querySelector(".sel-level2");
    const opSel = card.querySelector(".sel-operator");

    selDim.value = payload.dimensionType.id;
    fillParamSelect(selParam, selDim.value);

    const paramId = payload.annotationType?.id || payload.auditItem?.id;
    if (paramId) selParam.value = paramId;
    updateParamUI(card);

    if (payload.annotationType && payload.auditItem?.id) {
      selLevel2.value = payload.auditItem.id;
      updateConditionUI(card);
    }

    if (payload.operator?.id) {
      opSel.value = payload.operator.id;
      updateValueUI(card, true);
    }

    const activeParam = getActiveAuditParam(card);
    if (!activeParam || isNoValueOperator(payload.operator?.id)) return;

    if (activeParam.type === "enum" && Array.isArray(payload.value)) {
      const picker = card.querySelector(".enum-picker");
      picker?.setValues?.(payload.value);
    } else if (isNumericType(activeParam.type)) {
      const inp = card.querySelector(".inp-value");
      if (inp && payload.value !== undefined && payload.value !== null) {
        inp.value = String(payload.value);
      }
    } else {
      const inp = card.querySelector(".inp-value");
      if (inp && payload.value) inp.value = String(payload.value);
    }
  }

  function createDrawingGrid(initialPayload) {
    const wrap = document.createElement("div");
    wrap.className = "re-drawing-wrap";
    wrap.innerHTML = `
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
          <span class="field-label">期望值</span>
          <div class="value-container"></div>
        </div>
      </div>`;

    const card = wrap;
    const selDim = wrap.querySelector(".sel-dimension");
    const selParam = wrap.querySelector(".sel-param");
    const selLevel2 = wrap.querySelector(".sel-level2");
    const opSel = wrap.querySelector(".sel-operator");

    fillDimensionSelect(selDim);
    setSelectPlaceholder(selLevel2, "选择审核项", true);
    resetConditionFields(card, "请先选择参数", "请先选择条件");

    function onDimensionChange() {
      fillParamSelect(selParam, selDim.value);
      updateParamUI(card);
    }

    selDim.addEventListener("change", onDimensionChange);
    selParam.addEventListener("change", () => updateParamUI(card));
    selLevel2.addEventListener("change", () => updateConditionUI(card));
    opSel.addEventListener("change", () => updateValueUI(card, true));

    onDimensionChange();
    if (initialPayload) restoreFromPayload(card, initialPayload);
    return wrap;
  }

  function getInnerCard(rowEl) {
    return rowEl?.querySelector(".re-drawing-wrap") || null;
  }

  global.RuleEditorConditions = {
    setSchema,
    createDrawingGrid,
    createEnumPicker,
    getInnerCard,
    validateAndBuildPayload,
    buildRulePayload,
    formatRuleNaturalLanguage,
    restoreFromPayload,
    getEditableDimensionTypes,
  };
})(window);
