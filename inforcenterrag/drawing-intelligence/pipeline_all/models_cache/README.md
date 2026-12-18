# 开源模型离线缓存（源码树内，默认启用）

> **配置固化**：`pipeline_all/config/shared.yaml` → `models_cache.enabled: true`  
> 服务启动会调用 `models_cache.bootstrap.apply_models_cache()`，无需再手动 `source use_local_cache.sh`。

**自研检测/微调权重不在本目录，也不在本仓**，见同级 [`ai-model-service/model_weights/`](../../../ai-model-service/model_weights/README.md)。

本仓 `paddlex/` 仅占位。开源 Paddle 缓存实体在 `ai-model-service/models_cache/paddlex`。

## 目录与关联

```
pipeline_all/models_cache/paddlex/     ← Paddle 官方权重（Compose / 打包共用）
pipeline_all/config/shared.yaml        ← models_cache.enabled: true
text_extract / standard / dimension    ← 启动时 apply_models_cache()
Compose 挂载 paddlex → /root/.paddlex 与同路径双挂
```

关闭（一般不建议）：`models_cache.enabled: false` 或 `MODELS_CACHE_ENABLED=false`。

## 新业务接入了新模型，会不会自动进本目录？

| 类型 | 是否自动走 models_cache |
|------|-------------------------|
| **PaddleOCR / PaddleX**（LayoutDetection、官方 `PP-*`） | **会**（写入 `$HOME/.paddlex` → 本目录 `paddlex/`） |
| **自研 RT-DETR / YOLO / 微调 OCR** | **否** → 使用 `model_weights/` + `registry.yaml` |
| **Ultralytics** 自动下载 | 默认在 `~/.cache/ultralytics`，**不会**自动进本目录 |
| **HuggingFace / ModelScope Hub**（非 PaddleX） | 默认在各自 `~/.cache/...`，**不会**自动进本目录 |

## 预热与打包

```bash
bash models_cache/prefetch_local.sh
bash ../deploy/scripts/pack_models_cache.sh
# 自研权重校验（在算力仓）
bash ../../ai-model-service/scripts/verify_model_weights.sh
```
