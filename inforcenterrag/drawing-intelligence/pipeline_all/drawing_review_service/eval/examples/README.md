# 量化实验 · 示例（假数据）

> **【重要】本目录及关联的 `eval/datasets/example_smoke_v0/`、`eval/runs/example_*` 均为演示用虚构数据，仅用于理解文档结构与填写方式，不代表真实评测结果。**

## 示例内容

| 路径 | 说明 |
|------|------|
| `../datasets/example_smoke_v0/` | 虚构 Smoke 数据集（3 张图、5 条规则 GT） |
| `../runs/example_baseline_v0/` | 虚构 baseline 实验 run |
| `../runs/example_candidate_v1/` | 虚构 candidate run（演示与 baseline 对比） |

## 如何使用

1. 阅读 `example_baseline_v0/report.md` 了解完整报告写法
2. 对照 `example_candidate_v1/report.md` 看 delta 对比表
3. 复制 `../datasets/example_smoke_v0/` 结构，替换为真实图纸与 GT
4. 真实实验请勿覆盖 `example_*` 目录，应新建 `eval/runs/{your_run_id}/`

## 虚构规则 ID 说明

示例中引用的 `rule_id` 与生产环境 `data/rules/` 中部分 ID 重合，**仅为演示命名方便**；GT 内容与真实规则审核结果无关。
