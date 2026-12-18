# data_test 评测样本说明

本目录为**版面检测 / 特殊标注检测**真值样例（YOLO txt + data.yaml），供量化实验控制台关联参考。

## 与控制台命名约定

上传到 `:8091` 数据集时，图纸与真值按 **文件名 stem** 关联，真值需带后缀：

| GT | 后缀 | 示例 |
|----|------|------|
| A 版面 | `_layout` | `10.1分离机部件_layout.txt`（YOLO）或 `.json`（LabelMe） |
| B 标注 | `_annotation` | `10.1分离机部件_annotation.txt` |
| C～G | `_audit` / `_text_ocr` / `_text_fields` / `_annotation_ocr` / `_annotation_vlm` | 暂无样例时可空 |

本目录下 `版面区域检测标签/*.txt`、`特殊标注检测标签/*.txt` 在导入控制台前，请复制并改名为 `{同名图纸stem}_layout.txt` / `{stem}_annotation.txt`，并一并上传对应图纸图片。

`*-data.yaml` 中的 `path` 指向原训练机目录，**仅作类别名参考**，控制台已内置同类默认类别映射。
