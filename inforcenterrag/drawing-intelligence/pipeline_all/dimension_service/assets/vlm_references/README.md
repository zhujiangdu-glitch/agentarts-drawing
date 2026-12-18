# VLM 提示词参考图

本目录存放随 VLM 请求一并发送的 **符号对照 / few-shot 参考图**（非待识别切片）。

| 文件 | 用途 |
|------|------|
| `reference_hole_symbols.png` | 孔标注：↧ 深度、⌴ 沉孔、⌵ 埋头 符号形态对照 |

配置入口：`config/default.yaml` → `symbol_detection_vlm.vlm.prompt_reference_images`
