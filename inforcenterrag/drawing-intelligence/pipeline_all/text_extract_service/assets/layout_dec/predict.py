#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单张图片 RT-DETR 推理 → 保存 JSON（遗留调试脚本）。

默认权重：仅 ``model_weights/registry.yaml`` → ``layout_rtdetr``（禁止旁路 .pt）。
"""

import json
import sys
from pathlib import Path

from ultralytics import RTDETR

_PIPELINE_ALL = Path(__file__).resolve().parents[3]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from pipeline_shared.model_registry import try_resolve_model_weights

_path = try_resolve_model_weights("layout_rtdetr")
WEIGHTS = str(_path) if _path else ""

IMAGE = ""  # 填写待推理图片路径，或通过改此常量
OUT_JSON = "./output.json"


def main():
    if not IMAGE:
        raise SystemExit("请设置 IMAGE 为待推理图片路径")
    img_path = Path(IMAGE)
    model = RTDETR(WEIGHTS)
    r = model.predict(source=str(img_path), imgsz=1280, conf=0.5, verbose=False)[0]

    names = model.names
    h, w = int(r.orig_shape[0]), int(r.orig_shape[1])
    detections = []
    if r.boxes is not None and len(r.boxes) > 0:
        xyxy = r.boxes.xyxy.cpu().numpy()
        cls = r.boxes.cls.cpu().numpy().astype(int)
        conf = r.boxes.conf.cpu().numpy()
        for i in range(len(xyxy)):
            x1, y1, x2, y2 = map(float, xyxy[i].tolist())
            detections.append(
                {
                    "class_id": int(cls[i]),
                    "class_name": names.get(int(cls[i]), str(int(cls[i]))),
                    "confidence": float(conf[i]),
                    "xyxy": [x1, y1, x2, y2],
                }
            )

    out = {
        "image": str(img_path),
        "weights": WEIGHTS,
        "image_size": {"width": w, "height": h},
        "detections": detections,
    }
    Path(OUT_JSON).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT_JSON} ({len(detections)} boxes) via {WEIGHTS}")


if __name__ == "__main__":
    main()
