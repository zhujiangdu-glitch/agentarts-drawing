# 跨服务契约（contracts）

本目录存放 **OpenAPI 3.0** 与 **JSON Schema**，供 Gateway、下游服务与同事侧实现对齐。

> 运行时 Python 类型在 `pipeline_all/pipeline_shared/`，**不是**本目录。区分见 [REPO_AND_SOURCE_OF_TRUTH §4](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)。

## 文件索引

| 文件 | 服务 | 状态 |
|------|------|------|
| [text-extract.openapi.yaml](text-extract.openapi.yaml) | text-extract-service :8070 | 草稿 |
| [audit-model.openapi.yaml](audit-model.openapi.yaml) | audit-model-service :8071 | 草稿 |
| [audit-engine.openapi.yaml](audit-engine.openapi.yaml) | audit-engine-service :8075 | 草稿 |
| [config-schema.openapi.yaml](config-schema.openapi.yaml) | config-schema-service :8072 | **v0.1.0 对齐现网** |
| [standard.openapi.yaml](standard.openapi.yaml) | standard-service :8073 | **v0.1.0 对齐现网** |
| [annotation-extract.openapi.yaml](annotation-extract.openapi.yaml) | 同事标注服务 | 占位 |
| [schemas/unified-drawing.schema.json](schemas/unified-drawing.schema.json) | 共享 | 草稿 |

## Gateway 与下游路径对照

| 前端 / 第三方 | Gateway | 下游（直连联调） |
|---------------|---------|------------------|
| 模板配置 | `/api/template-config/*` | `8072` `/v1/template-config/*` |
| 标准管理 | `/api/standards/*` | `8073` `/v1/standards/*` |
| 文本四块 | （不暴露） | `8070` `/v1/jobs` |
| 模型审核 | （不暴露） | `8071` `/v1/audit/run` |
| 代码审核 | （不暴露） | `8075` `/v1/audit/run` |

## 原则

1. **大文件走路径**：HTTP body 传磁盘路径或 JSON，不传 PDF base64（upload 接口除外）。
2. **版本字段**：`info.version` 与破坏性变更同步 bump。
3. **错误格式**：FastAPI 默认 `{ "detail": "..." }`。
4. **异步语义**：standard / template 上传后后台线程处理，契约以「上传 + 轮询 GET」描述，不拆未实现的 slice/extract 步骤接口。

## 生成与校验

```bash
pip install datamodel-code-generator
datamodel-codegen --input schemas/unified-drawing.schema.json --output-model-type pydantic_v2.BaseModel
```

## 现网参考

| 能力 | 参考 |
|------|------|
| Gateway 聚合 API | [review-gateway-api.md](../../docs/engineering/review-gateway-api.md) |
| 配置开关 | [配置参数说明.md](../../docs/engineering/配置参数说明.md) |
