# 量化实验控制台 · 产品原则

> 本服务（:8091）是**评测操作系统**，不是第二套业务审图 UI。

## 五工作区（信息架构）

| 工作区 | 回答的问题 | 落盘 |
|--------|------------|------|
| A 数据集 | 我评的是什么？GT 覆盖如何？ | `eval/datasets/` |
| B 实验 Run | 这次怎么跑的？ | `eval/runs/{run_id}/manifest.json` |
| C 链路溯源 | 错在哪一层？ | `eval/runs/.../stages/`（pred） |
| D 真值修订 | 专家确认 / 接纳 pred | **写回** `eval/datasets/.../gt/` |
| E 报告与对比 | 比上次好了吗？ | `eval/runs/.../report.md` |

## 硬原则

1. **推理复用 gateway(:8080)**，8091 只编排与观察。
2. **规则包复用 8080** 已构建的那套；manifest 记录 `rule_ids` / `package_ids` / 可选规则快照 hash。
3. **pred 写 run，GT 写 dataset**：专家「接纳 pred」是建库，不改写历史 run。
4. **缺 GT 的报告章节留空**，不编假指标。
5. **失败三类**：`infra`（队列/超时/429）· `pipeline`（某轨 failed）· `audit_content`（规则 FAIL，**不算 run 失败**）。
