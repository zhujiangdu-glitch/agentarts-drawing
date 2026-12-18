# text-extract-service

PDF/图像页 → **版面检测 → OCR → VLM** 四块字段。

> 本目录仅为导航 stub。实现：`pipeline_all/text_extract_service/`。

## 状态

| 项 | 说明 |
|----|------|
| 实现 | ✅ `pipeline_all/text_extract_service` :8070 |
| ARQ | Redis DB/2；API + Worker 双进程 |
| 共享类型 | `pipeline_all/pipeline_shared/` |
| 遗留资产 | `pipeline_all/text_extract_service/assets/`（顶层 `text_coord/` 为 symlink） |

## 启动

```bash
# 终端 1：API
cd pipeline_all/text_extract_service && ./scripts/run_server.sh
# 终端 2：Worker
./scripts/run_workers.sh
```

`queue.redis_url` 默认 `redis://127.0.0.1:6379/2`。

## API 要点

| 模式 | 行为 |
|------|------|
| 异步（默认） | `POST /v1/jobs` → 202，`GET /v1/jobs/{id}` 轮询 |
| 同步路径 | `POST /v1/extract/sync` 或 `queue.enabled=false` 时 `/v1/jobs` |
| 上传文件 | `POST /v1/extract/upload`（multipart，图片/PDF；无需共享盘） |

Gateway：`parse.text_extract_service.enabled` + `base_url`（默认 `http://127.0.0.1:8070`）。

## API 文档

与 dimension `docs/API.md` 对齐的集成说明：

[pipeline_all/text_extract_service/docs/API.md](../../pipeline_all/text_extract_service/docs/API.md)

## 契约

[packages/contracts/text-extract.openapi.yaml](../../packages/contracts/text-extract.openapi.yaml)

## 相关

- [仓库与源码真相](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)
- [vlm/assets 说明](../../pipeline_all/text_extract_service/assets/README.md)
