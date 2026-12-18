# review-gateway

> 本目录仅为导航 stub。实现：`pipeline_all/drawing_review_service/`。

对外 API、任务入队与编排、**规则中心**、审核报告聚合、内置 Demo UI。

## 状态

| 项 | 说明 |
|----|------|
| 实现 | ✅ `pipeline_all/drawing_review_service` |
| 下游 | text-extract / **dimension** / audit-model / config-schema / standard |
| 编排 | 分轨解析 + 分轨审核入队（文本/标注审完即释放 Worker） |

## 现代码位置

```
pipeline_all/drawing_review_service/
├── api/app.py
├── jobs/manager.py         # 分轨 schedule / ARQ
├── rules/
├── parse/                  # orchestrator + dimension_client + text_extract_client
├── template_config/client.py   # shim → config-schema
├── standards/client.py         # shim → standard
└── web/
```

## 启动

```bash
cd pipeline_all
python -m drawing_review_service.cli serve --port 8080
python -m drawing_review_service.cli worker   # queue.enabled 时
```

Compose：见 [deploy/README.md](../../deploy/README.md)。

## 相关文档

- [仓库与源码真相](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)
- [服务边界](../../docs/architecture/服务边界与-gateway-职责.md)
- [对外 API](../../docs/engineering/review-gateway-api.md)
