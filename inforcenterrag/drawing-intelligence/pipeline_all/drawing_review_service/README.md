# 工程图纸智能审核服务（review-gateway）

基于解析 pipeline（文本四块 + 标注提取）的审图网关：规则中心、任务编排、报告与 Demo UI。

审核执行由下游承担：

- **自然语言规则** → `audit-model-service`（LLM/VLM）
- **结构化规则** → `audit-engine-service`（可解释代码审核）

Gateway 按 `rule_category` 自动分流，无需任务级选引擎。

## 功能

- **输入格式**：PNG/JPG 等图像 + **单页/多页 PDF**（可选页码：第1页 / 全部页 / 1,3-5）
- **规则类型 A**：文本区域审核（标题栏 / 明细栏 / 变更栏 / 技术要求）
- **规则类型 B**：已知类别标注审核（gdt / dimension / hole / roughness 等）
- **录入形态**：自然语言（模型审）与结构化条件（代码审）
- **ReviewJob**：上传 → 解析 → 规则审核 → 报告；多页 PDF 每页一个任务
- **解析结果页**：文本四块表格 + YOLO 标注列表（含切图链接）
- **历史任务**：查看解析 / 审核报告 / **删除**
- **Web UI**：规则配置、任务执行、解析展示、报告可视化（含模型/代码审核标识）

## 快速开始

```bash
cd /path/to/drawing-intelligence
export PYTHONPATH=$PWD/pipeline_all

# 一键：./scripts/run_local_stack.sh
# 或见 DEVELOPMENT.md

# 配置见 config/review-gateway.yaml
# Token：config/shared.local.yaml

python -m drawing_review_service.cli seed-rules
python -m drawing_review_service.cli serve --host 0.0.0.0 --port 8080
```

详见产品根 [DEVELOPMENT.md](../../DEVELOPMENT.md)、[审核双路径](../../docs/architecture/审核双路径与audit-engine.md)。
