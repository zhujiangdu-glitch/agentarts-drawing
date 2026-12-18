# config-schema-service

配置管理：模板 PDF 上传、VLM 抽字段、审查属性 schema。

## 状态（Phase 6a + 6+ a ✅）

| 项 | 说明 |
|----|------|
| 独立进程 | ✅ `pipeline_all/config_schema_service` :8072 |
| Gateway 代理 | ✅ `/api/template-config/*` → `/v1/template-config/*` |
| 核心代码 | ✅ `config_schema_service/template_config/`；gateway 保留 client + shim |

## 启动

```bash
cd pipeline_all/config_schema_service
bash scripts/run_server.sh
```

Gateway（`pipeline_all/config/review-gateway.yaml`）：

```yaml
template_config:
  config_schema_service:
    enabled: true
    base_url: http://127.0.0.1:8072
    timeout_sec: 300
```

## 代码与数据

| 模块 | 路径 |
|------|------|
| FastAPI + 核心 | `pipeline_all/config_schema_service/` |
| 共享数据 | `pipeline_all/drawing_review_service/data/template_config/` |
| Gateway 客户端 | `drawing_review_service/template_config/client.py` |

## 契约

[packages/contracts/config-schema.openapi.yaml](../../packages/contracts/config-schema.openapi.yaml)

## 相关

- [仓库与源码真相](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)
- [IMPLEMENTATION_PLAN](../../docs/IMPLEMENTATION_PLAN.md)
