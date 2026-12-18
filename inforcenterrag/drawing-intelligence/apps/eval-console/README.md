# eval-console（量化实验控制台）

> 本目录仅为导航 stub。实现：`pipeline_all/eval_console_service/`。

独立端口 **:8091**。评测操作系统，与业务 Demo(:8080) 分离。

原则见 [`pipeline_all/eval_console_service/PRINCIPLES.md`](../../pipeline_all/eval_console_service/PRINCIPLES.md)。

## 数据集一次提交

创建时在同一表单上传：

1. 图纸（多文件 / 文件夹）
2. 七类真值槽位（GT-A～G）

关联规则：`{图纸stem}_layout` / `_annotation` / `_audit` / `_text_ocr` / `_text_fields` / `_annotation_ocr` / `_annotation_vlm`。  
槽位内若未带后缀会自动补后缀。YOLO `.txt`（与 `data_test` 同类）会转为 LabelMe JSON。

已有数据集支持：覆盖率矩阵、删除数据集/图纸/某类 GT、追加 bundle。

`eval/datasets/` 与 `eval/runs/` 已 gitignore（运行时数据）。

## 启动

```bash
./scripts/run_local_stack.sh
# http://127.0.0.1:8091/
```
