/**
 * VLM 尺寸公差 raw_text 的轻量展示：上下叠放偏差与 \frac 配合代号。
 * 不引入数学渲染引擎；不改变存储/导出原文。
 */
(function (global) {
  "use strict";

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function escapeRegex(s) {
    return String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  /** 与 parse_utils 子集对齐的 token 模式（先匹配带括号的叠放） */
  const TOKEN_PATTERNS = [
    {
      type: "stack",
      source: String.raw`\(\s*\^\{([^}]*)\}_\{([^}]*)\}\s*\)`,
      pick: (m) => ({ upper: m[1], lower: m[2], raw: m[0], paren: true }),
    },
    {
      type: "stack",
      source: String.raw`\^\{([^}]*)\}_\{([^}]*)\}`,
      pick: (m) => ({ upper: m[1], lower: m[2], raw: m[0], paren: false }),
    },
    {
      type: "stack",
      source: String.raw`\(\s*_\{([^}]*)\}\^\{([^}]*)\}\s*\)`,
      pick: (m) => ({ upper: m[2], lower: m[1], raw: m[0], paren: true }),
    },
    {
      type: "stack",
      source: String.raw`_\{([^}]*)\}\^\{([^}]*)\}`,
      pick: (m) => ({ upper: m[2], lower: m[1], raw: m[0], paren: false }),
    },
    {
      type: "frac",
      source: String.raw`\\frac\{([^}]*)\}\{([^}]*)\}`,
      pick: (m) => ({ num: m[1], den: m[2], raw: m[0] }),
    },
  ];

  function normalizePlainLatex(s) {
    return String(s ?? "")
      .replace(/\\Phi(?![A-Za-z])/g, "Φ")
      .replace(/\\phi(?![A-Za-z])/g, "φ")
      .replace(/\\pm(?![A-Za-z])/g, "±");
  }

  function findTokens(text) {
    const matches = [];
    for (const spec of TOKEN_PATTERNS) {
      const re = new RegExp(spec.source, "g");
      let m;
      while ((m = re.exec(text)) !== null) {
        matches.push({
          type: spec.type,
          start: m.index,
          end: m.index + m[0].length,
          data: spec.pick(m),
        });
      }
    }
    matches.sort((a, b) => a.start - b.start || b.end - b.start - (a.end - a.start));
    const filtered = [];
    let lastEnd = -1;
    for (const item of matches) {
      if (item.start >= lastEnd) {
        filtered.push(item);
        lastEnd = item.end;
      }
    }
    return filtered;
  }

  function renderStack(data) {
    const title = escapeHtml(data.raw);
    const inner =
      `<span class="dim-tol-stack" title="${title}">` +
      `<span class="dim-tol-up">${escapeHtml(data.upper)}</span>` +
      `<span class="dim-tol-down">${escapeHtml(data.lower)}</span>` +
      `</span>`;
    if (data.paren) {
      return (
        `<span class="dim-tol-stack-wrap">` +
        `<span class="dim-tol-stack-inner">` +
        `<span class="dim-tol-paren dim-tol-paren-l" aria-hidden="true">(</span>` +
        `<span class="dim-tol-stack" title="${title}">` +
        `<span class="dim-tol-up">${escapeHtml(data.upper)}</span>` +
        `<span class="dim-tol-down">${escapeHtml(data.lower)}</span>` +
        `</span>` +
        `<span class="dim-tol-paren dim-tol-paren-r" aria-hidden="true">)</span>` +
        `</span></span>`
      );
    }
    return inner;
  }

  function renderFrac(data) {
    return (
      `<span class="dim-tol-frac" title="${escapeHtml(data.raw)}">` +
      `<span class="dim-tol-frac-num">${escapeHtml(data.num)}</span>` +
      `<span class="dim-tol-frac-bar"></span>` +
      `<span class="dim-tol-frac-den">${escapeHtml(data.den)}</span>` +
      `</span>`
    );
  }

  function highlightPlainSegment(raw, query, active) {
    const normalized = normalizePlainLatex(raw);
    const q = (query || "").trim();
    if (!q) return escapeHtml(normalized);
    const re = new RegExp(escapeRegex(q), "gi");
    let lastIndex = 0;
    const parts = [];
    let m;
    while ((m = re.exec(raw)) !== null) {
      parts.push(escapeHtml(normalizePlainLatex(raw.slice(lastIndex, m.index))));
      const cls = active ? "parse-search-mark parse-search-mark-active" : "parse-search-mark";
      parts.push(`<mark class="${cls}">${escapeHtml(m[0])}</mark>`);
      lastIndex = m.index + m[0].length;
      if (!m[0].length) {
        re.lastIndex += 1;
        break;
      }
    }
    parts.push(escapeHtml(normalizePlainLatex(raw.slice(lastIndex))));
    return parts.join("");
  }

  function buildHighlightedHtml(rawText, query, { active = false } = {}) {
    const raw = String(rawText ?? "");
    const tokens = findTokens(raw);
    if (!tokens.length) {
      return highlightPlainSegment(raw, query, active);
    }
    const parts = [];
    let pos = 0;
    for (const tok of tokens) {
      if (tok.start > pos) {
        parts.push(highlightPlainSegment(raw.slice(pos, tok.start), query, active));
      }
      if (tok.type === "stack") parts.push(renderStack(tok.data));
      else if (tok.type === "frac") parts.push(renderFrac(tok.data));
      pos = tok.end;
    }
    if (pos < raw.length) {
      parts.push(highlightPlainSegment(raw.slice(pos), query, active));
    }
    return parts.join("");
  }

  function hasToleranceMarkup(text) {
    const raw = String(text ?? "");
    return TOKEN_PATTERNS.some((spec) => new RegExp(spec.source).test(raw));
  }

  global.DimensionDisplay = {
    buildHighlightedHtml,
    hasToleranceMarkup,
  };
})(typeof window !== "undefined" ? window : globalThis);
