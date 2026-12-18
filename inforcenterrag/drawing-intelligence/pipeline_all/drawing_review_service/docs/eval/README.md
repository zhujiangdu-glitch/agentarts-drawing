# 量化实验文档

本目录存放**可复制的模板**；实验数据与报告归档建议放在 `eval/` 目录。

## 文档索引

| 文件 | 说明 |
|------|------|
| **[真值体系构建说明.md](真值体系构建说明.md)** | **数据集与 GT 构建方法（主文档）** |
| [../量化实验报告框架.md](../量化实验报告框架.md) | 总框架：分层、指标清单、目录规范 |
| [实验报告模板.md](实验报告模板.md) | 单次实验报告（复制到 `eval/runs/{run_id}/report.md`） |
| [templates/manifest.yaml](templates/manifest.yaml) | 实验版本 manifest |
| [templates/dataset.json](templates/dataset.json) | 数据集索引 |
| [templates/gt-audit.json](templates/gt-audit.json) | 审核 GT |
| [templates/gt-annotations.json](templates/gt-annotations.json) | 标注解析 GT |
| [templates/gt-text_areas.json](templates/gt-text_areas.json) | 文本四块 GT（二期可选） |

## 填写示例（假数据）

| 路径 | 说明 |
|------|------|
| [../../eval/examples/README.md](../../eval/examples/README.md) | 示例总说明 |
| [../../eval/runs/example_baseline_v0/report.md](../../eval/runs/example_baseline_v0/report.md) | **完整填表示例**（baseline） |
| [../../eval/runs/example_candidate_v1/report.md](../../eval/runs/example_candidate_v1/report.md) | **A/B 对比示例**（candidate vs baseline） |
| [../../eval/datasets/example_smoke_v0/](../../eval/datasets/example_smoke_v0/) | 虚构 Smoke 数据集 + GT |

> 示例中所有指标、结论均标注 **【示例·假数据】**，勿当作真实评测结果。

## 建议工作流

1. 阅读 **[真值体系构建说明.md](真值体系构建说明.md)**，按各 GT 章节整理 LabelMe 与审核真值
2. 阅读 `example_baseline_v0/report.md` 熟悉报告写法
3. 从 `templates/` 复制 manifest 等 JSON 模板；实验报告见 [实验报告模板.md](实验报告模板.md)
4. 每次实验在 `eval/runs/{run_id}/` 归档；报告填哪些章节见真值体系说明「与实验报告模板的映射」
