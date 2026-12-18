# standard-service

标准管理：标准 PDF、版面切片、VLM 候选抽取、LLM 草稿规则与发布。

## 状态（Phase 6b + 6+ b ✅）

| 项 | 说明 |
|----|------|
| 独立进程 | ✅ `pipeline_all/standard_service` :8073 |
| Gateway 代理 | ✅ `/api/standards/*` → `/v1/standards/*` |
| 异步流水线 | 上传后：切片 → VLM 抽取 → LLM 映射 |
| 核心代码 | ✅ `standard_service/standards/`；gateway 保留 client + shim |
| 切片库 | `pipeline_all/standard_service/paper2slices/`（顶层 `paper2slices/` 为 symlink） |

## 启动

```bash
cd pipeline_all/standard_service
bash scripts/run_server.sh
```

Gateway：

```yaml
standards:
  standard_service:
    enabled: true
    base_url: http://127.0.0.1:8073
    timeout_sec: 900
```

## 代码与数据

| 模块 | 路径 |
|------|------|
| FastAPI + 核心 | `pipeline_all/standard_service/` |
| 切片依赖 | `pipeline_all/standard_service/paper2slices/` |
| 共享数据 | `pipeline_all/drawing_review_service/data/standards/`、`data/rules/` |
| Gateway 客户端 | `drawing_review_service/standards/client.py` |

## 契约

[packages/contracts/standard.openapi.yaml](../../packages/contracts/standard.openapi.yaml)

## 相关

- [仓库与源码真相](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)
- [IMPLEMENTATION_PLAN](../../docs/IMPLEMENTATION_PLAN.md)
