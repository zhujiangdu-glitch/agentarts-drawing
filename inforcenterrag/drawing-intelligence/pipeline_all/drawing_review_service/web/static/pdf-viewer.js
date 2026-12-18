/**
 * PDF 瓦片预览（借鉴 ShowmeAI drawing-recognize）。
 * 逻辑坐标与 PNG 对齐；底图降采样 + 放大时按需渲染高清瓦片。
 */
(function (global) {
  "use strict";

  const MIN_ZOOM = 0.08;
  const MAX_ZOOM = 8;
  const PREVIEW_MAX_EDGE = 2560;
  const DETAIL_NEED_UPSCALE = 0.98;
  const DETAIL_MAX_SCALE_VS_DPI = 6;
  const TILE_SIZE = 512;
  const TILE_LEVELS = [2, 4, 8];
  const TILE_CACHE_MAX = 48;
  const TILE_PREFETCH_RING = 1;
  const TILE_MAX_CONCURRENT = 2;
  const TILE_FETCH_DEBOUNCE_MS = 80;

  function isRenderCancelled(err) {
    if (!err) return false;
    const name = String(err.name || "");
    const msg = String(err.message || "").toLowerCase();
    return name === "RenderingCancelledException" || msg.includes("cancel");
  }

  async function loadPdfDocument(url) {
    if (!global.pdfjsLib) throw new Error("pdf.js 未加载");
    const data = await fetch(url, { credentials: "same-origin" }).then((r) => {
      if (!r.ok) throw new Error(`PDF 加载失败: ${r.status}`);
      return r.arrayBuffer();
    });
    return pdfjsLib.getDocument({ data }).promise;
  }

  async function probeLogicalSize(pdfUrl, pageIndex1, dpi = 150) {
    const doc = await loadPdfDocument(pdfUrl);
    try {
      const page = await doc.getPage(pageIndex1);
      const vp = page.getViewport({ scale: dpi / 72 });
      return { width: Math.round(vp.width), height: Math.round(vp.height) };
    } finally {
      await doc.destroy();
    }
  }

  function sizesAligned(a, b, tolerancePx = 2) {
    if (!a?.width || !b?.width) return false;
    const tol = Math.max(tolerancePx, Math.round(Math.max(a.width, a.height) * 0.002));
    return Math.abs(a.width - b.width) <= tol && Math.abs(a.height - b.height) <= tol;
  }

  /** PNG 常为更高 DPI 栅格，与 PDF@150dpi 像素数不同但宽高比应一致。 */
  function aspectRatiosAligned(a, b, toleranceRatio = 0.02) {
    if (!a?.width || !a?.height || !b?.width || !b?.height) return false;
    const ra = a.width / a.height;
    const rb = b.width / b.height;
    const diff = Math.abs(ra - rb) / Math.max(ra, rb);
    return diff <= toleranceRatio;
  }

  function canPairPngWithPdf(pngSize, pdfSize) {
    if (sizesAligned(pngSize, pdfSize)) return { ok: true, reason: "exact" };
    if (aspectRatiosAligned(pngSize, pdfSize)) return { ok: true, reason: "aspect" };
    return { ok: false, reason: "mismatch" };
  }

  function createPdfTileViewer(options) {
    const {
      viewport,
      inner,
      previewCanvas,
      tileLayer,
      overlayCanvas,
      pdfUrl,
      pageIndex = 1,
      logicalWidth,
      logicalHeight,
      dpi = 150,
      onRedraw,
      onPointerDown,
      shouldPreserveView,
      onReset,
      onViewChange,
      resetBtn,
    } = options;

    let pdfDoc = null;
    let layoutW = 0;
    let layoutH = 0;
    let previewEntry = null;
    let destroyed = false;
    let tileGen = 0;
    const tileCache = new Map();
    const tileInflight = new Map();
    let tileQueue = [];
    let tileWorkers = 0;
    let tileSyncRaf = 0;
    let tileFetchTimer = 0;
    let interactUntil = 0;

    const pz = {
      mode: "pdf",
      scale: 1,
      tx: 0,
      ty: 0,
      dragging: false,
      lastX: 0,
      lastY: 0,
      logicalWidth,
      logicalHeight,
      layoutWidth: 0,
      layoutHeight: 0,
      getLogicalSize() {
        return { width: logicalWidth, height: logicalHeight };
      },
      layoutToLogical(x, y) {
        if (!layoutW || !layoutH) return { x, y };
        return {
          x: (x / layoutW) * logicalWidth,
          y: (y / layoutH) * logicalHeight,
        };
      },
      screenToLogical(clientX, clientY) {
        const rect = viewport.getBoundingClientRect();
        const lx = (clientX - rect.left - pz.tx) / pz.scale;
        const ly = (clientY - rect.top - pz.ty) / pz.scale;
        return pz.layoutToLogical(lx, ly);
      },
      apply() {
        if (destroyed) return;
        inner.style.transform = `translate3d(${pz.tx}px, ${pz.ty}px, 0) scale(${pz.scale})`;
        scheduleTileSync();
        if (onRedraw) onRedraw();
        onViewChange?.(pz);
      },
      fitImage() {
        if (destroyed || !layoutW || !layoutH) return;
        const vw = viewport.clientWidth;
        const vh = viewport.clientHeight;
        const padding = 32;
        const s = Math.min((vw - padding) / layoutW, (vh - padding) / layoutH, 1);
        pz.scale = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, s));
        pz.tx = (vw - layoutW * pz.scale) / 2;
        pz.ty = (vh - layoutH * pz.scale) / 2;
        pz.apply();
      },
      handleImageLoad() {
        if (destroyed) return;
        syncOverlayCanvas();
        if (shouldPreserveView?.()) {
          if (onRedraw) onRedraw();
        } else {
          pz.fitImage();
        }
      },
      async destroy() {
        destroyed = true;
        tileGen += 1;
        clearTileJobs();
        for (const entry of tileCache.values()) entry.canvas?.remove();
        tileCache.clear();
        tileLayer?.replaceChildren();
        tileLayer?.classList.add("hidden");
        previewCanvas?.classList.add("hidden");
        if (pdfDoc) {
          try {
            await pdfDoc.destroy();
          } catch (_) {
            /* ignore */
          }
          pdfDoc = null;
        }
        viewport.onwheel = null;
        viewport.removeEventListener("mousedown", onMouseDown);
        window.removeEventListener("mousemove", onMouseMove);
        window.removeEventListener("mouseup", onMouseUp);
        if (resetBtn && resetHandler) resetBtn.removeEventListener("click", resetHandler);
      },
    };

    function syncOverlayCanvas() {
      if (!overlayCanvas) return;
      // 解析页标注层盖在视口上，按屏幕像素重绘，不能再拉成整页位图。
      if (overlayCanvas.id === "parse-bbox-canvas") return;
      overlayCanvas.width = logicalWidth;
      overlayCanvas.height = logicalHeight;
      overlayCanvas.style.width = "100%";
      overlayCanvas.style.height = "100%";
    }

    function markInteracting(ms = 500) {
      interactUntil = performance.now() + ms;
    }

    function isInteracting() {
      return performance.now() < interactUntil;
    }

    function applyLayoutDimensions() {
      if (destroyed) return;
      layoutW = previewEntry?.previewWidth || logicalWidth;
      layoutH = previewEntry?.previewHeight || logicalHeight;
      pz.layoutWidth = layoutW;
      pz.layoutHeight = layoutH;
      inner.style.width = `${layoutW}px`;
      inner.style.height = `${layoutH}px`;
      syncOverlayCanvas();
    }

    async function renderPageToCanvas(canvas, { forPreview = false } = {}) {
      const page = await pdfDoc.getPage(pageIndex);
      const fullVp = page.getViewport({ scale: dpi / 72 });
      const naturalW = Math.round(fullVp.width);
      const naturalH = Math.round(fullVp.height);
      let vp = fullVp;
      if (forPreview) {
        const edge = Math.max(naturalW, naturalH);
        if (edge > PREVIEW_MAX_EDGE) {
          const s = PREVIEW_MAX_EDGE / edge;
          vp = page.getViewport({ scale: (dpi / 72) * s });
        }
      }
      const pw = Math.round(vp.width);
      const ph = Math.round(vp.height);
      canvas.width = pw;
      canvas.height = ph;
      const ctx = canvas.getContext("2d", { alpha: false });
      ctx.fillStyle = "#FFFFFF";
      ctx.fillRect(0, 0, pw, ph);
      ctx.imageSmoothingEnabled = forPreview;
      await page.render({
        canvasContext: ctx,
        viewport: vp,
        intent: forPreview ? "display" : "print",
        background: "#FFFFFF",
      }).promise;
      return { previewWidth: pw, previewHeight: ph };
    }

    function clearTileJobs() {
      if (tileFetchTimer) {
        clearTimeout(tileFetchTimer);
        tileFetchTimer = 0;
      }
      tileQueue = [];
      for (const task of tileInflight.values()) {
        try {
          task.cancel?.();
        } catch (_) {
          /* ignore */
        }
      }
      tileInflight.clear();
      tileWorkers = 0;
    }

    function tileKey(level, col, row) {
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

    function getVisibleLayoutRect() {
      if (pz.scale <= 0 || !layoutW || !layoutH) return null;
      const vw = viewport.clientWidth;
      const vh = viewport.clientHeight;
      if (vw < 8 || vh < 8) return null;
      return {
        x1: -pz.tx / pz.scale,
        y1: -pz.ty / pz.scale,
        x2: (vw - pz.tx) / pz.scale,
        y2: (vh - pz.ty) / pz.scale,
        layoutW,
        layoutH,
      };
    }

    function getTileLayoutRect(level, col, row) {
      const step = TILE_SIZE / level;
      const x1 = col * step;
      const y1 = row * step;
      const x2 = Math.min(layoutW, x1 + step);
      const y2 = Math.min(layoutH, y1 + step);
      return { x1, y1, x2, y2, w: x2 - x1, h: y2 - y1 };
    }

    function getTileIndexRange(level, vis, ring = 0) {
      const step = TILE_SIZE / level;
      const cols = Math.max(1, Math.ceil((vis.layoutW * level) / TILE_SIZE));
      const rows = Math.max(1, Math.ceil((vis.layoutH * level) / TILE_SIZE));
      const c0 = Math.max(0, Math.floor(vis.x1 / step) - ring);
      const r0 = Math.max(0, Math.floor(vis.y1 / step) - ring);
      const c1 = Math.min(cols - 1, Math.floor((vis.x2 - 1e-6) / step) + ring);
      const r1 = Math.min(rows - 1, Math.floor((vis.y2 - 1e-6) / step) + ring);
      return { c0, r0, c1, r1 };
    }

    function rectsIntersect(a, b, pad = 0) {
      return a.x1 < b.x2 + pad && a.x2 > b.x1 - pad && a.y1 < b.y2 + pad && a.y2 > b.y1 - pad;
    }

    function rememberTile(entry) {
      if (tileCache.has(entry.key)) tileCache.delete(entry.key);
      tileCache.set(entry.key, entry);
      while (tileCache.size > TILE_CACHE_MAX) {
        const oldest = tileCache.keys().next().value;
        const rm = tileCache.get(oldest);
        tileCache.delete(oldest);
        rm?.canvas?.remove();
      }
    }

    function attachTile(entry) {
      const canvas = entry.canvas;
      canvas.style.left = `${entry.x}px`;
      canvas.style.top = `${entry.y}px`;
      canvas.style.width = `${entry.w}px`;
      canvas.style.height = `${entry.h}px`;
      canvas.style.zIndex = String(entry.level);
      if (canvas.parentNode !== tileLayer) tileLayer.appendChild(canvas);
    }

    function syncTileLayerDom(level, vis) {
      if (!tileLayer) return;
      if (level <= 0 || destroyed) {
        tileLayer.replaceChildren();
        tileLayer.classList.add("hidden");
        return;
      }
      tileLayer.classList.remove("hidden");
      const pad = TILE_SIZE / Math.max(level, 1);
      const keep = new Set();
      for (const entry of tileCache.values()) {
        if (entry.level > level) continue;
        const rect = { x1: entry.x, y1: entry.y, x2: entry.x + entry.w, y2: entry.y + entry.h };
        if (!rectsIntersect(rect, vis, pad)) continue;
        attachTile(entry);
        keep.add(entry.key);
      }
      for (const node of [...tileLayer.children]) {
        if (!keep.has(node.dataset?.tile || "")) node.remove();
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

    function pumpTileQueue() {
      tileQueue.sort((a, b) => a.priority - b.priority);
      const level = pickTileLevel(pz.scale);
      while (tileWorkers < TILE_MAX_CONCURRENT && tileQueue.length) {
        const job = tileQueue.shift();
        if (!job || tileCache.has(job.key) || tileInflight.has(job.key)) continue;
        if (job.level !== level) continue;
        tileWorkers += 1;
        renderTileJob(job).finally(() => {
          tileWorkers = Math.max(0, tileWorkers - 1);
          pumpTileQueue();
        });
      }
    }

    async function renderTileJob(job) {
      const gen = tileGen;
      const rect = getTileLayoutRect(job.level, job.col, job.row);
      if (rect.w < 1 || rect.h < 1 || !pdfDoc) return;

      const layoutToLogicalX = logicalWidth / layoutW;
      const layoutToLogicalY = logicalHeight / layoutH;
      const visLogX = rect.x1 * layoutToLogicalX;
      const visLogY = rect.y1 * layoutToLogicalY;
      const visLogW = rect.w * layoutToLogicalX;
      const visLogH = rect.h * layoutToLogicalY;

      let pixelW = Math.max(1, Math.round(rect.w * job.level));
      let pixelH = Math.max(1, Math.round(rect.h * job.level));
      let pdfScale = (pixelW * dpi) / (visLogW * 72);
      const maxPdfScale = (dpi / 72) * DETAIL_MAX_SCALE_VS_DPI;
      if (pdfScale > maxPdfScale) {
        pdfScale = maxPdfScale;
        pixelW = Math.max(1, Math.round((visLogW * pdfScale * 72) / dpi));
        pixelH = Math.max(1, Math.round((visLogH * pdfScale * 72) / dpi));
      }

      const page = await pdfDoc.getPage(pageIndex);
      if (gen !== tileGen || destroyed) return;

      const vp = page.getViewport({ scale: pdfScale });
      const srcX = (visLogX / logicalWidth) * vp.width;
      const srcY = (visLogY / logicalHeight) * vp.height;
      const srcW = (visLogW / logicalWidth) * vp.width;
      const srcH = (visLogH / logicalHeight) * vp.height;
      if (srcW < 1 || srcH < 1) return;

      const canvas = document.createElement("canvas");
      canvas.className = "pdf-tile";
      canvas.width = pixelW;
      canvas.height = pixelH;
      canvas.dataset.tile = job.key;
      const ctx = canvas.getContext("2d", { alpha: false });
      ctx.fillStyle = "#FFFFFF";
      ctx.fillRect(0, 0, pixelW, pixelH);
      const task = page.render({
        canvasContext: ctx,
        viewport: vp,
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
        if (!isRenderCancelled(err)) console.warn("[pdf-viewer] tile render", err);
        return;
      } finally {
        tileInflight.delete(job.key);
      }
      if (gen !== tileGen || destroyed) return;

      const entry = {
        key: job.key,
        level: job.level,
        x: rect.x1,
        y: rect.y1,
        w: rect.w,
        h: rect.h,
        canvas,
      };
      rememberTile(entry);
      const vis = getVisibleLayoutRect();
      if (vis && rectsIntersect({ x1: entry.x, y1: entry.y, x2: entry.x + entry.w, y2: entry.y + entry.h }, vis, 1)) {
        attachTile(entry);
      }
    }

    function fetchVisibleTiles(level, vis) {
      if (destroyed || level <= 0) return;
      const visible = collectTileKeys(level, getTileIndexRange(level, vis, 0));
      const prefetch = collectTileKeys(level, getTileIndexRange(level, vis, TILE_PREFETCH_RING));
      const prefetchSet = new Set(prefetch.map((j) => j.key));
      tileQueue = tileQueue.filter((j) => j.level === level && prefetchSet.has(j.key));
      const visibleSet = new Set(visible.map((j) => j.key));
      visible.forEach((j) => enqueueTileJob(j, 0));
      prefetch.forEach((j) => {
        if (!visibleSet.has(j.key)) enqueueTileJob(j, 1);
      });
      pumpTileQueue();
    }

    function collectTileKeys(level, range) {
      const keys = [];
      if (range.c1 < range.c0 || range.r1 < range.r0) return keys;
      for (let row = range.r0; row <= range.r1; row += 1) {
        for (let col = range.c0; col <= range.c1; col += 1) {
          keys.push({ key: tileKey(level, col, row), level, col, row });
        }
      }
      return keys;
    }

    function syncTileLayer() {
      if (destroyed || !pdfDoc) return;
      const vis = getVisibleLayoutRect();
      if (!vis) {
        tileLayer?.replaceChildren();
        tileLayer?.classList.add("hidden");
        return;
      }
      const level = pickTileLevel(pz.scale);
      syncTileLayerDom(level, vis);
      if (tileFetchTimer) clearTimeout(tileFetchTimer);
      tileFetchTimer = window.setTimeout(() => {
        tileFetchTimer = 0;
        fetchVisibleTiles(level, vis);
      }, TILE_FETCH_DEBOUNCE_MS);
    }

    function scheduleTileSync() {
      if (tileSyncRaf || destroyed) return;
      tileSyncRaf = requestAnimationFrame(() => {
        tileSyncRaf = 0;
        syncTileLayer();
      });
    }

    function onWheel(e) {
      if (destroyed) return;
      e.preventDefault();
      markInteracting();
      const rect = viewport.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const prev = pz.scale;
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      pz.scale = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, pz.scale * factor));
      pz.tx = mx - (mx - pz.tx) * (pz.scale / prev);
      pz.ty = my - (my - pz.ty) * (pz.scale / prev);
      pz.apply();
    }

    function onMouseDown(e) {
      if (destroyed || e.button !== 0) return;
      if (onPointerDown?.(e)) return;
      pz.dragging = true;
      pz.lastX = e.clientX;
      pz.lastY = e.clientY;
      viewport.classList.add("grabbing");
      markInteracting();
    }

    function onMouseMove(e) {
      if (!pz.dragging || destroyed) return;
      markInteracting();
      pz.tx += e.clientX - pz.lastX;
      pz.ty += e.clientY - pz.lastY;
      pz.lastX = e.clientX;
      pz.lastY = e.clientY;
      pz.apply();
    }

    function onMouseUp() {
      pz.dragging = false;
      viewport.classList.remove("grabbing");
    }

    let resetHandler = null;
    if (resetBtn) {
      resetHandler = () => {
        if (onReset) onReset();
        pz.fitImage();
      };
      resetBtn.addEventListener("click", resetHandler);
    }

    viewport.onwheel = onWheel;
    viewport.addEventListener("mousedown", onMouseDown);
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);

    const ready = (async () => {
      try {
        pdfDoc = await loadPdfDocument(pdfUrl);
        if (destroyed) return pz;
        const offscreen = document.createElement("canvas");
        const dim = await renderPageToCanvas(offscreen, { forPreview: true });
        if (destroyed) return pz;
        previewEntry = dim;
        previewCanvas.width = dim.previewWidth;
        previewCanvas.height = dim.previewHeight;
        const ctx = previewCanvas.getContext("2d", { alpha: false });
        ctx.drawImage(offscreen, 0, 0);
        previewCanvas.classList.remove("hidden");
        applyLayoutDimensions();
        if (destroyed) return pz;
        pz.handleImageLoad();
        return pz;
      } catch (err) {
        if (destroyed) return pz;
        throw err;
      }
    })();

    pz.ready = ready;
    return pz;
  }

  global.PdfTileViewer = {
    probeLogicalSize,
    sizesAligned,
    aspectRatiosAligned,
    canPairPngWithPdf,
    create: createPdfTileViewer,
  };
})(window);
