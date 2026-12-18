/**
 * DI 规则录入桥接：将规则编辑器卡片挂入 #rule-form-modal，并映射到 DI /api/rules。
 */
(function () {
  let readyPromise = null;
  let activeCard = null;

  function $(id) {
    return document.getElementById(id);
  }

  function openRuleFormModal() {
    $("rule-form-modal")?.classList.remove("hidden");
  }

  function closeRuleFormModal() {
    $("rule-form-modal")?.classList.add("hidden");
  }

  async function ensureReady() {
    if (!readyPromise) {
      readyPromise = (async () => {
        if (typeof window.initRuleEditorCore === "function") {
          await window.initRuleEditorCore();
        } else {
          throw new Error("规则编辑器核心未加载");
        }
      })().catch((err) => {
        readyPromise = null;
        throw err;
      });
    }
    return readyPromise;
  }

  function hostEl() {
    return $("rule-entry-host");
  }

  function clearHost() {
    const host = hostEl();
    if (host) host.innerHTML = "";
    activeCard = null;
  }

  function setModalTitle(text) {
    const el = $("rule-form-title");
    if (el) el.textContent = text;
  }

  function mapDemoPayloadToDiBody(payload, meta, packageId) {
    const category = String(payload.rule_category || "").trim();
    const reviewArea = String(payload.review_area || meta?.review_area || "").trim();
    const grain =
      reviewArea === "title_block" ||
      reviewArea === "bom" ||
      reviewArea === "revisions" ||
      reviewArea === "additional_block"
        ? String(payload.text_audit_grain || meta?.text_audit_grain || "area")
        : "area";
    let property = "";
    if (
      (reviewArea === "title_block" || reviewArea === "additional_block") &&
      grain === "item"
    ) {
      property = String(payload.property || meta?.property || "__all__").trim() || "__all__";
    }

    const base = {
      name: String(payload.name || meta?.name || "").trim(),
      review_area: reviewArea,
      drawing_formats: payload.drawing_formats || meta?.drawing_formats || ["PDF"],
      rule_source: payload.rule_source || meta?.rule_source || "",
      severity: payload.severity || meta?.severity || "WARNING",
      modification_suggestion: payload.modification_suggestion || "",
      enabled: payload.enabled !== false,
      package_id: packageId || "all_rules",
      text_audit_grain: grain === "item" ? "item" : "area",
      property,
      rule_category: category || "natural_language",
    };

    if (category === "structured") {
      const conditions =
        payload.payload?.conditions ||
        payload.conditions ||
        [];
      const isDrawing = reviewArea === "drawing_area";
      let target = reviewArea;
      if (isDrawing) {
        const c0 = conditions[0] || {};
        target =
          String(c0.dimensionType || "").trim() ||
          String(c0.annotationType?.id || "").trim() ||
          reviewArea;
      }
      return {
        ...base,
        conditions,
        audit_prompt: "",
        rule_type: isDrawing ? "KNOWN_ANNOTATION" : "TEXT_AREA",
        target_area_or_class: target,
      };
    }

    const pl = payload.payload || {};
    const isDrawing = reviewArea === "drawing_area";
    const target = isDrawing
      ? String(pl.dimensionType || meta?.dimension_type || "").trim()
      : reviewArea;
    const annotationType =
      pl.annotationType ||
      payload.annotation_type ||
      meta?.annotation_type ||
      null;
    return {
      ...base,
      rule_type: isDrawing ? "KNOWN_ANNOTATION" : "TEXT_AREA",
      target_area_or_class: target || reviewArea,
      audit_prompt: String(pl.audit_prompt || "").trim(),
      annotation_type: annotationType?.value ? annotationType : null,
    };
  }

  async function uploadNlExampleFiles(card, ruleId) {
    if (!card || !ruleId) return;
    const rows = card.querySelectorAll(".nl-example-row");
    for (const row of rows) {
      const kind = row.closest(".nl-example-rows")?.dataset?.kind || "reference";
      const file = row.querySelector(".nl-example-file")?.files?.[0];
      const desc = row.querySelector(".nl-example-desc")?.value?.trim() || "";
      if (!file) continue;
      const fd = new FormData();
      fd.append("kind", kind);
      fd.append("description", desc);
      fd.append("file", file);
      const res = await fetch(`/api/rules/${encodeURIComponent(ruleId)}/examples`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || err.error || `示例上传失败 HTTP ${res.status}`);
      }
    }
  }

  async function apiJson(url, options) {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = data.detail || data.error || data.message || `HTTP ${res.status}`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  function fillMeta(card, rule) {
    if (!card || !rule) return;
    const nameEl = card.querySelector(".inp-rule-name");
    if (nameEl) nameEl.value = rule.name || "";
    const area = rule.review_area || rule.target_area_or_class || "";
    const reviewArea =
      area === "drawing_area" ||
      ["title_block", "bom", "revisions", "additional_block", "technical_requirements"].includes(area)
        ? area
        : rule.rule_type === "KNOWN_ANNOTATION"
          ? "drawing_area"
          : area;
    const selArea = card.querySelector(".sel-review-area");
    const propSel = card.querySelector(".sel-text-property");
    if (
      propSel &&
      (reviewArea === "title_block" || reviewArea === "additional_block") &&
      rule.text_audit_grain === "item"
    ) {
      propSel.dataset.desiredProperty = rule.property || "__all__";
    } else if (propSel?.dataset) {
      delete propSel.dataset.desiredProperty;
    }
    if (selArea) {
      selArea.value = reviewArea;
      selArea.dispatchEvent(new Event("change"));
    }
    const grain = card.querySelector(".sel-text-audit-grain");
    if (grain) grain.value = rule.text_audit_grain === "item" ? "item" : "area";
    grain?.dispatchEvent(new Event("change"));
    const src = card.querySelector(".sel-rule-source");
    if (src) src.value = rule.rule_source || "industry_standard";
    const sev = card.querySelector(".sel-rule-severity");
    if (sev) sev.value = rule.severity || "WARNING";
    const formats = rule.drawing_formats || ["PDF"];
    const formatSelect = card.querySelector(".rule-format-select");
    if (formatSelect && typeof formatSelect.setValues === "function") {
      formatSelect.setValues(formats);
    } else {
      // tag-select fallback: click options
      (formats || []).forEach((f) => {
        const opt = card.querySelector(`.tag-select-option[data-value="${f}"]`);
        opt?.click();
      });
    }
    if (reviewArea === "drawing_area") {
      const target =
        rule.target_area_or_class && rule.target_area_or_class !== "drawing_area"
          ? rule.target_area_or_class
          : "";
      const selTarget = card.querySelector(".sel-target-type");
      if (selTarget && target) {
        selTarget.value = target;
        selTarget.dispatchEvent(new Event("change"));
      }
      const subtypeValue =
        rule.annotation_type?.value ||
        rule.annotationType?.value ||
        "";
      window.RuleEditorApi?.syncNlSubtypeField?.(card, subtypeValue);
    }
    const suggestion =
      rule.modification_suggestion ||
      "";
    const sug =
      card.querySelector(".txt-suggestion") ||
      card.querySelector(".txt-suggestion-text");
    if (sug) sug.value = suggestion;
  }

  function fillNaturalLanguage(card, rule) {
    const ta = card.querySelector(".txt-nl-prompt");
    if (ta) ta.value = rule.audit_prompt || "";
    // 编辑已有 NL：允许直接保存（跳过强制智能理解门禁）
    card.dataset.nlFlow = "validate_confirmed";
    card.dataset.nlGate = "ok";
    window.NlRuleEntry?.syncNlFlowUI?.(card);
    window.NlRuleEntry?.updateSaveButtonLabel?.(card);
  }

  function fillStructured(card, rule) {
    const conditions = rule.conditions || rule.payload?.conditions || [];
    const c0 = conditions[0];
    if (!c0) return;
    if (c0.condition_kind || c0.rule_category_group) {
      window.TextRuleEditor?.applyTextCondition?.(card, c0);
      return;
    }
    window.RuleEditorApi?.applyDrawingCondition?.(card, c0, false);
  }

  async function mountCard(entryMode, rule) {
    await ensureReady();
    const host = hostEl();
    if (!host) throw new Error("缺少 #rule-entry-host");
    clearHost();
    const mode = entryMode === "structured" ? "structured" : "nl";
    const card = window.createRuleCard(mode);
    card.classList.add("di-embedded-rule-card");
    card.querySelector(".btn-remove-card")?.classList.add("hidden");
    card.querySelector(".rule-actions")?.classList.add("hidden");
    host.appendChild(card);
    activeCard = card;
    if (rule) {
      fillMeta(card, rule);
      const cat = String(rule.rule_category || "").trim();
      if (cat === "structured" || (rule.conditions || []).length) {
        // 编辑结构化：切到结构化视图
        if (mode === "nl") {
          window.NlRuleEntry?.switchEntryView?.(card, "structured");
        }
        fillStructured(card, rule);
      } else {
        fillNaturalLanguage(card, rule);
      }
    }
    window.RuleEditorApi?.syncCardReviewAreaUI?.(card);
    return card;
  }

  async function openNew(entryMode, ctx = {}) {
    const mode = entryMode === "structured" ? "structured" : "nl";
    $("rule-edit-id").value = "";
    $("rule-entry-mode").value = mode === "structured" ? "structured" : "natural_language";
    const pkgName = ctx.packageName || "";
    setModalTitle(
      mode === "structured"
        ? `新建结构化规则${pkgName ? ` · ${pkgName}` : ""}`
        : `新建自然语言规则${pkgName ? ` · ${pkgName}` : ""}`,
    );
    await mountCard(mode, null);
    openRuleFormModal();
  }

  async function openEdit(rule, ctx = {}) {
    if (!rule) return;
    $("rule-edit-id").value = rule.rule_id || "";
    const cat =
      String(rule.rule_category || "").trim() === "structured" || (rule.conditions || []).length
        ? "structured"
        : "nl";
    $("rule-entry-mode").value = cat === "structured" ? "structured" : "natural_language";
    const pkgName = ctx.packageName || "";
    setModalTitle(`编辑规则${pkgName ? ` · ${pkgName}` : ""}`);
    await mountCard(cat, rule);
    // 编辑时锁定类别：结构化直录 / NL 直录
    if (activeCard) {
      activeCard.dataset.entryMode = cat === "structured" ? "structured" : "nl";
      window.NlRuleEntry?.enhanceRuleCard?.(activeCard, {
        entryMode: activeCard.dataset.entryMode,
      });
    }
    openRuleFormModal();
  }

  async function onSaveCard(card, payload, info = {}) {
    const editId = ($("rule-edit-id")?.value || "").trim();
    const packageId =
      (window.state && window.state.selectedPackageId) ||
      "all_rules";
    const body = mapDemoPayloadToDiBody(payload, info.meta, packageId);
    if (!body.name?.trim()) throw new Error("请填写规则名称");
    if (!body.drawing_formats?.length) throw new Error("请至少选择一种适用图纸格式");
    if (!body.severity) throw new Error("请选择严重度");
    if (!body.review_area) throw new Error("请选择审查图纸区域");
    if (body.rule_category === "structured" && !body.conditions?.length) {
      throw new Error("请完整填写结构化条件");
    }
    if (body.rule_category !== "structured" && !body.audit_prompt) {
      throw new Error("请填写判定逻辑");
    }
    if (body.rule_type === "KNOWN_ANNOTATION" && body.rule_category !== "structured") {
      if (!body.target_area_or_class || body.target_area_or_class === "drawing_area") {
        throw new Error("绘图区规则请选择目标类型");
      }
    }

    let rule;
    if (editId) {
      rule = await apiJson(`/api/rules/${encodeURIComponent(editId)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    } else {
      rule = await apiJson("/api/rules", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    }

    try {
      await uploadNlExampleFiles(card, rule.rule_id);
    } catch (e) {
      console.warn("[DiRuleEntry] 示例上传失败", e);
      alert(`规则已保存，但示例图上传失败：${e.message || e}`);
    }

    clearHost();
    closeRuleFormModal();
    if (typeof window.loadRules === "function") await window.loadRules();
    if (typeof window.renderRules === "function") window.renderRules();
    alert(editId ? "规则已更新" : "规则已保存");
  }

  function close() {
    clearHost();
    closeRuleFormModal();
  }

  window.DiRuleEntry = {
    ensureReady,
    openNew,
    openEdit,
    onSaveCard,
    close,
    getActiveCard: () => activeCard,
  };
})();
