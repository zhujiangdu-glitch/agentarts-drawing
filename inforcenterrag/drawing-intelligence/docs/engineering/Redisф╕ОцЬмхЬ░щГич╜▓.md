# Redis 与本地部署说明

> 配置写在 `pipeline_all/drawing_review_service/config/default.yaml` → `queue`，**不必**逐个 export 环境变量。

---

## 1. 你的情况：本机已有 redis 镜像

你已有：

```text
redis:7-alpine    drawing_parse_service-redis-1    Exited
```

**不必再 `docker compose pull`。** 直接启动已有容器即可：

```bash
docker start drawing_parse_service-redis-1
docker ps | grep redis          # 确认 STATUS=Up
```

该容器映射 **6379**（与 `drawing_parse_service/docker-compose.yml` 一致）。

在 `default.yaml` 中配置（注意 **DB 序号**）：

```yaml
queue:
  enabled: true
  redis_url: redis://127.0.0.1:6379/1   # 审核服务用 /1
```

`drawing_parse_service` 默认用 `/0`，**同一 Redis 实例、不同 DB**，互不抢队列。

验证连通：

```bash
redis-cli -n 1 ping    # 应返回 PONG
```

---

## 2. 为什么 Worker 要单独启动？Redis 做什么？

可以把它理解成 **「前台接单 + 后厨做菜」**：

```
浏览器 → API（gateway）→ 写 job.json + 往 Redis 丢一张「订单条」→ 立刻返回
                              ↓
                         Redis（排队板）
                              ↓
                         Worker 进程 → 读订单 → 解析/审核 → 更新 job.json
```

| 角色 | 做什么 | 为什么不合并 |
|------|--------|--------------|
| **API** | 收 HTTP、写磁盘、**入队** | 要快速响应，不能一次任务跑几分钟 |
| **Redis** | 存队列消息，解耦生产/消费 | 多 Worker 可抢同一队列；API 挂了任务还在 |
| **Worker** | 真正跑解析+审核 | CPU/GPU 重，可单独扩进程数 |

所以：**不是 Redis 替代 Worker**，而是 Redis 负责「排队」，Worker 负责「干活」。  
`queue.enabled: false` 时 API 自己同步干活，**不需要 Redis 和 Worker**。

---

## 3. 三种 Redis 场景对照

| 场景 | 怎么做 | 何时用 |
|------|--------|--------|
| **A. 已有容器（你的情况）** | `docker start drawing_parse_service-redis-1` | 本机曾跑过 drawing_parse |
| **B. 已有镜像、无容器** | `docker run -d --name review-redis -p 6379:6379 redis:7-alpine` | 有镜像、容器被删了 |
| **C. 全新机器** | `cd drawing-intelligence/deploy && docker compose -f compose.dev.yml up -d redis` | 会拉取 `redis:7-alpine` |

**注意**：6379 同一时刻只能被一个容器占用。若 A 已启动，**不要**再跑 C，否则端口冲突。

---

## 4. 启用任务队列（配置文件）

`config/default.yaml`：

```yaml
queue:
  enabled: true
  redis_url: redis://127.0.0.1:6379/1
  worker_processes: 1    # Worker 进程个数
  max_jobs: 1            # 每个进程同时跑几个任务
  job_timeout_sec: 3600
```

| 配置项 | 含义 |
|--------|------|
| `enabled` | `true` 时 API 入队；`false` 时与以前一样同步执行 |
| `worker_processes` | 起几个 Worker **进程**（多核/GPU 时可调大） |
| `max_jobs` | 单个 Worker 进程内**并发**任务数（解析重建议保持 1） |
| `job_timeout_sec` | 单任务超时（秒） |

`enabled: false` 时无需 Redis、无需 Worker。

---

## 5. 启动顺序

```bash
cd pipeline_all

# 1. API（读 default.yaml，日志默认写 data/logs/review.log）
python -m drawing_review_service.cli serve --port 8080

# 2. Worker（queue.enabled=true 时必须）
python -m drawing_review_service.cli worker
# 或
bash drawing_review_service/scripts/run_workers.sh
```

环境变量 **仅作临时覆盖**（如 `REDIS_URL`、`REVIEW_LOG_FILE`），日常以 yaml 为准。

---

## 6. 日志落盘与轮转

`config/default.yaml` → `logging`：

```yaml
logging:
  level: INFO
  file: logs/review.log
  console: true
  rotation:
    retention_days: 30    # 按天切，保留 30 天（>0 时优先）
    max_bytes: 52428800   # 50MB；仅 retention_days=0 时按大小切
    backup_count: 10
```

默认路径：`data/logs/review.log`。无需额外命令。

---

## 7. compose 文件说明

| 文件 | 用途 |
|------|------|
| `deploy/compose.dev.yml` | **仅 Redis**（本机已跑其它进程时用） |
| `deploy/compose.yml` | **同机全栈**（gateway + worker + 8070–8073/8075 + redis） |

全栈用法见 [deploy/README.md](../../deploy/README.md)：

```bash
cd drawing-intelligence/deploy
cp .env.example .env   # 填写 Token
docker compose up -d
```

若 6379 已被占用，全栈 compose 与 `compose.dev.yml` **不要同时**映射同一端口。
