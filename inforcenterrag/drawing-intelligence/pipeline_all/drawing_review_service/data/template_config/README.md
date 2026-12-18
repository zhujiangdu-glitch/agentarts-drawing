# 配置管理数据（字段库 + 模板）

## 出厂 vs 本机

| 路径 | 入库 | 说明 |
|------|------|------|
| `fields.builtin.json` | ✅ | 出厂默认字段（标题/明细/变更/附加栏） |
| `config.json` | ❌ | 本机字段增量 + 隐藏出厂字段 + 模板元数据 |
| `templates/**` | ❌ | 上传的 PDF/预览，出厂为空 |

字体/颜色见 `../style_config/`（`config.builtin.json` + `_local/`）。
