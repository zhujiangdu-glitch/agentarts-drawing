# 同机 Docker Compose 部署

> **范围**：单机多容器；gateway + worker + redis + 8068/8069/8070–8073/8075。  
> **旁路（必起其一）**：Model License Server `:8010`（加密权重 DEK，独立仓库目录 `license_server/`）。  
> 分机部署暂不考虑。

## 1. 架构

```
浏览器 :8080
    └── gateway (+ gateway-worker) ── redis
            ├── text-extract :8070 (+ worker)  ─┐
            ├── dimension    :8068 (+ worker)  │ HTTP
            ├── orientation  :8069             ├→ ai-model-service :8100（GPU，独立 compose）
            ├── audit-model  :8071             │         └→ Model License Server :8010（DEK）
            ├── audit-engine :8075             │
            ├── config-schema :8072            ┘
            └── standard     :8073

共享卷：pipeline_all/drawing_review_service/data
算力 URL：shared.yaml / shared.local.yaml → AI_MODEL_SERVICE_URL
```

## 2. 前置条件

- Docker + Docker Compose v2
- **产品根** `drawing-intelligence/`（内含 `pipeline_all/`；Compose build context 为产品根）
- **LLM/VLM Token**（必填，勿写入镜像）
- **Model License Server** 已在本机或内网可达（见 §2.2）
- 路径约定见 [REPO_AND_SOURCE_OF_TRUTH](../docs/REPO_AND_SOURCE_OF_TRUTH.md)
- **客户机点检清单（研发用）**：[CUSTOMER_PRECHECK.md](./CUSTOMER_PRECHECK.md)
- **出库 / 实施交付说明**：[DELIVERY_HANDOFF.md](./DELIVERY_HANDOFF.md)

部署前务必跑一遍：

```bash
cd drawing-intelligence/deploy
bash scripts/preflight.sh
```

### 2.1 端口占用怎么改

| 服务 | 默认宿主机端口 | `.env` 变量 |
|------|----------------|-------------|
| Gateway / Demo | 8080 | `GATEWAY_HOST_PORT` |
| Redis | 6379 | `REDIS_HOST_PORT` |
| dimension | 8068 | `DIMENSION_HOST_PORT` |
| orientation | 8069 | `ORIENTATION_HOST_PORT` |
| text-extract | 8070 | `TEXT_EXTRACT_HOST_PORT` |
| audit-model | 8071 | `AUDIT_MODEL_HOST_PORT` |
| config-schema | 8072 | `CONFIG_SCHEMA_HOST_PORT` |
| standard | 8073 | `STANDARD_HOST_PORT` |
| audit-engine | 8075 | `AUDIT_ENGINE_HOST_PORT` |
| **license-server (DEK)** | **8010** | 在 `license_server/deploy/.env` 设 `MODEL_LICENSE_HOST_PORT`，并同步审图 `.env` 的 `MODEL_LICENSE_SERVER` |

容器内端口不变，只改宿主机映射。示例（8070 被占用）：

```bash
# deploy/.env
TEXT_EXTRACT_HOST_PORT=8074
```

Gateway 改成 18080 时：

```bash
GATEWAY_HOST_PORT=18080
# 浏览器: http://<IP>:18080/
bash scripts/verify_stack.sh http://127.0.0.1:18080
```

若本机已在跑 `run_local_stack` / 旧 Compose，先停掉或改端口，避免「看起来空闲其实是自己占着」。

### 2.2 出厂三档开关

| 能力 | 出厂默认 | 现场怎么开 |
|------|----------|------------|
| 公司许可 htlicense | **关**（`LICENSE_ENABLED=false` / `license.yaml` enabled false） | `.env` 设 `LICENSE_ENABLED=true`，并改 `pipeline_all/license.yaml` 的 `server` 为内网 LicServer |
| 登录 | **关**（`login.yaml` → `login.enabled: false`） | 改为 `true`，库连接写 `login.local.yaml`（勿提交） |
| 加密权重 DEK | **必须可用**（与上两项独立） | 单独部署 `license_server`；改 IP/端口见上表 |

### 2.3 先起 DEK 小服务

```bash
cd <仓库>/license_server/deploy
cp .env.example .env   # 可选改 MODEL_LICENSE_HOST_PORT
bash scripts/build_image.sh
docker compose up -d
bash scripts/verify.sh
```

详述见 [`license_server/README.md`](../../../license_server/README.md)。

## 3. 快速启动

```bash
cd drawing-intelligence/deploy

cp .env.example .env
# 编辑 .env：LLM_API_TOKEN / VLM_API_TOKEN；确认 LICENSE_ENABLED=false；DEK 地址

bash scripts/preflight.sh
bash scripts/build_image.sh          # 或 GPU: PADDLE_DEVICE=gpu TORCH_DEVICE=gpu bash scripts/build_image.sh
docker compose up -d
# 离线已 load 镜像时：
# docker compose up -d --no-build --pull never

docker compose ps
bash scripts/verify_stack.sh
```

访问：

| 地址 | 说明 |
|------|------|
| http://127.0.0.1:8080/ | Demo UI（改了 `GATEWAY_HOST_PORT` 则用新端口） |
| http://127.0.0.1:8080/docs | Swagger |
| http://127.0.0.1:8080/health | Gateway 健康检查 |

下游健康：

```bash
curl -s http://127.0.0.1:8068/health
curl -s http://127.0.0.1:8069/health
curl -s http://127.0.0.1:8070/health
curl -s http://127.0.0.1:8071/health
curl -s http://127.0.0.1:8072/health
curl -s http://127.0.0.1:8073/health
curl -s http://127.0.0.1:8075/health
curl -s http://127.0.0.1:8010/healthz   # DEK
```

## 3.1 资源限制与 worker 数量（必读）

`mem_limit` / `cpus` **限制的是整个容器**，不是「每个 ARQ 进程一份」。

当前 Worker 启动方式是：**一个 Compose 服务 = 一个容器**，容器内按 `queue.worker_processes` fork 出 N 个进程，它们共享同一 cgroup 配额。

| 你的直觉 | 实际行为 |
|----------|----------|
| 「一个 worker 占满后其它不启动」 | **不会**。进程照样起；内存超限时由内核/Docker **OOMKill 整个容器**（所有进程一起死） |
| 「limit 按进程数自动翻倍」 | **不会**。必须你自己把 `worker_processes` 与 `*_WORKER_MEM_LIMIT` 配成一套 |

推荐公式（经验值，可按机器改 `.env`）：

```text
容器 mem_limit ≈ worker_processes × 单任务峰值内存 + 约 1g 余量
```

Docker 默认（可被 `.env` 覆盖）与 yaml 默认的对应关系：

| 服务 | docker yaml `worker_processes` | 默认 mem_limit | 说明 |
|------|-------------------------------|----------------|------|
| gateway-worker | 2 | 4g | 分轨审核建议 ≥2 |
| text-extract-worker | 2 | 8g | VLM/版面较吃内存 |
| dimension-worker | 1 | 8g | 单进程更稳；要并行则升 limit 再加进程 |

若把 gateway `worker_processes` 改成 3，请同步提高 `GATEWAY_WORKER_MEM_LIMIT`（例如 6g），并 `compose up -d` 重建该服务。

横向扩展的干净做法（可选）：保持 `worker_processes: 1`，用多个同配置的 worker 容器（各有一份 limit）——当前 compose 未默认开 replicas，需要时再加。

## 3.2 健康检查与依赖

- HTTP 服务：`/health` + compose `healthcheck`（python urllib，镜像无需 curl）
- Worker：探测对应 Redis DB 可达
- gateway 在 redis / text-extract / dimension / audit / config / standard 均为 **healthy** 后才启动

## 3.3 Redis 队列隔离

| DB | 用途 |
|----|------|
| `/1` | gateway 分轨编排 |
| `/2` | text-extract |
| `/3` | dimension |

## 3.4 日志与停机

- 查链路：用同一 `job_id` 看 `docker compose logs gateway-worker text-extract-worker dimension-worker`
- 禁止 Token 进日志；生产默认 INFO
- `docker compose stop <worker>`：进行中的 ARQ 任务可能失败或超时，需在 Demo **重提/重审**；已写入 `job.json` 的 parse 结果一般可复用

## 4. 配置说明

| 文件 | 作用 |
|------|------|
| `compose.yml` | 服务、健康检查、资源限制、卷、端口 |
| `config/review-gateway.docker.yaml` | Redis `/1`、下游服务名、worker_processes |
| `config/text-extract.docker.yaml` | Redis `/2` |
| `config/dimension-service.docker.yaml` | Redis `/3`、:8068 |
| `config/orientation-service.docker.yaml` | :8069；layout 走算力仓（勿写 dimension:8068） |
| `config/*.docker.yaml` | 各服务 `_include` 正式 yaml 并覆盖同机项 |
| `.env` | Token、端口映射、资源限制覆盖 |

容器内环境变量：

| 变量 | 服务 |
|------|------|
| `REVIEW_CONFIG` | gateway / gateway-worker |
| `TEXT_EXTRACT_CONFIG` | text-extract / worker |
| `PIPELINE_CONFIG` / `DIMENSION_CONFIG` | dimension / worker |
| `PIPELINE_CONFIG` / `ORIENTATION_CONFIG` | orientation |
| `ORIENTATION_SERVICE_URL` | gateway / gateway-worker（默认 `http://orientation:8069`） |
| `AUDIT_MODEL_CONFIG` | audit-model |
| `CONFIG_SCHEMA_CONFIG` | config-schema |
| `STANDARD_SERVICE_CONFIG` | standard |

**数据持久化**：宿主机 `pipeline_all/drawing_review_service/data` 挂载进相关容器。

### 4.1 什么进镜像 / 什么挂卷 / 什么是旁路依赖

| 类别 | 放哪 | 说明 |
|------|------|------|
| 业务代码 | **app 镜像** `COPY` | CPU 审图；自研权重已迁出，本镜像不再 COPY `model_weights` |
| `htlicense` SDK | **app 镜像** pip | 构建机需达内网 PyPI；运行时再连 LicServer |
| unixODBC | **app 镜像** apt | 供登录 `pyodbc`；**SQL Server 本身不在镜像内** |
| `data/jobs`、uploads、staging、standards、cache | **勿进镜像**；**卷挂**宿主机 `data/` | 历史任务 / 标准管理运行时文件；仓库与镜像只留空目录或少量种子 |
| `models_cache/paddlex` | **勿进镜像**；**卷挂** | 离线用 `pack_models_cache.sh` 另带 |
| Redis | **Compose 独立容器** `redis:7-alpine` | 队列 + 登录 session；**不是** bake 进 app；离线另 `docker save` |
| License / Model License Server | **运行时 HTTP / 独立小镜像** | 公司许可可关；**DEK 服务必起**（`license_server/deploy`） |
| LLM/VLM Token | **仅 `.env`** | 禁止写入镜像与 git |
| 登录 | 出厂关；可选连外部 SQL | `login.yaml` / `login.local.yaml` |
| eval-console :8091 与 `eval/node_checks` 等 | **不在本 Compose** | 评测本机 `run_local_stack.sh`；产物已 gitignore/dockerignore |

**开源模型缓存**：GPU 侧见 `ai-model-service/models_cache/`；本仓 `pipeline_all/models_cache` 仅占位。  
**自研权重**：见同级 [ai-model-service/model_weights/README.md](../../ai-model-service/model_weights/README.md)；应用仓不再 COPY。校验：`bash ../ai-model-service/scripts/verify_model_weights.sh`。

## 5. 常用命令

```bash
# 停止
docker compose down

# 重建镜像（代码或 Dockerfile 变更后；优先用 build_image.sh 以复用层缓存）
bash scripts/build_image.sh
docker compose up -d

# 勿随意 --no-cache（会丢弃 pip/torch/paddle 等已缓存层，重新下载约 30+ 分钟）

# 仅 Redis（开发调试，与全栈 compose 二选一占用 6379）
docker compose -f compose.dev.yml up -d redis
```

## 6. 与本地脚本启动的关系

| 方式 | 适用 |
|------|------|
| 本地多终端 + `run_server.sh` | 开发调试、改代码热重载 |
| **本 Compose** | 同机交付、演示、换环境复现 |
| `compose.dev.yml` | 仅需 Redis、其余进程本机跑 |

本地开发时 `review-gateway.yaml` 仍用 `127.0.0.1`；Compose 使用 `config/*.docker.yaml`，互不影响。

## 7. 验收清单

- [ ] `bash scripts/preflight.sh` 通过（或已知占用已改 `.env`）
- [ ] Model License Server `:8010`（或自定义端口）`/healthz` 正常
- [ ] `docker compose up -d` 后业务容器 + redis 均为 Up/**healthy**
- [ ] `bash scripts/verify_stack.sh` 通过（含 8068/8069/8075 + DEK 提示）
- [ ] Demo 页可上传图纸、创建审核任务（出厂无需登录）
- [ ] 模板配置、标准导入页可用（8072/8073）
- [ ] `data/` 在宿主机可见 job、rules 更新

## 8. 故障排查

| 现象 | 排查 |
|------|------|
| `bind: address already in use` | `bash scripts/preflight.sh`；改对应 `*_HOST_PORT`；或停本地栈 |
| gateway 502 下游 | `docker compose logs audit-model` 等；确认 Token |
| 任务一直 pending | `gateway-worker` 是否 Up；`redis-cli -n 1 ping` |
| 文本/标注解析失败，日志含 license / DEK / 8010 | DEK 未起或端口不对；`cd license_server/deploy && docker compose ps`；核对 `MODEL_LICENSE_SERVER` |
| 403 许可无效 | 出厂应 `LICENSE_ENABLED=false`；若已打开则检查 LicServer IP |
| 打开 Demo 就要求登录 | 确认 `login.yaml` 的 `enabled: false`，或清 cookie 后刷新 |
| 文本四块失败 | `text-extract-worker` 日志；Redis DB /2 |
| 标注解析失败 | `docker compose logs dimension dimension-worker`；确认 Redis `/3` |
| 审核卡在「正在解析图纸」 | 确认 text-extract 共用 data 目录；`compose restart text-extract text-extract-worker` |
| 解析失败 `No module named 'paddleocr'` | 旧镜像；`bash scripts/build_image.sh` 后 save/load |
| B 机 pull redis 超时 | A 机 `docker save redis:7-alpine` 离线带入 |
| B 机无 license-server 镜像 | 另 `docker save drawing-intelligence/license-server:latest` |
更多 Redis 说明：[Redis与本地部署.md](../docs/engineering/Redis与本地部署.md)

## 9. 跨机迁移与验证

将栈迁移到另一台机器（导出镜像或 git + build）、目标机验收步骤见：

**[MIGRATION_VERIFY.md](MIGRATION_VERIFY.md)**

迁移后在目标机执行：

```bash
bash scripts/verify_stack.sh
# 或 bash scripts/verify_stack.sh http://<目标机IP>
```

## 10. GPU 推理（215 等 GPU 服务器）

当前 **默认镜像是 CPU 版**：`torch` 来自 `whl/cpu`，Paddle 为 `paddlepaddle`（CPU）。  
版面检测（ultralytics RT-DETR）与 PaddleOCR 在容器内会走 CPU，除非按下列方式构建并启动。

### 镜像里多装了什么（GPU 版）

| 组件 | CPU 镜像（默认） | GPU 镜像（需显式 build） |
|------|------------------|---------------------------|
| PyTorch | `whl/cpu` | `whl/cu118`（CUDA 11.8） |
| Paddle | `paddlepaddle` | `paddlepaddle-gpu==3.0.0` |
| paddleocr | 相同 | 相同 |
| **宿主机 NVIDIA 驱动** | 不需要 | **必须**（不进镜像） |
| nvidia-container-toolkit | 不需要 | **必须** |

**不需要**把 CUDA Toolkit 或驱动打进镜像——PyTorch / Paddle 的 GPU wheel 已自带运行时库；容器通过 `nvidia-container-toolkit` 使用宿主机驱动。

**cuDNN 共存**：Paddle 3.0 依赖 `libcudnn.so.8`，Torch 2.5+cu118 依赖 `libcudnn.so.9`。Dockerfile 在装 cuDNN9 前将 Paddle 的库备份到 `/opt/cudnn8/lib`，并通过 `LD_LIBRARY_PATH` 同时暴露 8 与 9（构建脚本会验证 `torch` / `paddle` / `paddleocr` 均可 import）。

### 构建 GPU 镜像

```bash
cd drawing-intelligence/deploy
PADDLE_DEVICE=gpu TORCH_DEVICE=gpu bash scripts/build_image.sh
```

验证通过后镜像 tag 为 **`drawing-intelligence/app:gpu`**（与 `latest` 同 ID）。

导出：

```bash
docker save drawing-intelligence/app:gpu | gzip > /tmp/drawing-migrate-app-gpu.tar.gz
```

验证：

```bash
docker run --rm --gpus all drawing-intelligence/app:gpu \
  python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available()); import paddle; print('paddle', paddle.device.get_device()); import paddleocr; print('paddleocr OK')"
```

### 启动（仅 text-extract 用 GPU）

```bash
docker compose -f compose.yml -f compose.gpu.yml up -d
```

`compose.gpu.yml` 为 **text-extract / text-extract-worker / dimension / dimension-worker / standard** 挂载 GPU。  
gateway、audit-model 等仍可走 CPU。

### 标注服务 dimension :8068

已纳入本 Compose；GPU 镜像下与 text-extract 同样经 `compose.gpu.yml` 挂 GPU。
