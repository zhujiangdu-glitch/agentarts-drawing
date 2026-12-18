# 跨机迁移与验证方案

> **目标**：验证 Docker 镜像与 Compose 栈可在**另一台机器**上复现，且 Demo 功能正常。  
> **范围**：同机全栈（单台新机器跑全部容器），不含多机拆分。

---

## 0. 打包与迁移速查（GPU 同机）

### 构建机（215）

```bash
cd drawing-intelligence/deploy
# GPU 镜像
PADDLE_DEVICE=gpu TORCH_DEVICE=gpu bash scripts/build_image.sh
docker save drawing-intelligence/app:gpu | gzip > /tmp/drawing-migrate-app-gpu.tar.gz

# 可选：模型缓存（有网预热后）
# bash ../pipeline_all/models_cache/prefetch_local.sh
# bash scripts/pack_models_cache.sh   # → /tmp/drawing-migrate-models.tar.gz

# 部署清单（不含 .env）
tar -czf /tmp/drawing-intelligence-deploy.tar.gz \
  --exclude='.env' --exclude='.env.*' \
  -C .. deploy
# Redis 离线机需要时：docker save redis:7-alpine | gzip > /tmp/drawing-migrate-redis.tar.gz
# DEK 小服务：
#   cd ../../license_server/deploy && bash scripts/build_image.sh
#   docker save drawing-intelligence/license-server:latest | gzip > /tmp/drawing-migrate-license-server.tar.gz
```

### 目标机（如 250）

```bash
gunzip -c drawing-migrate-app-gpu.tar.gz | docker load
docker tag drawing-intelligence/app:gpu drawing-intelligence/app:latest
# gunzip -c drawing-migrate-license-server.tar.gz | docker load
# 先起 DEK，再起审图（端口见 preflight）
# cd …/license_server/deploy && docker compose up -d --no-build --pull never

# tar -xzf drawing-intelligence-deploy.tar.gz -C ~/…/drawing-intelligence
# tar -xzf drawing-migrate-models.tar.gz -C ~/…/drawing-intelligence/pipeline_all

cd ~/…/drawing-intelligence/deploy
# .env：Token、LICENSE_ENABLED=false、MODEL_LICENSE_SERVER、端口冲突时改 *_HOST_PORT
bash scripts/preflight.sh
docker compose -f compose.yml -f compose.gpu.yml up -d --no-build --pull never
bash scripts/verify_stack.sh
```

### 必核对

| 项 | 期望 |
|----|------|
| 镜像 | `torch …+cu118` + `cuda True`（GPU）；体积约 17GB+ |
| 端口 | text-extract 宿主机可为 8074 |
| GPU 服务 | text-extract、worker、**standard** 均在 `compose.gpu.yml` |
| 挂载 | `data/`、`models_cache/paddlex`、`deploy/config`（自研权重在镜像内 `model_weights/`） |
| 密钥 | 仅 `.env`，勿进镜像 |

---

## 1. 需要带走什么

| 类别 | 内容 | 是否必填 | 说明 |
|------|------|----------|------|
| **应用镜像** | `drawing-intelligence/app:latest` | 二选一 | 见 §2 路径 A：导出 tar；路径 B：目标机构建 |
| **Redis 镜像** | `redis:7-alpine` | **离线必填** | compose 依赖；B 机无法访问 Docker Hub 时必须 A 机 `save` 后 scp |
| **业务数据** | `pipeline_all/drawing_review_service/data/` | 建议 | rules、jobs、standards、template_config；空目录也可冷启动 |
| **开源模型缓存** | `pipeline_all/models_cache/` | **离线必填** | PaddleX/OCR 权重；**不进镜像**；见 `models_cache/README.md` 与 `scripts/pack_models_cache.sh` |
| **自研权重** | `pipeline_all/model_weights/` | 路径 B / 构建镜像必填 | 版面/YOLO；随代码入库与镜像 COPY；见 `model_weights/README.md`、`verify_model_weights.sh` |
| **部署清单** | `drawing-intelligence/deploy/` | 必填 | `compose.yml`、`config/*.docker.yaml`、`.env` |
| **仓库代码** | 整个 `drawing-intelligence/`（含 `pipeline_all/`） | 路径 B 必填 | 路径 A 可只带 deploy + data + 镜像；卷挂载路径须一致 |
| **密钥** | `.env` 中 Token | 必填 | **勿**打进镜像；目标机单独配置 |

**不必带走**：构建缓存、各服务 `data/logs` / 历史 `jobs` / 评测 `eval/node_checks`（会在新环境重写或本机另存）、`shared.local.yaml` 里的 Token。

### 2.1 离线环境：Redis 镜像也要带

`compose up` 除应用镜像外还会使用 **`redis:7-alpine`**。B 机若无法访问 Docker Hub，会报错：

```text
Get "https://registry-1.docker.io/v2/": context deadline exceeded
```

**A 机一并导出 Redis：**

```bash
docker pull redis:7-alpine   # A 机能联网时
docker save redis:7-alpine | gzip > /tmp/drawing-migrate-redis.tar.gz
scp /tmp/drawing-migrate-redis.tar.gz ht@B机:~/drawing-intelligence-migrate/
```

**B 机载入后再 up：**

```bash
gunzip -c ~/drawing-intelligence-migrate/drawing-migrate-redis.tar.gz | docker load
docker images redis:7-alpine
cd ~/Langchain/drawing-intelligence/deploy
docker compose up -d --no-build
```

若 B 机已有该镜像（例如曾跑过 `drawing_parse_service` 的 redis），可跳过导出，直接：

```bash
docker images redis:7-alpine
docker compose up -d --no-build
```


## 2. 两种迁移路径

### 路径 A — 导出镜像（验证「镜像可迁移」）

适合：目标机网络差、不想重复 `docker build`（PyTorch 较慢），或要明确验证 **save/load** 流程。

#### 源机器（A 机）

```bash
cd /path/to/Langchain/drawing-intelligence/deploy

# 1. 确保镜像已构建（推荐脚本，分步 RUN + 层缓存）
bash scripts/build_image.sh
docker images drawing-intelligence/app:latest

# 2. 导出应用镜像（约 5–6GB，含 PyTorch + Paddle + paddleocr）
docker save drawing-intelligence/app:latest | gzip > /tmp/drawing-intelligence-app.tar.gz

# 2b. 导出 Redis 镜像（B 机不能拉 Docker Hub 时必做，约 30MB）
docker pull redis:7-alpine   # A 机能联网时执行一次
docker save redis:7-alpine | gzip > /tmp/drawing-migrate-redis.tar.gz

# 3. 打包业务数据（可选：规则/模板；一般不要带全量历史 jobs）
tar -czf /tmp/drawing-review-data.tar.gz \
  --exclude='data/jobs' --exclude='data/uploads' --exclude='data/staging' \
  --exclude='data/cache' --exclude='data/logs' \
  -C ../pipeline_all/drawing_review_service data

# 4. 打包部署文件（勿含真实 Token 的 .env）
tar -czf /tmp/drawing-intelligence-deploy.tar.gz \
  --exclude='.env' --exclude='.env.*' \
  -C .. deploy

# 5. 传到目标机（示例）
scp /tmp/drawing-intelligence-app.tar.gz \
    /tmp/drawing-migrate-redis.tar.gz \
    /tmp/drawing-review-data.tar.gz \
    /tmp/drawing-intelligence-deploy.tar.gz \
    user@TARGET:/opt/drawing-intelligence/
scp .env user@TARGET:/opt/drawing-intelligence/deploy/.env
```

#### 目标机器（B 机）

```bash
# 前置：Docker + Compose v2；端口 8080、8068–8073、8075、8069、6379 未被占用
# 产品根布局：…/drawing-intelligence/{deploy,pipeline_all}
sudo mkdir -p /opt/drawing-intelligence/pipeline_all/drawing_review_service
cd /opt/drawing-intelligence

# 1. 载入镜像
gunzip -c drawing-intelligence-app.tar.gz | docker load
gunzip -c drawing-migrate-redis.tar.gz | docker load
docker images | grep -E 'drawing-intelligence|redis'

# 2. 解压 deploy（得到 deploy/）
tar -xzf drawing-intelligence-deploy.tar.gz -C /opt/drawing-intelligence

# 3. 解压 data（对齐 compose 卷：../pipeline_all/.../data）
tar -xzf drawing-review-data.tar.gz \
  -C /opt/drawing-intelligence/pipeline_all/drawing_review_service

# 4. 配置 Token
cd /opt/drawing-intelligence/deploy
cp .env.example .env   # 若未 scp .env
# 编辑 .env 填入 LLM_API_TOKEN / VLM_API_TOKEN

# 5. 启动（使用已载入镜像，不 rebuild、不 pull）
docker compose up -d --no-build --pull never

# 6. 验收
bash scripts/verify_stack.sh
```

> **目录约定**：`compose.yml` 数据卷为相对 `deploy/` 的  
> `../pipeline_all/drawing_review_service/data`，  
> 即产品根为 `/opt/drawing-intelligence` 时对应  
> `/opt/drawing-intelligence/pipeline_all/drawing_review_service/data`。  
> 若目录不同，请改 volume 为绝对路径。

---

### 路径 B — 拷贝代码 + 目标机构建（日常推荐）

适合：两台机器都能访问 git/内网；镜像与代码版本一致即可。

#### 源机器

```bash
# 可选：备份 data（建议排除 jobs）
tar -czf drawing-review-data.tar.gz \
  --exclude='data/jobs' --exclude='data/uploads' --exclude='data/staging' \
  --exclude='data/cache' --exclude='data/logs' \
  -C pipeline_all/drawing_review_service data
scp drawing-review-data.tar.gz user@TARGET:/opt/
```

#### 目标机器

```bash
# 克隆到任意产品根，例如 /opt/drawing-intelligence（内含 pipeline_all/ 与 deploy/）
git clone <你的仓库中 drawing-intelligence 或 monorepo 后进入该目录>
cd /opt/drawing-intelligence/deploy
cp .env.example .env
# 编辑 Token；若 B 机 LLM 地址不同，检查 pipeline_all/config/shared.yaml 或通过 env

# 恢复 data（可选）
tar -xzf /opt/drawing-review-data.tar.gz \
  -C /opt/drawing-intelligence/pipeline_all/drawing_review_service

bash scripts/build_image.sh
docker compose up -d
bash scripts/verify_stack.sh
```

---

## 3. 目标机前置检查

```bash
cd drawing-intelligence/deploy
bash scripts/preflight.sh

# 或手工：
docker version && docker compose version
ss -tlnp | grep -E '8080|8068|8069|8070|8071|8072|8073|8075|6379|8010' || true

# DEK（加密权重必需；可与审图不同机）
curl -sf http://127.0.0.1:8010/healthz || echo "请先部署 license_server（见仓库 license_server/deploy）"

# 出网（调用 LLM/VLM；纯内网则改为客户侧模型网关地址）
curl -s -o /dev/null -w "%{http_code}" --connect-timeout 5 \
  "${LLM_API_BASE_URL:-http://127.0.0.1}/v1/models" || echo "请确认 B 机能否访问 LLM API"
```

**端口被占用时**：只改 `deploy/.env`（及 DEK 的 `license_server/deploy/.env`），见 README §2.1；改 Gateway 端口后用 `bash scripts/verify_stack.sh http://IP:新端口`。

| 资源 | 建议 |
|------|------|
| 磁盘 | ≥ 40GB（GPU 镜像约 17GB+ + data + Redis + DEK） |
| 内存 | ≥ 16GB 更稳（PyTorch/Paddle + 多容器） |
| CPU | 4 核+ |
| GPU（可选） | 驱动 + nvidia-container-toolkit |

### 带走清单补充（相对 §1）

| 类别 | 说明 |
|------|------|
| **license-server 镜像** | `drawing-intelligence/license-server:latest`（或目标机构建）；与 app 镜像分开 |
| **license_server/data + keys** | store 与签名密钥；公私钥须与审图 `pipeline_all/keys/signing_public.pem` 配对 |
| **出厂开关** | `LICENSE_ENABLED=false`、登录关闭；现场再开 |

---

## 4. 自动化验收

在 **B 机** `deploy/` 目录执行：

```bash
bash scripts/verify_stack.sh
# 或指定 gateway 地址
bash scripts/verify_stack.sh http://192.168.x.x
```

脚本检查：容器状态、各 `/health`、gateway `/api/meta`。

---

## 5. 手工业务验收（建议做 1 遍）

| 步骤 | 操作 | 预期 |
|------|------|------|
| 1 | 浏览器打开 `http://B机IP:8080/` | Demo 页加载 |
| 2 | 规则中心 | 能看到 rules（若迁移了 data） |
| 3 | 模板配置 | GET 正常；上传 PDF 后 job 推进 |
| 4 | 标准管理 | 列表/上传正常 |
| 5 | 上传图纸 + 选规则包审核 | 任务 pending→done；报告有结果 |
| 6 | `data/jobs/` 下新 job 目录 | 宿主机可见新产物 |

---

## 6. 回滚与对比

| 场景 | 做法 |
|------|------|
| B 机失败 | `docker compose down`；A 机不受影响 |
| 验证镜像 vs 构建 | A 导出镜像 → B `--no-build`；再 B 上 `compose build` 对比镜像 ID |
| 仅验证镜像、不要旧数据 | B 机不解压 data，空目录冷启动 + seed-rules |

---

## 7. 常见问题

| 现象 | 原因 | 处理 |
|------|------|------|
| `up` 仍触发 build | 未 `--no-build` 或镜像 tag 不一致 | 路径 A 必须 `docker load` 后 `up -d --no-build --pull never` |
| **拉取 redis 超时** | B 机无法访问 Docker Hub | A 机 `docker save redis:7-alpine` → B 机 `load`；启动加 **`--pull never`** |
| volume 空、规则全无 | 未拷 data | 解压 data 或 API 新建规则 |
| 502 / 下游不可达 | Token 空或容器未起 | `docker compose ps` + 各服务 logs |
| 任务一直 pending | gateway-worker 未起 / Redis | `logs gateway-worker` |
| 标注解析失败 | B 机无 8068 | `.env` 改 dimension URL 或 yaml 设 `skip_dimension_parse: true` |
| LLM 401/超时 | B 机网络或 Token | 检查 `.env` 与防火墙 |
| **解析失败 `No module named 'paddleocr'`** | 旧镜像未装 Paddle | A 机 **`bash scripts/build_image.sh`** 后重新 save/load；B 机 `up -d --no-build` |
| **图纸解析/报告/标准切图不显示** | data 里存 A 机绝对路径 | 使用含 **path_compat** 的新镜像并 **`compose restart gateway`**；`/api/files` 会按 `drawing_review_service/data/` 后缀映射 |
| Paddle GPU（可选） | B 机有 CUDA 11.8 | `.env` 设 `PADDLE_DEVICE=gpu TORCH_DEVICE=gpu` 后 rebuild；text-extract 用 `compose.gpu.yml` |
| GPU 验证 cuDNN 报错 | paddle 要 .so.8、torch 要 .so.9 | Dockerfile 已备份 cuDNN8 到 `/opt/cudnn8` 再装 cuDNN9；需 rebuild GPU 镜像 |

---

## 8. 验收结论模板

```
迁移方式：路径 A（镜像 tar） / 路径 B（git + build）
源机器：
目标机器：
镜像 ID：docker images drawing-intelligence/app --format '{{.ID}}'
verify_stack.sh：通过 / 失败
手工审核任务：通过 / 失败
备注：
```

---

## 9. 与 IMPLEMENTATION_PLAN 的关系

- **Phase 7 ✅**：本方案验证同机 Compose **可搬迁**。
- **Phase 6+**：代码归位不改变迁移包组成（仍 deploy + data + 镜像）。
- **多机拆分**：不在本方案范围。
