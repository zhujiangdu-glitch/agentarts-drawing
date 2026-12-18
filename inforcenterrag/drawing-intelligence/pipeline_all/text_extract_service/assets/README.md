# text-extract 资产目录

**归属**：`text_extract_service`（非独立进程）。

物理路径：`pipeline_all/text_extract_service/assets/`。  
顶层导航入口（与 `paper2slices` 同级）：`pipeline_all/text_coord` → 本目录的 **symlink**。

| 内容 | 用途 |
|------|------|
| `002_vlm_text_region_demo.py` | VLM 四块提取（动态 import） |
| `fonts/` | OCR/可视化 CJK 字体 |
| `layout_dec/` | 版面调试脚本；**权重只走** `model_weights/registry.yaml` → `layout_rtdetr`（勿在本目录放 `.pt`） |
| `003_layout_ocr_vlm_pipeline.py` | 遗留 shim → 规范模块 |

曾用名：`vlm提取文本区域坐标/`（已改为 `text_coord`）。
