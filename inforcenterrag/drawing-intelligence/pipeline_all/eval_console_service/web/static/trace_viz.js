/* 溯源 / 单节点校验：图纸 + 框选叠加可视化（滚轮缩放 / 拖拽平移 / 选中居中） */
function createTraceViz() {
  let canvas, ctx, img = null;
  let items = [];
  let selectedId = null;
  let baseScale = 1;
  let userZoom = 1;
  let offsetX = 0;
  let offsetY = 0;
  let pageW = 0;
  let pageH = 0;
  let onSelect = null;
  let dragging = false;
  let dragMoved = false;
  let lastX = 0;
  let lastY = 0;
  /** 定位放大：选中框相对视口的目标占比（越大框越大） */
  let focusFill = 0.45;
  /** 有选中时，非选中框的描边/填充透明度（0~1，1=不降） */
  let otherOpacity = 0.5;
  let lastImageUrl = "";

  function init(canvasEl, selectCb) {
    canvas = canvasEl;
    ctx = canvas.getContext("2d");
    onSelect = selectCb;
    if (canvas.dataset.traceVizBound === "1") return;
    canvas.dataset.traceVizBound = "1";
    canvas.addEventListener("click", onClick);
    canvas.addEventListener("mousedown", onMouseDown);
    canvas.addEventListener("mousemove", onMouseMove);
    canvas.addEventListener("mouseup", onMouseUp);
    canvas.addEventListener("mouseleave", onMouseUp);
    canvas.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("resize", () => {
      if (!img || !canvas || !document.body.contains(canvas)) return;
      const cam = getCamera();
      const { cw, ch } = canvasSize();
      canvas.width = cw;
      canvas.height = ch;
      const sx = cw / pageW;
      const sy = ch / pageH;
      baseScale = Math.min(sx, sy, 1) || 1;
      userZoom = cam.userZoom;
      offsetX = cam.offsetX;
      offsetY = cam.offsetY;
      redraw();
    });
  }

  function scale() {
    return baseScale * userZoom;
  }

  function setFocusFill(ratio) {
    const r = Number(ratio);
    if (!Number.isFinite(r)) return;
    focusFill = Math.max(0.15, Math.min(0.9, r));
  }

  function getFocusFill() {
    return focusFill;
  }

  function setOtherOpacity(v) {
    const n = Number(v);
    if (!Number.isFinite(n)) return;
    otherOpacity = Math.max(0.05, Math.min(1, n));
    redraw();
  }

  function getOtherOpacity() {
    return otherOpacity;
  }

  function getCamera() {
    return {
      userZoom,
      offsetX,
      offsetY,
      baseScale,
      pageW,
      pageH,
      selectedId,
      imageUrl: lastImageUrl,
    };
  }

  function applyCamera(cam) {
    if (!cam) return;
    if (cam.userZoom != null) userZoom = cam.userZoom;
    if (cam.offsetX != null) offsetX = cam.offsetX;
    if (cam.offsetY != null) offsetY = cam.offsetY;
    if (cam.selectedId !== undefined) selectedId = cam.selectedId;
  }

  function setItems(list, opts) {
    items = list || [];
    if (!(opts && opts.keepSelection)) selectedId = null;
    redraw();
  }

  function setStage(view, opts) {
    const preserve = !!(opts && opts.preserveCamera);
    const cam = preserve ? getCamera() : null;
    const url = (view && view._image_url) || "";
    items = (view && view.overlay && view.overlay.items) || [];
    pageW = (view && view.page_size && view.page_size.width) || 0;
    pageH = (view && view.page_size && view.page_size.height) || 0;
    const asset = view && view.image_asset;
    if (!preserve) {
      selectedId = null;
      userZoom = 1;
      offsetX = 0;
      offsetY = 0;
      lastImageUrl = "";
    }
    // 仅换框：已有底图且未给出新 URL 时，不要用空 src 冲掉图片
    if (preserve && img && !url) {
      if (!pageW) pageW = img.naturalWidth;
      if (!pageH) pageH = img.naturalHeight;
      applyCamera(cam);
      redraw();
      return;
    }
    if (!asset && !url) {
      img = null;
      lastImageUrl = "";
      clear();
      drawPlaceholder("暂无图纸预览");
      return;
    }
    if (preserve && img && url && url === lastImageUrl) {
      if (!pageW) pageW = img.naturalWidth;
      if (!pageH) pageH = img.naturalHeight;
      applyCamera(cam);
      redraw();
      return;
    }
    if (!url) {
      img = null;
      lastImageUrl = "";
      clear();
      drawPlaceholder("图片地址缺失");
      return;
    }
    const image = new Image();
    image.onload = () => {
      img = image;
      lastImageUrl = url;
      if (!pageW) pageW = img.naturalWidth;
      if (!pageH) pageH = img.naturalHeight;
      if (preserve && cam && cam.imageUrl === url) {
        const { cw, ch } = canvasSize();
        canvas.width = cw;
        canvas.height = ch;
        const sx = cw / pageW;
        const sy = ch / pageH;
        baseScale = Math.min(sx, sy, 1) || 1;
        applyCamera(cam);
        redraw();
      } else {
        fit();
      }
    };
    image.onerror = () => {
      img = null;
      lastImageUrl = "";
      drawPlaceholder("图片加载失败");
    };
    image.src = url;
  }

  function canvasSize() {
    const wrap = canvas.parentElement;
    const pad = 8;
    const cw = Math.max(120, wrap.clientWidth - pad * 2);
    const ch = Math.max(200, wrap.clientHeight - pad);
    return { cw, ch };
  }

  function fit() {
    if (!canvas || !img) return;
    const { cw, ch } = canvasSize();
    canvas.width = cw;
    canvas.height = ch;
    const sx = cw / pageW;
    const sy = ch / pageH;
    baseScale = Math.min(sx, sy, 1);
    userZoom = 1;
    offsetX = (cw - pageW * baseScale) / 2;
    offsetY = (ch - pageH * baseScale) / 2;
    redraw();
  }

  function bboxToCanvas(bbox) {
    const [x1, y1, x2, y2] = bbox;
    const s = scale();
    return [
      offsetX + x1 * s,
      offsetY + y1 * s,
      offsetX + x2 * s,
      offsetY + y2 * s,
    ];
  }

  function strokeForItem(it, sel) {
    if (sel) return "#ffb020";
    if (it.stroke) return it.stroke;
    const v = String(it.verdict || "").toLowerCase();
    if (v === "exact" || v === "ok") return "#16a34a";
    if (v === "miss") return "#f59e0b";
    if (v === "wrong") return "#dc2626";
    if (v === "skip" || v === "partial") return "#64748b";
    const kind = it.kind || "";
    if (kind === "text_area") return "#9b59b6";
    if (kind === "layout_region") return "#3d9bff";
    if (kind === "audit_region") return "#e74c3c";
    return "#2ecc71";
  }

  function fillForItem(it, sel) {
    // 结构化字段/表行：未选中时不铺半透明蒙版（多框叠加会变成整表深罩），只留描边
    const kind = String(it.kind || "");
    if (!sel && (kind === "text_field" || kind === "table_row" || kind === "table_header_cell" || kind === "table_header_band")) {
      return "rgba(0,0,0,0)";
    }
    if (sel) return "rgba(255,176,32,0.18)";
    const v = String(it.verdict || "").toLowerCase();
    if (v === "exact" || v === "ok") return "rgba(22,163,74,0.16)";
    if (v === "miss") return "rgba(245,158,11,0.18)";
    if (v === "wrong") return "rgba(220,38,38,0.16)";
    return "rgba(61,155,255,0.12)";
  }

  function redraw() {
    if (!ctx || !canvas) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#1a2332";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    if (!img) return;
    const s = scale();
    ctx.drawImage(img, offsetX, offsetY, pageW * s, pageH * s);
    const hasSel = !!selectedId;
    items.forEach((it) => {
      const bb = it.bbox;
      if (!bb) return;
      const [x1, y1, x2, y2] = bboxToCanvas(bb);
      const sel = it.id === selectedId || (selectedId && it.parent_id === selectedId);
      const dim = hasSel && !sel;
      ctx.save();
      if (dim) ctx.globalAlpha = otherOpacity;
      ctx.lineWidth = sel ? 2.5 : 1.2;
      ctx.strokeStyle = strokeForItem(it, sel);
      ctx.fillStyle = fillForItem(it, sel);
      ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
      ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
      if (sel && it.label) {
        ctx.fillStyle = "rgba(0,0,0,0.65)";
        const tw = Math.min(180, ctx.measureText(String(it.label)).width + 8);
        ctx.fillRect(x1, Math.max(0, y1 - 16), tw, 16);
        ctx.fillStyle = "#fff";
        ctx.font = "10px sans-serif";
        ctx.fillText(String(it.label).slice(0, 28), x1 + 4, Math.max(11, y1 - 4));
      }
      ctx.restore();
    });
  }

  function drawPlaceholder(msg) {
    if (!ctx || !canvas) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#1a2332";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#8a97a8";
    ctx.font = "13px sans-serif";
    ctx.fillText(msg, 20, 36);
  }

  function clear() {
    if (!canvas) return;
    const { cw, ch } = canvasSize();
    canvas.width = cw;
    canvas.height = ch;
    lastImageUrl = "";
    drawPlaceholder("选择图纸查看");
  }

  function onWheel(ev) {
    if (!img) return;
    ev.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const s0 = scale();
    const wx = (mx - offsetX) / s0;
    const wy = (my - offsetY) / s0;
    const factor = ev.deltaY < 0 ? 1.12 : 0.89;
    userZoom = Math.max(0.15, Math.min(12, userZoom * factor));
    const s1 = scale();
    offsetX = mx - wx * s1;
    offsetY = my - wy * s1;
    redraw();
  }

  function onMouseDown(ev) {
    if (!img) return;
    dragging = true;
    dragMoved = false;
    lastX = ev.clientX;
    lastY = ev.clientY;
    canvas.style.cursor = "grabbing";
  }

  function onMouseMove(ev) {
    if (!dragging) return;
    const dx = ev.clientX - lastX;
    const dy = ev.clientY - lastY;
    if (Math.abs(dx) + Math.abs(dy) > 2) dragMoved = true;
    lastX = ev.clientX;
    lastY = ev.clientY;
    offsetX += dx;
    offsetY += dy;
    redraw();
  }

  function onMouseUp() {
    dragging = false;
    if (canvas) canvas.style.cursor = "grab";
  }

  function hitTest(x, y) {
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i];
      if (!it.bbox) continue;
      const [x1, y1, x2, y2] = bboxToCanvas(it.bbox);
      if (x >= x1 && x <= x2 && y >= y1 && y <= y2) return it;
    }
    return null;
  }

  function onClick(ev) {
    if (dragMoved || !items.length) return;
    const rect = canvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const hit = hitTest(x, y);
    const focusId = hit ? (hit.parent_id || hit.id) : null;
    if (focusId) focusItem(focusId, { notify: true });
    else {
      selectedId = null;
      redraw();
      if (onSelect) onSelect(null);
    }
  }

  function selectItem(id) {
    selectedId = id;
    redraw();
  }

  /** 高亮并居中放大到目标框（focusFill 控制框在视口中的占比） */
  function focusItem(id, opts) {
    const notify = !(opts && opts.notify === false);
    selectedId = id;
    const it = items.find((x) => x.id === id) || items.find((x) => x.parent_id === id);
    if (it && it.bbox && canvas && img && pageW && pageH) {
      const [x1, y1, x2, y2] = it.bbox.map(Number);
      const bw = Math.max(8, x2 - x1);
      const bh = Math.max(8, y2 - y1);
      const cx = (x1 + x2) / 2;
      const cy = (y1 + y2) / 2;
      const { cw, ch } = canvasSize();
      canvas.width = cw;
      canvas.height = ch;
      const sx = cw / pageW;
      const sy = ch / pageH;
      baseScale = Math.min(sx, sy, 1) || 1;
      const targetScale = Math.min(
        (cw * focusFill) / bw,
        (ch * focusFill) / bh,
        baseScale * 10
      );
      userZoom = Math.max(0.2, Math.min(12, targetScale / baseScale));
      const s = scale();
      offsetX = cw / 2 - cx * s;
      offsetY = ch / 2 - cy * s;
    }
    redraw();
    if (notify && onSelect) {
      const hit = items.find((x) => x.id === id) || { id };
      onSelect(hit);
    }
  }

  function getPageSize() {
    if (!pageW || !pageH) return null;
    return { width: pageW, height: pageH };
  }

  function getStage() {
    return {
      image_asset: lastImageUrl ? "1" : "",
      _image_url: lastImageUrl || "",
      page_size: getPageSize() || {},
      overlay: { items: items.slice() },
    };
  }

  return {
    init,
    setStage,
    setItems,
    fit,
    clear,
    selectItem,
    focusItem,
    setFocusFill,
    getFocusFill,
    setOtherOpacity,
    getOtherOpacity,
    getCamera,
    applyCamera,
    redraw,
    getPageSize,
    getStage,
  };
}

const TraceViz = createTraceViz();
