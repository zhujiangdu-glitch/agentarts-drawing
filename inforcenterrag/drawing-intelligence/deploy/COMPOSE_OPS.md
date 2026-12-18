# Compose 启停与重启（现场速查）

现场有两套栈，目录不同，**分别执行**。

---

## 业务栈（约 10+ 个容器）

```bash
cd /data/drawing-review-package/product/deploy

docker compose ps          # 看有哪些
docker compose stop        # 全部停止（容器还在，配置保留）
docker compose start       # 再全部启动
docker compose restart     # 全部重启

# 只动某几个
docker compose restart gateway gateway-worker
docker compose stop text-extract text-extract-worker
```

---

## 算力栈（单独目录）

```bash
cd /data/drawing-review-package/ai-model-service/deploy

docker compose stop        # 或 restart / start
docker compose restart
docker compose start
```

---

## 常用对比


| 目的                  | 命令                                             |
| ------------------- | ---------------------------------------------- |
| 临时停、还要再开            | `docker compose stop` → `start`                |
| 整栈重启                | `docker compose restart`                       |
| 改配置后重建              | `docker compose up -d --force-recreate`        |
| 彻底拆掉容器（默认不删 volume） | `docker compose down`                          |
| 现场离线再起              | `docker compose up -d --no-build --pull never` |


