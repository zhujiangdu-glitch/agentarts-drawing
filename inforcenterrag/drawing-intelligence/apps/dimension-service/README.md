# dimension-service（标注提取）

> 本目录仅为导航 stub。实现：`pipeline_all/dimension_service/`。

YOLO/OCR/VLM 标注信息提取；HTTP + ARQ（Redis DB/3）。

## 状态

| 项 | 说明 |
|----|------|
| 实现 | ✅ `pipeline_all/dimension_service` |
| 端口 | **8068** |
| Compose | `dimension` + `dimension-worker`（见 deploy） |
| Gateway | `parse.dimension_client` → 优先 `/v1/jobs` 轮询 |

## 启动（本机）

```bash
cd pipeline_all/dimension_service
./scripts/run_all.sh          # API + Worker
# 或
PIPELINE_CONFIG=../config/dimension-service.yaml python -m dimension_service.serve
python -m dimension_service.workers
```

## 相关文档

- [仓库与源码真相](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)
- [deploy/README.md](../../deploy/README.md) § 资源与队列
- [IMPLEMENTATION_PLAN 6+e](../../docs/IMPLEMENTATION_PLAN.md)
