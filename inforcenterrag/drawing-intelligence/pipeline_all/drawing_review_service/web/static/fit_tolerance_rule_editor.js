/**
 * 尺寸公差结构化规则编辑器（公差配合 / 对称公差 / 非对称公差）
 */
(function (global) {
  "use strict";

  const DIMENSION_TOLERANCE = "dimension_tolerance";
  const FIT_TOLERANCE = "fit_tolerance";
  const SYMMETRIC_TOLERANCE = "symmetric_tolerance";
  const ASYMMETRIC_TOLERANCE = "asymmetric_tolerance";

  const LIMIT_RELATIVE_BASE = "relative_base";
  const LIMIT_RELATIVE_PARAM = "relative_param";
  const LIMIT_ABSOLUTE = "absolute";
  const LIMIT_DECIMAL_PLACES_MATCH = "decimal_places_match";

  const ASYMMETRIC_DECIMAL_PLACES_HINT =
    "非对称公差，上偏差和下偏差如果都不为0，两者的小数位数保持一致。";

  const TOLERANCE_KIND_OPTIONS = [
    { value: SYMMETRIC_TOLERANCE, label: "对称公差" },
    { value: ASYMMETRIC_TOLERANCE, label: "非对称公差" },
    { value: FIT_TOLERANCE, label: "公差配合" },
  ];

  const OPERATOR_OPTIONS = [
    { value: "lt", label: "小于" },
    { value: "lte", label: "小于等于" },
    { value: "gt", label: "大于" },
    { value: "gte", label: "大于等于" },
    { value: "eq", label: "等于" },
  ];

  const OPERAND_OPTIONS = [
    { value: "upper_deviation_value", label: "上偏差数值" },
    { value: "lower_deviation_value", label: "下偏差数值" },
    { value: "upper_deviation_abs", label: "上偏差绝对值" },
    { value: "lower_deviation_abs", label: "下偏差绝对值" },
    { value: "base_value", label: "基本尺寸" },
  ];

  const ASYM_LIMIT_MODE_OPTIONS = [
    { value: LIMIT_RELATIVE_PARAM, label: "相对参数" },
    { value: LIMIT_ABSOLUTE, label: "绝对数值" },
    { value: LIMIT_DECIMAL_PLACES_MATCH, label: "小数位数一致" },
  ];

  const RATIO_PRESETS = [
    { value: "0.01", label: "1%" },
    { value: "0.005", label: "0.5%" },
    { value: "0.02", label: "2%" },
    { value: "0.05", label: "5%" },
    { value: "1", label: "100%" },
  ];

  const BASIS_OPTIONS = [
    { value: "", label: "不限" },
    { value: "hole_basis", label: "基孔制" },
    { value: "shaft_basis", label: "基轴制" },
  ];

  const PROPERTY_OPTIONS = [
    { value: "", label: "不限" },
    { value: "clearance", label: "间隙配合" },
    { value: "transition", label: "过渡配合" },
    { value: "interference", label: "过盈配合" },
  ];

  const ANNOTATION_TYPES = {
    [FIT_TOLERANCE]: {
      id: "tolerance_kinds_fit_tolerance",
      label_zh: "公差配合",
      value: FIT_TOLERANCE,
      parentField: "tolerance_kinds",
    },
    [SYMMETRIC_TOLERANCE]: {
      id: "tolerance_kinds_symmetric_tolerance",
      label_zh: "对称公差",
      value: SYMMETRIC_TOLERANCE,
      parentField: "tolerance_kinds",
    },
    [ASYMMETRIC_TOLERANCE]: {
      id: "tolerance_kinds_asymmetric_tolerance",
      label_zh: "非对称公差",
      value: ASYMMETRIC_TOLERANCE,
      parentField: "tolerance_kinds",
    },
  };

  function toleranceKindLabel(value) {
    return TOLERANCE_KIND_OPTIONS.find((o) => o.value === value)?.label || value || "";
  }

  function operatorLabel(value) {
    return OPERATOR_OPTIONS.find((o) => o.value === value)?.label || value || "";
  }

  function operandLabel(value) {
    return OPERAND_OPTIONS.find((o) => o.value === value)?.label || value || "";
  }

  function asymLimitModeLabel(value) {
    return ASYM_LIMIT_MODE_OPTIONS.find((o) => o.value === value)?.label || value || "";
  }

  function ratioPresetLabel(ratio) {
    const key = String(ratio);
    const hit = RATIO_PRESETS.find((o) => o.value === key);
    if (hit) return hit.label;
    const pct = Number(ratio) * 100;
    if (!Number.isFinite(pct)) return String(ratio);
    if (Math.abs(pct - Math.round(pct)) < 1e-6) return `${Math.round(pct)}%`;
    return `${pct}%`;
  }

  function renderOperandOptions(selected) {
    return OPERAND_OPTIONS.map(
      (o) => `<option value="${o.value}"${o.value === selected ? " selected" : ""}>${o.label}</option>`,
    ).join("");
  }

  function ensurePanel(card) {
    if (!card) return null;
    let panel = card.querySelector(".dimension-tolerance-rule-panel");
    if (panel && !panel.querySelector(".asym-decimal-hint")) {
      panel.remove();
      panel = null;
    }
    if (panel) return panel;

    const host = card.querySelector(".rule-drawing-body");
    if (!host) return null;

    panel = document.createElement("div");
    panel.className = "dimension-tolerance-rule-panel hidden";
    panel.innerHTML = `
      <div class="field dim-tol-kind-field">
        <span class="field-label">公差类型</span>
        <select class="sel-tolerance-kind control">
          <option value="">请选择</option>
          ${TOLERANCE_KIND_OPTIONS.map((o) => `<option value="${o.value}">${o.label}</option>`).join("")}
        </select>
      </div>
      <div class="symmetric-tolerance-section hidden">
        <div class="symmetric-tolerance-row">
          <span class="symmetric-tolerance-row-label">规则类型</span>
          <div class="symmetric-tolerance-grid">
            <select class="sel-sym-limit-mode control">
              <option value="${LIMIT_RELATIVE_BASE}">相对基本尺寸</option>
              <option value="${LIMIT_ABSOLUTE}">绝对数值</option>
            </select>
            <span class="symmetric-tolerance-inline-label">上下偏差值</span>
            <select class="sel-sym-operator control">
              ${OPERATOR_OPTIONS.map((o) => `<option value="${o.value}">${o.label}</option>`).join("")}
            </select>
            <span class="symmetric-tolerance-inline-label sym-relative-part">基本尺寸 ×</span>
            <div class="sym-input-with-suffix sym-relative-part">
              <input type="number" class="inp-sym-ratio control" min="0" step="any" value="1" placeholder="1" />
              <span class="sym-input-suffix">%</span>
            </div>
            <input type="number" class="inp-sym-absolute control sym-absolute-part hidden" min="0" step="any" placeholder="数值" />
          </div>
        </div>
      </div>
      <div class="asymmetric-tolerance-section hidden">
        <div class="asymmetric-tolerance-row">
          <span class="asymmetric-tolerance-row-label">规则类型</span>
          <div class="asymmetric-tolerance-grid">
            <select class="sel-asym-limit-mode control">
              ${ASYM_LIMIT_MODE_OPTIONS.map((o) => `<option value="${o.value}">${o.label}</option>`).join("")}
            </select>
            <select class="sel-asym-left-operand control asym-expr-part">
              ${renderOperandOptions("upper_deviation_value")}
            </select>
            <select class="sel-asym-operator control asym-expr-part">
              ${OPERATOR_OPTIONS.map((o) => `<option value="${o.value}">${o.label}</option>`).join("")}
            </select>
            <select class="sel-asym-right-operand control asym-relative-part">
              ${renderOperandOptions("lower_deviation_value")}
            </select>
            <span class="asymmetric-tolerance-inline-label asym-relative-part">×</span>
            <div class="sym-input-with-suffix asym-relative-part">
              <input type="number" class="inp-asym-ratio control" min="0" step="any" value="100" placeholder="100" />
              <span class="sym-input-suffix">%</span>
            </div>
            <input type="number" class="inp-asym-absolute control asym-absolute-part hidden" min="0" step="any" placeholder="数值" />
            <span class="asym-decimal-hint muted sm hidden">${ASYMMETRIC_DECIMAL_PLACES_HINT}</span>
          </div>
        </div>
      </div>
      <div class="fit-tolerance-section hidden">
        <div class="fit-tolerance-row">
          <span class="fit-tolerance-row-label">公差配合要求采用</span>
          <div class="fit-tolerance-grid">
            <div class="field">
              <span class="field-label">基准制</span>
              <select class="sel-fit-basis control">
                ${BASIS_OPTIONS.map((o) => `<option value="${o.value}">${o.label}</option>`).join("")}
              </select>
            </div>
            <div class="field">
              <span class="field-label">配合性质</span>
              <select class="sel-fit-property control">
                ${PROPERTY_OPTIONS.map((o) => `<option value="${o.value}">${o.label}</option>`).join("")}
              </select>
            </div>
            <div class="field field-checkbox">
              <label class="fit-preferred-label">
                <input type="checkbox" class="chk-fit-preferred" />
                <span>国标优选配合</span>
              </label>
            </div>
          </div>
        </div>
      </div>
    `;
    host.appendChild(panel);

    panel.querySelector(".sel-tolerance-kind")?.addEventListener("change", () => {
      syncToleranceKindSections(card);
    });
    panel.querySelector(".sel-sym-limit-mode")?.addEventListener("change", () => {
      syncSymmetricLimitMode(card);
    });
    panel.querySelector(".sel-asym-limit-mode")?.addEventListener("change", () => {
      syncAsymmetricLimitMode(card);
    });

    const symOpSel = panel.querySelector(".sel-sym-operator");
    if (symOpSel && !symOpSel.value) symOpSel.value = "lte";

    const asymOpSel = panel.querySelector(".sel-asym-operator");
    if (asymOpSel && !asymOpSel.value) asymOpSel.value = "gt";

    return panel;
  }

  function syncSymmetricLimitMode(card) {
    const panel = ensurePanel(card);
    if (!panel) return;
    const mode = panel.querySelector(".sel-sym-limit-mode")?.value || LIMIT_RELATIVE_BASE;
    const isRelative = mode === LIMIT_RELATIVE_BASE;
    panel.querySelectorAll(".sym-relative-part").forEach((el) => {
      el.classList.toggle("hidden", !isRelative);
    });
    panel.querySelector(".sym-absolute-part")?.classList.toggle("hidden", isRelative);
  }

  function syncAsymmetricLimitMode(card) {
    const panel = ensurePanel(card);
    if (!panel) return;
    const mode = panel.querySelector(".sel-asym-limit-mode")?.value || LIMIT_RELATIVE_PARAM;
    const isDecimal = mode === LIMIT_DECIMAL_PLACES_MATCH;
    const isRelative = mode === LIMIT_RELATIVE_PARAM;
    const isAbsolute = mode === LIMIT_ABSOLUTE;
    panel.querySelectorAll(".asym-expr-part").forEach((el) => {
      el.classList.toggle("hidden", isDecimal);
    });
    panel.querySelectorAll(".asym-relative-part").forEach((el) => {
      el.classList.toggle("hidden", !isRelative);
    });
    panel.querySelector(".asym-absolute-part")?.classList.toggle("hidden", !isAbsolute);
    panel.querySelector(".asym-decimal-hint")?.classList.toggle("hidden", !isDecimal);
  }

  function readToleranceKind(card) {
    const panel = ensurePanel(card);
    return panel?.querySelector(".sel-tolerance-kind")?.value || "";
  }

  function syncToleranceKindSections(card) {
    const panel = ensurePanel(card);
    if (!panel) return;
    const kind = readToleranceKind(card);
    const fitSection = panel.querySelector(".fit-tolerance-section");
    const symSection = panel.querySelector(".symmetric-tolerance-section");
    const asymSection = panel.querySelector(".asymmetric-tolerance-section");
    const isFit = kind === FIT_TOLERANCE;
    const isSymmetric = kind === SYMMETRIC_TOLERANCE;
    const isAsymmetric = kind === ASYMMETRIC_TOLERANCE;
    fitSection?.classList.toggle("hidden", !isFit);
    symSection?.classList.toggle("hidden", !isSymmetric);
    asymSection?.classList.toggle("hidden", !isAsymmetric);
    if (isSymmetric) syncSymmetricLimitMode(card);
    if (isAsymmetric) syncAsymmetricLimitMode(card);
  }

  function isDimensionToleranceTarget(card) {
    const area = card?.querySelector(".sel-review-area")?.value || "";
    const dimId = card?.querySelector(".sel-target-type")?.value || "";
    return area === "drawing_area" && dimId === DIMENSION_TOLERANCE;
  }

  function syncCardVisibility(card) {
    if (!card) return;
    const show = isDimensionToleranceTarget(card);
    const panel = ensurePanel(card);
    const genericRow = card.querySelector(".rule-drawing-body > .rule-row");
    panel?.classList.toggle("hidden", !show);
    genericRow?.classList.toggle("hidden", show);
    if (show) syncToleranceKindSections(card);
  }

  function readFitConstraints(card) {
    const panel = ensurePanel(card);
    if (!panel) return null;
    const basis = panel.querySelector(".sel-fit-basis")?.value || "";
    const fitProperty = panel.querySelector(".sel-fit-property")?.value || "";
    const requirePreferred = Boolean(panel.querySelector(".chk-fit-preferred")?.checked);
    return {
      basis_system: basis || null,
      fit_property: fitProperty || null,
      require_preferred: requirePreferred,
    };
  }

  function hasAnyFitConstraint(constraints) {
    if (!constraints) return false;
    return Boolean(
      constraints.basis_system || constraints.fit_property || constraints.require_preferred,
    );
  }

  function readSymmetricConstraints(card) {
    const panel = ensurePanel(card);
    if (!panel) return null;
    const limitMode = panel.querySelector(".sel-sym-limit-mode")?.value || LIMIT_RELATIVE_BASE;
    const operator = panel.querySelector(".sel-sym-operator")?.value || "";
    const out = { limit_mode: limitMode, operator };
    if (limitMode === LIMIT_RELATIVE_BASE) {
      const pct = Number(panel.querySelector(".inp-sym-ratio")?.value);
      if (!Number.isFinite(pct) || pct < 0) return { error: "请填写有效的比例（%）" };
      out.ratio = pct / 100;
    } else if (limitMode === LIMIT_ABSOLUTE) {
      const absVal = Number(panel.querySelector(".inp-sym-absolute")?.value);
      if (!Number.isFinite(absVal) || absVal < 0) return { error: "请填写有效的绝对数值" };
      out.absolute_value = absVal;
    }
    return out;
  }

  function readAsymmetricConstraints(card) {
    const panel = ensurePanel(card);
    if (!panel) return null;
    const limitMode = panel.querySelector(".sel-asym-limit-mode")?.value || LIMIT_RELATIVE_PARAM;
    const out = { limit_mode: limitMode };
    if (limitMode === LIMIT_DECIMAL_PLACES_MATCH) {
      out.when = "both_non_zero";
      return out;
    }

    const leftOperand = panel.querySelector(".sel-asym-left-operand")?.value || "";
    const operator = panel.querySelector(".sel-asym-operator")?.value || "";
    if (!leftOperand) return { error: "请选择左操作数" };
    if (!operator) return { error: "请选择比较条件" };
    out.left_operand = leftOperand;
    out.operator = operator;

    if (limitMode === LIMIT_RELATIVE_PARAM) {
      const rightOperand = panel.querySelector(".sel-asym-right-operand")?.value || "";
      if (!rightOperand) return { error: "请选择右操作数" };
      const pct = Number(panel.querySelector(".inp-asym-ratio")?.value);
      if (!Number.isFinite(pct) || pct < 0) return { error: "请填写有效的比例（%）" };
      out.right_operand = rightOperand;
      out.ratio = pct / 100;
    } else if (limitMode === LIMIT_ABSOLUTE) {
      const absVal = Number(panel.querySelector(".inp-asym-absolute")?.value);
      if (!Number.isFinite(absVal) || absVal < 0) return { error: "请填写有效的绝对数值" };
      out.absolute_value = absVal;
    }
    return out;
  }

  function basisLabel(value) {
    return BASIS_OPTIONS.find((o) => o.value === value)?.label || value || "";
  }

  function propertyLabel(value) {
    return PROPERTY_OPTIONS.find((o) => o.value === value)?.label || value || "";
  }

  function formatFitNaturalLanguage(constraints) {
    const parts = [];
    if (constraints.basis_system) parts.push(basisLabel(constraints.basis_system));
    if (constraints.fit_property) parts.push(propertyLabel(constraints.fit_property));
    if (constraints.require_preferred) parts.push("国标优选配合");
    const clause = parts.length ? parts.join("、") : "（未配置约束）";
    return `绘图区的尺寸公差，标注类型为公差配合时，公差配合要求采用${clause}`;
  }

  function formatSymmetricNaturalLanguage(constraints) {
    const op = operatorLabel(constraints.operator);
    if (constraints.limit_mode === LIMIT_ABSOLUTE) {
      return `绘图区的尺寸公差，标注类型为对称公差时，上下偏差值${op}${constraints.absolute_value}`;
    }
    return `绘图区的尺寸公差，标注类型为对称公差时，上下偏差值${op}基本尺寸的${ratioPresetLabel(constraints.ratio)}`;
  }

  function formatAsymmetricNaturalLanguage(constraints) {
    if (constraints.limit_mode === LIMIT_DECIMAL_PLACES_MATCH) {
      return `绘图区的尺寸公差，${ASYMMETRIC_DECIMAL_PLACES_HINT}`;
    }
    const left = operandLabel(constraints.left_operand);
    const op = operatorLabel(constraints.operator);
    if (constraints.limit_mode === LIMIT_ABSOLUTE) {
      return `绘图区的尺寸公差，标注类型为非对称公差时，${left}${op}${constraints.absolute_value}`;
    }
    const right = operandLabel(constraints.right_operand);
    return `绘图区的尺寸公差，标注类型为非对称公差时，${left}${op}${right}的${ratioPresetLabel(constraints.ratio)}`;
  }

  function buildCondition(card) {
    const kind = readToleranceKind(card);
    if (!kind) return { error: "请选择公差类型" };

    if (kind === ASYMMETRIC_TOLERANCE) {
      const ac = readAsymmetricConstraints(card);
      if (ac?.error) return { error: ac.error };
      if (!ac?.limit_mode) return { error: "请选择规则类型" };
      const nl = formatAsymmetricNaturalLanguage(ac);
      return {
        condition: {
          schema_version: 2,
          dimensionType: DIMENSION_TOLERANCE,
          condition_kind: "asymmetric_tolerance",
          annotationType: { ...ANNOTATION_TYPES[ASYMMETRIC_TOLERANCE] },
          asymmetric_constraints: { ...ac },
          natural_language: nl,
        },
      };
    }

    if (kind === SYMMETRIC_TOLERANCE) {
      const sc = readSymmetricConstraints(card);
      if (sc?.error) return { error: sc.error };
      if (!sc?.operator) return { error: "请选择比较条件" };
      if (sc.limit_mode === LIMIT_RELATIVE_BASE && sc.ratio == null) {
        return { error: "请填写相对基本尺寸的比例（%）" };
      }
      if (sc.limit_mode === LIMIT_ABSOLUTE && sc.absolute_value == null) {
        return { error: "请填写绝对数值" };
      }
      const nl = formatSymmetricNaturalLanguage(sc);
      return {
        condition: {
          schema_version: 2,
          dimensionType: DIMENSION_TOLERANCE,
          condition_kind: "symmetric_tolerance",
          annotationType: { ...ANNOTATION_TYPES[SYMMETRIC_TOLERANCE] },
          symmetric_constraints: { ...sc },
          natural_language: nl,
        },
      };
    }

    if (kind !== FIT_TOLERANCE) return { error: "请选择公差类型" };

    const constraints = readFitConstraints(card);
    if (!hasAnyFitConstraint(constraints)) {
      return { error: "公差配合规则请至少选择一项约束（基准制、配合性质或国标优选）" };
    }

    const nl = formatFitNaturalLanguage(constraints);
    return {
      condition: {
        schema_version: 2,
        dimensionType: DIMENSION_TOLERANCE,
        condition_kind: "fit_tolerance",
        annotationType: { ...ANNOTATION_TYPES[FIT_TOLERANCE] },
        fit_constraints: {
          ...(constraints.basis_system ? { basis_system: constraints.basis_system } : {}),
          ...(constraints.fit_property ? { fit_property: constraints.fit_property } : {}),
          ...(constraints.require_preferred ? { require_preferred: true } : {}),
        },
        natural_language: nl,
      },
    };
  }

  function buildPayload(card, meta) {
    const built = buildCondition(card);
    if (built.error) return { error: built.error };
    const condition = built.condition;
    if (!condition) return null;

    const suggestion =
      meta?.modification_suggestion ||
      card?.querySelector(".txt-suggestion")?.value?.trim() ||
      "";

    return {
      rule_category: "structured",
      name: meta?.name || condition.natural_language.slice(0, 40),
      review_area: meta?.review_area || "drawing_area",
      drawing_formats: meta?.drawing_formats || [],
      rule_source: meta?.rule_source || "",
      severity: meta?.severity || "WARNING",
      modification_suggestion: suggestion,
      enabled: true,
      payload: {
        conditions: [condition],
      },
    };
  }

  function applyDimensionToleranceCondition(card, condition) {
    if (!card || !condition) return;
    syncCardVisibility(card);
    const panel = ensurePanel(card);
    if (!panel) return;

    const annValue =
      condition.annotationType?.value ||
      (condition.condition_kind === "fit_tolerance"
        ? FIT_TOLERANCE
        : condition.condition_kind === "symmetric_tolerance"
          ? SYMMETRIC_TOLERANCE
          : condition.condition_kind === "asymmetric_tolerance"
            ? ASYMMETRIC_TOLERANCE
            : "");

    const kindSel = panel.querySelector(".sel-tolerance-kind");
    if (kindSel && annValue) kindSel.value = annValue;
    syncToleranceKindSections(card);

    if (annValue === ASYMMETRIC_TOLERANCE) {
      const ac = condition.asymmetric_constraints || {};
      const modeSel = panel.querySelector(".sel-asym-limit-mode");
      if (modeSel) modeSel.value = ac.limit_mode || LIMIT_RELATIVE_PARAM;
      syncAsymmetricLimitMode(card);
      if (ac.limit_mode === LIMIT_DECIMAL_PLACES_MATCH) return;

      const leftSel = panel.querySelector(".sel-asym-left-operand");
      const opSel = panel.querySelector(".sel-asym-operator");
      if (leftSel && ac.left_operand) leftSel.value = ac.left_operand;
      if (opSel) opSel.value = ac.operator || "gt";

      if (ac.limit_mode === LIMIT_ABSOLUTE) {
        const absInp = panel.querySelector(".inp-asym-absolute");
        if (absInp && ac.absolute_value != null) absInp.value = String(ac.absolute_value);
      } else if (ac.limit_mode === LIMIT_RELATIVE_PARAM) {
        const rightSel = panel.querySelector(".sel-asym-right-operand");
        if (rightSel && ac.right_operand) rightSel.value = ac.right_operand;
        if (ac.ratio != null) {
          const ratioInp = panel.querySelector(".inp-asym-ratio");
          if (ratioInp) ratioInp.value = String(Number(ac.ratio) * 100);
        }
      }
      return;
    }

    if (annValue === SYMMETRIC_TOLERANCE) {
      const sc = condition.symmetric_constraints || {};
      const modeSel = panel.querySelector(".sel-sym-limit-mode");
      if (modeSel) modeSel.value = sc.limit_mode || LIMIT_RELATIVE_BASE;
      const opSel = panel.querySelector(".sel-sym-operator");
      if (opSel) opSel.value = sc.operator || "lte";
      syncSymmetricLimitMode(card);
      if (sc.limit_mode === LIMIT_ABSOLUTE) {
        const absInp = panel.querySelector(".inp-sym-absolute");
        if (absInp && sc.absolute_value != null) absInp.value = String(sc.absolute_value);
      } else if (sc.ratio != null) {
        const ratioInp = panel.querySelector(".inp-sym-ratio");
        if (ratioInp) ratioInp.value = String(Number(sc.ratio) * 100);
      }
      return;
    }

    if (annValue !== FIT_TOLERANCE) return;

    const fc = condition.fit_constraints || {};
    const basisSel = panel.querySelector(".sel-fit-basis");
    const propSel = panel.querySelector(".sel-fit-property");
    const chk = panel.querySelector(".chk-fit-preferred");
    if (basisSel) basisSel.value = fc.basis_system || "";
    if (propSel) propSel.value = fc.fit_property || "";
    if (chk) chk.checked = Boolean(fc.require_preferred);
  }

  function bindTargetTypeListener(card) {
    if (!card || card.dataset.dimToleranceEditorBound) return;
    card.dataset.dimToleranceEditorBound = "1";
    card.querySelector(".sel-target-type")?.addEventListener("change", () => syncCardVisibility(card));
    card.querySelector(".sel-review-area")?.addEventListener("change", () => syncCardVisibility(card));
  }

  global.FitToleranceRuleEditor = {
    DIMENSION_TOLERANCE,
    FIT_TOLERANCE,
    SYMMETRIC_TOLERANCE,
    ASYMMETRIC_TOLERANCE,
    isDimensionToleranceTarget,
    isFitToleranceTarget: isDimensionToleranceTarget,
    syncCardVisibility,
    ensurePanel,
    buildCondition,
    buildPayload,
    applyDimensionToleranceCondition,
    applyFitToleranceCondition: applyDimensionToleranceCondition,
    formatFitNaturalLanguage,
    bindTargetTypeListener,
  };
})(typeof window !== "undefined" ? window : globalThis);
