# 样式配置（字体库 / 颜色库）

## 双层

| 文件 | 入库 | 说明 |
|------|------|------|
| `config.builtin.json` | ✅ | 出厂字体/颜色（与产品界面默认一致） |
| `_local/config.json` | ❌ | 部署后新增/改名/隐藏，不入库 |
| `config.json` | ❌ | 旧单文件（若仍存在仅作迁移源） |

读写由 `StyleConfigManager` 合并；API 形状不变。
