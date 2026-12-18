# 智能审图 · 出库交付说明（实施 / 出库管理员）

> 面向：现场实施、出库打包管理员。

---

## 0. 交付物清单（给实施什么）

解耦后为 **业务镜像** + **运行骨架** + **模型权重**：


| #   | 交付物       | 文件名                                                  | 说明                                                           |
| --- | --------- | ---------------------------------------------------- | ------------------------------------------------------------ |
| 1   | 业务镜像（CPU） | `drawing-migrate-app.tar.gz`                         | `drawing-intelligence/app:latest`                            |
| 2   | 算力镜像（GPU） | `drawing-migrate-ai-model-service.tar.gz`            | `ai-model-service:gpu`                                       |
| 3   | DEK 镜像    | `drawing-migrate-license-server.tar.gz`              | `drawing-intelligence/license-server:latest`                 |
| 4   | Redis 镜像  | `drawing-migrate-redis.tar.gz`                       | `redis:7-alpine`                                             |
| 5   | 业务 deploy | `drawing-intelligence-deploy.tar.gz`                 | compose / scripts / `.env.example`（无 wheels）                 |
| 6   | DEK 运行时   | `drawing-migrate-license-runtime.tar.gz`             | `license_server/{deploy,config,keys,data}`                   |
| 7   | 算力运行时     | `drawing-migrate-ai-model-runtime.tar.gz`            | compose + `model_weights` + keys + `local.yaml`              |
| 8   | 业务挂载配置    | `drawing-migrate-product-config.tar.gz`              | `pipeline_all/config` 等（compose bind 必需）                     |
| 9   | 模型权重      | `drawing-migrate-models.tar.gz`                      |                                                              |
| 10  | data 出厂种子 | `drawing-migrate-data-<profile>.tar.gz`              | factory=九包；勿带研发脏 data                                        |
| 11  | 旁路解密运行时   | `drawing-migrate-file-crypto-runtime.tar.gz`         | **Python** 包装厂商 `filelock900_test`；**不含** SO/lic/CLI；无需 Java |
| 12  | 本文档 + 点检  | 本文件 + [CUSTOMER_PRECHECK.md](./CUSTOMER_PRECHECK.md) |                                                              |


打包（研发机）：

```bash
# 1) 分别构建三镜像
cd license_server/deploy && bash scripts/build_image.sh
cd drawing-intelligence/deploy && bash scripts/build_image.sh
# 若改过 ai-model 的 requirements.txt：必须 NO_CACHE=1，否则 pip 层仍用旧缓存
cd ai-model-service/deploy && NO_CACHE=1 bash scripts/build_image.sh
# 未改依赖、仅改代码时可省略 NO_CACHE：
# cd ai-model-service/deploy && bash scripts/build_image.sh

# 2) 打离线包（默认含 runtime 骨架 + models_cache + file-crypto Python 包）
cd drawing-intelligence/deploy
DATA_PROFILE=factory bash scripts/pack_release.sh
# 蜂巢规则包：DATA_PROFILE=fengchao bash scripts/pack_release.sh
```

### 0.1 仅重打业务镜像（网关解密逻辑 / Demo 前端等）

网关旁路解密、前端修复等**只改 `pipeline_all` / Demo**时，不必重打算力与 DEK：

```bash
cd drawing-intelligence/deploy
bash scripts/build_image.sh
# 验：镜像内应有 file_crypto_client
docker run --rm drawing-intelligence/app:latest \
  python -c "from drawing_review_service.parse.file_crypto_client import FileCryptoServiceClient; print('ok')"

# 只导出 app（其它 INCLUDE_*=0）
INCLUDE_LICENSE_SERVER=0 INCLUDE_AI_MODEL=0 INCLUDE_REDIS=0 \
  INCLUDE_RUNTIME=0 INCLUDE_MODELS=0 INCLUDE_DATA_SEED=0 INCLUDE_FILE_CRYPTO=0 \
  OUT_DIR=/tmp/drawing-release-app-only \
  bash scripts/pack_release.sh
# → /tmp/drawing-release-app-only/drawing-migrate-app.tar.gz
```

现场替换：`gunzip -c drawing-migrate-app.tar.gz | docker load` 后，对本机审图 `docker compose up -d --force-recreate`（或至少 recreate gateway / gateway-worker）。

### 0.2 旁路解密包（蜂巢；推荐宿主机，不打镜像）

```bash
# 随 pack_release 默认打出；也可单独：
cd drawing-intelligence/deploy
OUT_DIR=/tmp/drawing-release bash scripts/pack_file_crypto_runtime.sh
# → drawing-migrate-file-crypto-runtime.tar.gz（Python stdlib HTTP，体积很小）
```

- **不要**把 `libfilelock900.so` / lic / `filelock900_test` 打进交付包。  
- **无需 Java**：默认 `FILE_CRYPTO_MODE=cli`，`run.sh` 调 `python3 python/server.py`，内部执行厂商 CLI（`-i`/`-f`/`-d`）。  
- 现场：先 CLI 点检通 → 配 `conf/application-local.env` → `./scripts/run.sh`。  
- 非蜂巢可 `INCLUDE_FILE_CRYPTO=0`，且保持 `file_crypto.enabled=false`。

> `**NO_CACHE` 设在哪？** 环境变量，加在 **ai-model** 的 `build_image.sh` 前：`NO_CACHE=1 bash scripts/build_image.sh`（内部转成 `docker build --no-cache`）。  
> 删镜像再 build ≠ 清依赖层；改了 requirements 却不加 `NO_CACHE`，仍可能缺 scipy 一类包。

---

## 1. 现场动作顺序（推荐）

```
① CUSTOMER_PRECHECK 点检（磁盘建议 ≥80GB 空闲；含 §三登录 / §四公司许可回填）
        ↓
② 装驱动/toolkit（GPU）+ Docker（若未装）
        ↓
③ 解压全部 tar → docker load 四套镜像
        ↓
④ 写 .env / local.yaml（Token、端口）+ 按需开登录/公司许可（§3.2⑥）+ CAD 专机 URL（§3.2⑦）
        ↓
⑤ 启动：DEK(:8010) → ai-model(:8100) →【蜂巢】file-crypto(:18074 宿主机) → 审图 compose
        ↓
⑥ preflight + verify_stack + curl :8100/v1/models
        ↓
⑦ 浏览器 Gateway →（若已开登录则先登录）→ 九包 → 上传冒烟（DWG/PRT 须 CAD 已配；蜂巢密文图 + file_crypto）
```

### 1.1 打包前自检（研发机）

```bash
docker images | grep -E 'drawing-intelligence/app|ai-model-service:gpu|license-server'

docker inspect ai-model-service:gpu --format '{{json .Config.Cmd}}'
# 期望: ["python","-m","ai_model_service"]

docker run --rm --gpus all ai-model-service:gpu \
  python -c "import paddle,torch,scipy,pycocotools,paddleocr; print('ok', paddle.__version__, torch.__version__)"

docker run --rm drawing-intelligence/app:latest \
  python -c "import cv2,fastapi; print('app ok')"

# models_cache 
ls ../ai-model-service/models_cache/paddlex/official_models/

cd drawing-intelligence/deploy
DATA_PROFILE=factory bash scripts/pack_release.sh
```

关键环境变量（`.env.example` / 现场 `.env`）：


| 变量                                | 推荐值（同机 Docker）                      | 说明                  |
| --------------------------------- | ----------------------------------- | ------------------- |
| `AI_MODEL_SERVICE_URL`            | `http://host.docker.internal:8100`  | 业务调算力；勿 `127.0.0.1` |
| `LAYOUT_API_BASE_URL`             | 同上                                  | 与上一致                |
| `MODEL_LICENSE_SERVER`            | `http://host.docker.internal:8010`  | DEK                 |
| `LLM_API_TOKEN` / `VLM_API_TOKEN` | 现场填写                                | 勿 bake 进镜像          |
| `FILE_CRYPTO_SERVICE_URL`         | `http://host.docker.internal:18074` | 蜂巢旁路解密；非蜂巢可不配       |


· **业务侧调算力**：URL 写 `http://host.docker.internal:8100`（`.env` 的 `AI_MODEL_SERVICE_URL` / `LAYOUT_API_BASE_URL`），**不要**写成 `http://dimension:8068`。  
· `**mode: upload` 是什么**：业务容器把图纸以 **HTTP 上传文件** 的方式调算力仓接口（如 `/v1/drawing/layout/detect`），而不是在本机 dimension 容器里跑版面模型。`deploy/config/*.docker.yaml` 里版面相关项保持 `mode: upload` / `api_mode: upload` 即可，真正的算力地址由上面两个环境变量注入；现场一般不用改这些 yaml。  
· **旁路解密**：默认关。蜂巢开启步骤与 **path 模式坑**见 **§3.2⑧**（密文必须出现 `plain/`，且 `staged_path` 前缀为容器 `/app/...`，不能是宿主机 `/data/...`）。

---

## 2. 前置点检

见 **[CUSTOMER_PRECHECK.md](./CUSTOMER_PRECHECK.md)**。

- Token 已备好（写入 `.env`）  
- GPU：`nvidia-smi` + 容器内 GPU 验收通过  
- 磁盘空闲 ≥ **80GB**  
- **登录 / 公司许可**：若客户要求开启，点检 §三 / §四 回填齐全后再做 §3.2⑥（与 DEK :8010 无关）  
- **DWG/PRT**：对内点检 [CAD_PARSE_INTERNAL_PRECHECK.md](./CAD_PARSE_INTERNAL_PRECHECK.md)；现场改 URL 见 **§3.2⑦**

---

## 3. 安装与配置

### 3.1 解压交付包 + 加载镜像

假设交付物在 `$ROOT/release/`，落地目录如下（可改名，下文按此写）：

```text
$ROOT/
  release/                 # 全部 *.tar.gz + MANIFEST.txt
  product/                 # 业务（deploy + pipeline_all 挂载）
  license_server/          # DEK 运行骨架
  ai-model-service/        # 算力运行骨架 + models_cache
```

```bash
ROOT=/home/ht/lmz/deploy/draw0921    # 示例；按现场改
RELEASE="$ROOT/release"
mkdir -p "$ROOT/product" "$ROOT/license_server" "$ROOT/ai-model-service"

# ① 业务 deploy
tar -xzf "$RELEASE/drawing-intelligence-deploy.tar.gz" -C "$ROOT/product"
# → $ROOT/product/deploy/compose.yml

# ② 业务挂载配置（compose bind 必需）
tar -xzf "$RELEASE/drawing-migrate-product-config.tar.gz" -C "$ROOT/product"
# → $ROOT/product/pipeline_all/config/shared.local.yaml 等

# ③ data 出厂种子（顶层是 drawing_review_service/，-C 到 pipeline_all）
# mkdir -p "$ROOT/product/pipeline_all"
tar -xzf "$RELEASE/drawing-migrate-data-factory.tar.gz" -C "$ROOT/product/pipeline_all"
# → …/pipeline_all/drawing_review_service/data/rules/_packages.json

# ④ DEK / 算力运行骨架
tar -xzf "$RELEASE/drawing-migrate-license-runtime.tar.gz" -C "$ROOT"
tar -xzf "$RELEASE/drawing-migrate-ai-model-runtime.tar.gz" -C "$ROOT"

# ⑤ 开源权重 → 算力仓 models_cache
tar -xzf "$RELEASE/drawing-migrate-models.tar.gz" -C "$ROOT/ai-model-service"
# → …/ai-model-service/models_cache/paddlex/official_models/…

# ⑤b 旁路解密运行时（蜂巢；推荐解到宿主机，Python 进程，不 docker load）
tar -xzf "$RELEASE/drawing-migrate-file-crypto-runtime.tar.gz" -C "$ROOT"
# → $ROOT/file-crypto-service/python/ + scripts/ + conf/
# 现场自备：filelock900_test、libfilelock900.so、lic（不在本 tar 内）

# ⑥ 加载镜像
gunzip -c "$RELEASE/drawing-migrate-app.tar.gz" | docker load
gunzip -c "$RELEASE/drawing-migrate-license-server.tar.gz" | docker load
gunzip -c "$RELEASE/drawing-migrate-ai-model-service.tar.gz" | docker load
gunzip -c "$RELEASE/drawing-migrate-redis.tar.gz" | docker load

docker images | grep -E 'drawing-intelligence/app|ai-model-service|license-server|redis'
```

### 3.2 环境变量与关键配置

现场主要改三类文件。改完后 `docker compose up -d` 重建对应栈才生效。

**① 业务 `product/deploy/.env`（从 `.env.example` 复制）**


| 配置                                             | 作用                                                               |
| ---------------------------------------------- | ---------------------------------------------------------------- |
| `LLM_API_TOKEN` / `VLM_API_TOKEN`              | **必填**。文本解析、规则预检、配置模板、标准抽取都用它。须与下面的网关地址匹配，否则 401                 |
| `LLM_API_BASE_URL` / `VLM_API_BASE_URL`        | 切换大模型网关（OpenAI 兼容根，须含 `/v1`）。                                    |
| `LLM_MODEL_NAME` / `VLM_MODEL_NAME`            | 切换模型名。不写则用提供商 yaml 里的默认                                          |
| `AI_MODEL_SERVICE_URL` / `LAYOUT_API_BASE_URL` | 业务容器调算力仓，同机写 `http://host.docker.internal:8100`                  |
| `MODEL_LICENSE_SERVER`                         | 业务容器调 **DEK**，同机写 `http://host.docker.internal:8010`；与公司许可无关     |
| `LICENSE_ENABLED`                              | 公司许可 htlicense 总开关；出厂 `false`；开启时见 **§3.2⑥**                      |
| `FILE_CRYPTO_SERVICE_URL`                      | 蜂巢旁路解密；同机写 `http://host.docker.internal:18074`（覆盖 yaml base_url） |
| `*_HOST_PORT`                                  | 只改宿主机端口（如 `GATEWAY_HOST_PORT=18080`），容器内端口不变                     |


环境变量**优先于** yaml。`.env` 里填了 Token，就会盖掉 `shared.local.yaml` 里的 Token。

**② 大模型提供商骨架（和 Token 分工不同）**


| 文件                                              | 现场要不要改                                                      | 作用                                                                                                            |
| ----------------------------------------------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `product/deploy/.env` 的 Token / URL / 模型名       | **要填 Token**；换网关时再改 URL/模型名                                 | 鉴权与覆盖默认地址                                                                                                     |
| `product/pipeline_all/config/shared.local.yaml` | 出厂已带 `_include: providers/hoteamsoft.yaml`，**一般不用再写 Token** | 选定用哪家提供商预设（网关根路径、默认模型名）                                                                                       |
| `providers/hoteamsoft.yaml` 等                   | 一般不动                                                        | 提供商默认值；换 AutoDL/其它时改 `shared.local.yaml` 的 `_include`，并在 `.env` 填对应 Token / `*_API_BASE_URL` / `*_MODEL_NAME` |


结论：**填了 `.env` 的 Token 后，不必再在 yaml 里重复写 Token**；`shared.local.yaml` 仍要保留（至少 `_include`），否则不知道用哪家网关默认配置。

**③ Worker 数量与内存（业务 docker yaml，不在 `.env` 里写进程数）**


| 服务                  | 进程数配置                                                                                      | 默认               | 内存上限（`.env` 可选）                        |
| ------------------- | ------------------------------------------------------------------------------------------ | ---------------- | -------------------------------------- |
| gateway-worker      | `product/deploy/config/review-gateway.docker.yaml` → `queue.worker_processes` / `max_jobs` | 2 进程，每进程同时 1 个任务 | `GATEWAY_WORKER_MEM_LIMIT`（默认 4g）      |
| text-extract-worker | `config/text-extract.docker.yaml` 同上                                                       | 2 / 1            | `TEXT_EXTRACT_WORKER_MEM_LIMIT`（默认 8g） |
| dimension-worker    | `config/dimension-service.docker.yaml` 同上                                                  | 1 / 1            | `DIMENSION_WORKER_MEM_LIMIT`（默认 8g）    |


调大 `worker_processes` 时同步加大对应 `*_WORKER_MEM_LIMIT`，再重建该服务。一次只提交一个任务时，多出来的 worker 不会被用到。

**④ DEK 与算力（改端口时三处要对齐）**

DEK 服务监听在哪个宿主机端口，由 `license_server/deploy/.env` 决定；业务容器和算力容器都要知道这个地址。

```bash
# --- DEK 侧：只改映射到宿主机的端口 ---
cd "$ROOT/license_server/deploy"
cp .env.example .env
# 编辑 .env：
#   MODEL_LICENSE_HOST_PORT=8010          # 被占用时改成 18010 等

# --- 算力侧：告诉算力仓「去哪租 DEK」---
# 文件：$ROOT/ai-model-service/config/local.yaml（出厂已生成，可直接改）
# 容器内不能写 127.0.0.1（那是容器自己），必须写宿主机网关：
#
#   model_license:
#     server: "http://host.docker.internal:8010"   # 端口 = 上面的 MODEL_LICENSE_HOST_PORT
#     username: "demo-customer"
#     password: "demo-customer-pass"
#     public_key: "keys/signing_public.pem"
#
# DEK 改成 18010 时，这里也改成 http://host.docker.internal:18010

# --- 业务侧：告诉审图容器「DEK / 算力在哪」---
# 文件：$ROOT/product/deploy/.env
#   MODEL_LICENSE_SERVER=http://host.docker.internal:8010   # 与 DEK 宿主机端口一致
#   AI_MODEL_SERVICE_URL=http://host.docker.internal:8100   # 与算力宿主机端口一致
#   LAYOUT_API_BASE_URL=http://host.docker.internal:8100    # 通常与上一行相同
```

算力对外端口默认在 `ai-model-service/deploy/compose.yml` 的 `ports: "8100:8100"`。若改成 `18100:8100`，业务 `.env` 里两个算力 URL 也要改成 `:18100`。

**⑤ 算力仓调参（`ai-model-service`，可选）**

出厂用 runtime 包里的 `config/default.yaml` + `config/local.yaml`。现场只改 `**local.yaml` 覆盖项**（勿大段改 default，便于升级对照）。


| 想调什么                   | 写在哪里（`local.yaml` 示例键）                                                      | 说明                                        |
| ---------------------- | --------------------------------------------------------------------------- | ----------------------------------------- |
| DEK 地址 / 账号            | `model_license.server` 等                                                    | 见上节 ④                                     |
| 版面实例池大小                | `backpressure.layout.max_in_flight`                                         | 常驻 GPU 实例数，默认 3；加大占显存                     |
| 符号 / OCR / 方向 / 文档版面并发 | `backpressure.symbol/ocr_text/ocr_text/ocr_dimension/orientation/doc_layout |                                           |
| 排队等待 / 推理超时            | `backpressure.queue_wait_sec` / `infer_timeout_sec`                         |                                           |
| 用哪张卡                   | `runtime.gpu_index`                                                         | 从 0 计；MIG 场景见专测说明，常改 compose 绑片而非此项       |
| 版面 / 符号模型与阈值           | `layout.model_id` / `layout.conf`、`symbol.`*                                | 一般保持出厂；权重来自 `model_weights/registry.yaml` |
| OCR 用哪个官方模型            | `ocr_text.`* / `ocr_dimension.`*                                            | 开源权重在 `models_cache/`                     |


改 `local.yaml` 后：`cd "$ROOT/ai-model-service/deploy" && docker compose up -d --force-recreate`。用 `curl :8100/v1/models` 看 `replicas` / `loaded`。

**⑥ 产品登录 + 公司许可（htlicense；点检收齐后现场配置）**

与 **DEK（§3.2④ / :8010）** 完全独立。出厂默认二者皆关；蜂巢专测可先关，客户正式环境通常要开。配置写在**宿主机挂载文件** + `.env`，**不必重打 / 换业务镜像**（compose 已 bind `license.yaml`、`login.yaml`、`login.local.yaml`）。

#### 公司许可 htlicense

| 写哪里 | 改什么 |
|--------|--------|
| `$ROOT/product/deploy/.env` | `LICENSE_ENABLED=true`（**优先于** yaml 的 `enabled`） |
| `$ROOT/product/pipeline_all/license.yaml` | `license.server`（LicServer，可带 `/api/System/`）、`project_code`、`module`（如 `PC`）、可选 `timeout_seconds` |

点检来源：[CUSTOMER_PRECHECK.md](./CUSTOMER_PRECHECK.md) §四（P2–P4）。

#### 产品登录（Demo / Gateway）

| 写哪里 | 改什么 |
|--------|--------|
| `$ROOT/product/pipeline_all/config/login.yaml` | `login.enabled: true`（Session / Cookie 等可按需改） |
| `$ROOT/product/pipeline_all/config/login.local.yaml` | `database.type` + `connection_string`（**密码只写这里**）；可把 `login.enabled: true` 也写在 local 覆盖 |

参考模板：`login.local.yaml.example`。点检来源：CUSTOMER_PRECHECK §三（L2–L5）。  
Redis Session 走 Compose 内 Redis，一般不用客户另给 Redis。  
**Oracle 库**：业务镜像须含 `oracledb`（薄模式，一般不必装 Instant Client）。旧 app 包若报 `No module named 'oracledb'`，按 §0.1 重打并更换 `drawing-migrate-app.tar.gz`。

#### 改完后：重启哪些服务（不用换镜像）

只动业务栈；**不要** recreate DEK / ai-model（除非同时改了 DEK 地址）。

```bash
cd "$ROOT/product/deploy"

# 许可开关走环境变量 → 须 recreate 读到新 LICENSE_ENABLED 的业务容器
# 登录只挂在 gateway 鉴权；许可在 gateway / worker / 下游算力入口都会校验 → 一并 recreate 更稳
docker compose up -d --force-recreate \
  gateway gateway-worker \
  text-extract text-extract-worker \
  dimension dimension-worker \
  orientation \
  audit-model config-schema standard audit-engine
# 若 compose 里还有其它共用 x-app-image 的服务，一并列入

# 冒烟
# - 登录开：浏览器打开 Gateway → 出现登录页 → 用点检测试账号进入
# - 许可开：未授权机应 403；已授权机应能创建任务（与 DEK 无关）
```

| 场景 | 要不要 `docker load` 新 app 包 | 要不要动算力 / DEK 镜像 |
|------|-------------------------------|------------------------|
| 仅开/改登录、公司许可（yaml + `.env`） | **否** | **否** |
| 改了 `htlicense` SDK / 登录代码本身 | **是**（§0.1 重打 app） | 否 |
| 改 DEK 端口 / 账号 | 否（改 `.env` + ai-model `local.yaml`） | 可能 recreate DEK / ai-model |

> **旧现场包注意**：若当前 `compose.yml` **尚未**挂载 `license.yaml` / `login*.yaml`，只改宿主机文件不生效。处理：① 用含新挂载的 `drawing-intelligence-deploy.tar.gz` 覆盖 `product/deploy` 后再 recreate；或 ② 按 §0.1 重打并 load 业务镜像（把配置 bake 进镜像，不推荐作常规手段）。

**⑦ CAD 源图纸专机（DWG / PRT；上传源文件时必配）**

审图业务栈**不内置** CAD 解析进程，与 DEK / 登录 / 公司许可无关。上传 `.dwg` / `.prt` 时由 gateway 调外部专机；只跑 PDF/图片可不配。对内点检表见 [CAD_PARSE_INTERNAL_PRECHECK.md](./CAD_PARSE_INTERNAL_PRECHECK.md)。

出厂 `review-gateway.yaml` 里是**研发机 IP**，现场必须改掉。推荐写在 Docker 覆盖文件（改完 **不必**换镜像）：

| 写哪里 | 键 | 改什么 |
|--------|----|--------|
| `$ROOT/product/deploy/config/review-gateway.docker.yaml` → `parse.cad_parse_service` | `enabled` | 要用则 `true`；明确不用可 `false` |
| 同上 | `base_url` | **DWG** 专机，如 `http://<IP>:18761` |
| 同上 | `prt_base_url` | **PRT** 专机，如 `http://<IP>:18762` |
| 同上 | `timeout_sec` / `poll_interval_sec` / `api_prefix` / `api_style` | 一般保持 `900` / `2.0` / `/api/v1` / `deployed` |

示例（把 IP 换成现场值；已有 `parse:` 段则合并进同一段，勿复制两份 `parse:`）：

```yaml
parse:
  # …已有 text-extract / dimension / orientation / file_crypto …
  cad_parse_service:
    enabled: true
    base_url: http://<DWG专机IP>:18761
    prt_base_url: http://<PRT专机IP>:18762
    timeout_sec: 900
    poll_interval_sec: 2.0
    api_prefix: /api/v1
    api_style: deployed
```

改完后只 recreate 网关（读配置的是 gateway / gateway-worker）：

```bash
cd "$ROOT/product/deploy"
docker compose up -d --force-recreate gateway gateway-worker
```

| 场景 | 要不要 load 新 app | 要不要动算力 / DEK |
|------|-------------------|-------------------|
| 仅改 CAD URL | **否** | **否** |

> 环境变量 `CAD_PARSE_SERVICE_URL` / `CAD_PARSE_PRT_SERVICE_URL` 可覆盖 yaml，但当前 compose **未注入**；现场以改 `review-gateway.docker.yaml` 为准。

**⑧ 蜂巢旁路解密（path 模式；密文 PDF/DWG/PRT 必读）**

file-crypto 用 **path 模式**：gateway 把**容器内路径**（`/app/pipeline_all/drawing_review_service/data/...`）发给宿主机 `:18074`，服务在宿主机上对该路径执行 `filelock900_test -f/-d`。明文写在同批 `plain/`，后续解析只用明文。

出厂 `parse.file_crypto.enabled=false`。蜂巢开启：

| 写哪里 | 改什么 |
|--------|--------|
| `$ROOT/product/deploy/.env` | `FILE_CRYPTO_SERVICE_URL=http://host.docker.internal:18074`（**勿** `127.0.0.1`，那是容器自己） |
| `$ROOT/product/deploy/config/review-gateway.docker.yaml` → `parse.file_crypto` | `enabled: true`，`base_url` 同上 |
| 宿主机 `$ROOT/file-crypto-service` | `FILE_CRYPTO_MODE=cli` + CLI/SO/lic；`./scripts/run.sh` |

**现场踩过的坑（必核对）：**

| 现象 | 原因 | 正确表现 |
|------|------|----------|
| 明文 PRT 能传，密文 CAD 报未产出 `drawing.pdf` | `enabled` 未开，或 inspect 失败被**静默当明文**送 CAD | 密文批次 `meta.json` 有 `encrypted: true`，且存在 `staging/<批>/plain/` |
| 密文一选文件就弹「没有可识别的图纸文件」 | 解密其实成功了，但 `staged_path` 被 `resolve()` 成宿主机 `/data/...`，**容器内没有该路径**，`inspect_media` 失败后整批清空 | 日志 `plain=` 必须是 **`/app/pipeline_all/.../plain/...`**，不是 `/data/drawing-review-package/...` |
| 宿主机 `curl /v1/ready` 绿，上传仍当明文 | 容器访问 `127.0.0.1:18074`（应 `host.docker.internal`）；或 yaml 未 recreate gateway | 容器内 `curl host.docker.internal:18074/v1/ready` 通 |
| 手工 `./filelock900_test -d` 成功，网关仍失败 | CLI 测的是宿主机路径；网关传的是 `/app/...`。二者必须指向**同一文件** | 见下「路径约定」 |

**路径约定（不要靠手工 `ln -s /app` 当正式方案）：**

- Compose 把宿主机 `$ROOT/product/pipeline_all/drawing_review_service/data` 挂到容器 `/app/pipeline_all/drawing_review_service/data`。
- 宿主机 file-crypto 必须能打开网关传来的 `/app/...`（实现上：当前包会让**网关忽略服务端 resolve 后的路径**，始终用自己算的 `/app/.../plain/`）。
- **禁止**把 `output_path`/`staged_path` 改成宿主机真实路径再交给容器内 Python。
- inspect/decrypt 的 curl 用 `-d path=`（form），**不要**用 `-F`（本 Python 服务不解析 multipart）。

改配置后：

```bash
cd "$ROOT/product/deploy"
docker compose up -d --force-recreate gateway gateway-worker
# file-crypto 若只换了 python/server.py：停掉旧进程后重新 ./scripts/run.sh
```

密文冒烟：上传密文 PRT/PDF → 不弹「不可识别」→ `meta.json` 的 `staged_path` 含 `/plain/` 且前缀为 `/app/` → 再进 CAD。

### 3.3 业务 data 检查

```bash
ls "$ROOT/product/pipeline_all/drawing_review_service/data/rules/_packages.json"
# 规则中心应为出厂九个规则包
```

出厂9个规则包：PDF-标题栏 / 明细栏 / 变更栏 / 附加栏 / 技术要求 / 尺寸符号 / 工艺符号 / 尺寸公差符号 / 几何公差符号。

### 3.4 启动

```bash
# ① DEK
# -d            后台运行，不占着当前终端
# --no-build    不在现场编译镜像，只用已经 docker load 的镜像
# --pull never  不访问外网拉镜像（离线机必加）
cd "$ROOT/license_server/deploy"
docker compose up -d --no-build --pull never
curl -sf http://127.0.0.1:8010/healthz

# ② 算力仓（GPU）
cd "$ROOT/ai-model-service/deploy"
docker compose up -d --no-build --pull never
curl -sf http://127.0.0.1:8100/health
curl -sf http://127.0.0.1:8100/v1/models

# ②b 旁路解密（蜂巢；宿主机 Python + filelock900_test，推荐）
# cd "$ROOT/file-crypto-service"
# cp conf/application-local.env.example conf/application-local.env
#   填写 FILE_CRYPTO_CLI / FILE_CRYPTO_SEC_URL / FILE_CRYPTO_CLIENT_IP / FILE_CRYPTO_LIB_DIR
# FILE_CRYPTO_MODE=cli ./scripts/run.sh
# curl -sf http://127.0.0.1:18074/health
# curl -sf http://127.0.0.1:18074/v1/ready
# 业务侧：.env 设 FILE_CRYPTO_SERVICE_URL=http://host.docker.internal:18074
#        deploy/config/review-gateway.docker.yaml → parse.file_crypto.enabled=true
#        path 模式注意见 DELIVERY_HANDOFF §3.2⑧（staged_path 必须是 /app/.../plain/）

# ③ 审图业务（CPU）
cd "$ROOT/product/deploy"
docker compose -f compose.yml up -d --no-build --pull never
```

### 3.5 自测

```bash
cd "$ROOT/product/deploy"
bash scripts/preflight.sh
bash scripts/verify_stack.sh http://127.0.0.1:8080
```

手工：Demo → 规则中心九个规则包 → 上传 1 张**明文**图跑通。蜂巢再测 1 张**密文**图：不得弹「没有可识别的图纸」；`staging/<批>/plain/` 存在；`meta.json` 里 `encrypted: true` 且 `staged_path` 以 `/app/` 开头（见 §3.2⑧）。

---

## 4. 是否需要重新打包


| 变更                         | 要不要重打             | 动作                                                                      |
| -------------------------- | ----------------- | ----------------------------------------------------------------------- |
| 仅文档 / `.env`               | 否                 | 现场改配置                                                                   |
| **仅开登录 / 公司许可**（yaml + `.env`） | **否**            | 见 **§3.2⑥**；recreate 业务容器即可，**不必** load 新 app / 算力 / DEK              |
| 业务 Python / Demo / 网关解密客户端 | 轻量重打 app          | 见 **§0.1**；`build_image.sh` + 只 pack app                                |
| 旁路解密 Python/CLI 逻辑         | 重打 crypto runtime | `bash scripts/pack_file_crypto_runtime.sh`（或 `INCLUDE_FILE_CRYPTO=1`）   |
| 客户 SO / lic                | 否                 | 现场安装，永不进交付包                                                             |
| ai-model **requirements**  | 要                 | `NO_CACHE=1 bash ai-model-service/deploy/scripts/build_image.sh` 再 save |
| 仅 runtime / data / models  | 否整镜像              | `INCLUDE_AI_MODEL=0 … pack_release` 或单独跑 pack_*.sh                      |


```bash
# 只重打 app + 小包
INCLUDE_LICENSE_SERVER=0 INCLUDE_AI_MODEL=0 INCLUDE_REDIS=0 \
  DATA_PROFILE=factory bash scripts/pack_release.sh

# 仅 app（网关解密客户端更新时推荐）
INCLUDE_LICENSE_SERVER=0 INCLUDE_AI_MODEL=0 INCLUDE_REDIS=0 \
  INCLUDE_RUNTIME=0 INCLUDE_MODELS=0 INCLUDE_DATA_SEED=0 INCLUDE_FILE_CRYPTO=0 \
  bash scripts/pack_release.sh
```

### 4.1 耗时参考


| 场景                          | 大致耗时       |
| --------------------------- | ---------- |
| 首次 / `NO_CACHE=1` GPU build | 约 1.5～3 小时 |
| 业务 app 小改 rebuild           | 约 3～15 分钟  |
| verify_stack                | 约 1～3 分钟   |


---

## 5. 端口一览


| 默认             | 用途               | 本交付栈         |
| -------------- | ---------------- | ------------ |
| 8080           | Gateway / Demo   | ✅            |
| 6379           | Redis            | ✅            |
| 8010           | DEK              | ✅            |
| **8100**       | ai-model         | ✅            |
| 8068–8073、8075 | 下游业务             | ✅            |
| **18074**      | 旁路解密 file-crypto | ✅ 蜂巢；宿主机进程推荐 |
| 8091           | 评测台              | ❌ 不打包        |


冲突时改对应 `*_HOST_PORT`（见 `.env.example`）。**改端口后须同步业务侧 URL**，对应关系如下：


| 改了哪个宿主机端口                                | 同步改哪里                                                                                                                                                                                                        |
| ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| DEK `MODEL_LICENSE_HOST_PORT`（默认 8010）   | ① `license_server/deploy/.env` 本身；② **业务** `drawing-intelligence/deploy/.env` 的 `MODEL_LICENSE_SERVER`；③ `ai-model-service/config/local.yaml` 的 `model_license.server`（须含同一端口；容器内主机用 `host.docker.internal`） |
| 算力 `AI_MODEL_SERVICE_HOST_PORT`（默认 8100） | **业务** `.env` 的 `AI_MODEL_SERVICE_URL` 与 `LAYOUT_API_BASE_URL`（二者通常同址，如 `http://host.docker.internal:18100`）                                                                                                 |
| Gateway `GATEWAY_HOST_PORT`（默认 8080）     | 浏览器访问地址；一般**不必**改业务 `.env` 里的下游 URL                                                                                                                                                                          |
| 下游 `*_HOST_PORT`（8068–8075 等）            | 业务 `.env` 里对应 `http://host.docker.internal:<端口>`（`TEXT_EXTRACT_URL` 等）                                                                                                                                       |
| Redis `REDIS_HOST_PORT`                  | 仅宿主机侧调试用；容器内业务仍走 Compose 服务名时通常**不用**改                                                                                                                                                                       |


备选端口示例：DEK `18010`、Gateway `18080`、下游 `18068–18075`、Redis `16379`、算力 `18100`。

---

## 6. 分支 / 规则包 profile

当前出库用 `DATA_PROFILE=factory|fengchao`；细节见 `pack_data_seed.sh` 与 `data/rules/profiles/`。

---

## 7. 蜂巢 / MIG 环境注意（专项）

对照 `tmp/蜂巢部署专测`（多服务规范 + MIG 速查），标准交付栈上线前请核对下列**差异点**；其余仍按本文 §3～§5。


| 点                         | 说明                                                                                                                        |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| **禁止 `gpus: all` / 整卡引用** | MIG 机须绑**切片 UUID**（`MIG-xxxx`），Compose 示例：`devices: [nvidia.com/gpu=MIG-xxxx]`（见专测附录 A）。勿用 `gpu=all` / `GPU-整卡UUID`。      |
| **切/删 MIG 后刷 CDI**        | 变更切片后必须 `nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`，否则容器 `device not found`。仅重启机器/容器一般不用重刷。                   |
| **领片 + 登记**               | 上线前与管理员同步附录 B（端口）/ C（服务）/ F（MIG 登记）；端口优先用专测号段（推理 API 常在 `10000–19999`），再回写本文 §5 的业务 URL。                                  |
| **目录规范（可选对齐）**            | 专测倾向 `/opt/<服务>/` + `/data/<服务>/`；交付默认解压到自选 `$ROOT` 亦可，但**勿**多服务共用同一 data/logs，且 `models_cache` 勿 root 独占（需写权限则 `chown`）。 |
| **本机是否只跑算力**              | 规范写「GPU 机优先只放推理」；若业务/Demo 必须同机，提前登记并控内存上限，避免与其它推理抢资源。                                                                     |
| **版面 mode**               | 保持 `upload` + `LAYOUT_API_BASE_URL`→本机算力；**不要**改成专测旧文档里的外部版面 IP（除非客户明确不用本仓 YOLO）。                                         |
| **旁路解密**                  | 宿主机跑 file-crypto（:18074）+ 开 `file_crypto.enabled`；SO/lic/中间件按点检清单；**不要**把授权打进镜像。**path 模式**见 §3.2⑧：`staged_path` 必须是容器 `/app/.../plain/`，禁止用宿主机 resolve 路径。                        |
| **大模型 Token**             | 只改业务 `.env` 的 `LLM_API_TOKEN` / `VLM_API_TOKEN` 等；`providers/*.yaml` 骨架一般不动。                                              |
| **实例池与 MIG 显存**           | 2g.20gb 等小片上，`local.yaml` 里 `backpressure.layout.max_in_flight` 勿盲目加大（默认 3 可能偏满），按显存实测下调。                                 |
| **专测旧路径**                 | 单独 `layout_detection`、旧端口表等以**本文 + 当前 Compose** 为准；专测作 MIG / 端口登记 / CDI 经验参考。                                             |


---

## 8. 文档索引


| 文档                                             | 读者            |
| ---------------------------------------------- | ------------- |
| [CUSTOMER_PRECHECK.md](./CUSTOMER_PRECHECK.md) | 客户 IT 点检（含登录 §三、公司许可 §四） |
| [CAD_PARSE_INTERNAL_PRECHECK.md](./CAD_PARSE_INTERNAL_PRECHECK.md) | **对内**：CAD 专机（DWG/PRT）点检与联调 |
| 本文                                             | 出库 / 实施（含 §3.2⑥ 登录与许可配置）   |
| [README.md](./README.md)                       | 同机 Compose 总览                 |


