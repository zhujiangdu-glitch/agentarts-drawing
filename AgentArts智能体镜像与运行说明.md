# AgentArts 智能识图智能体镜像与运行说明

本文说明当前仓库里智能识图智能体接入华为云智果（AgentArts）时的镜像打包方式、镜像内容分布、进程启动方式、健康检查，以及会影响智能体能否运行、能否被平台探活的配置。

依据只来自下列材料：

- 打包定义：`zhujiangdu/agentarts/inforcenterrag/Dockerfile`、同目录 `.dockerignore`
- 运行代码：`drawing_recognize/` 与它在进程内调用的 `drawing-intelligence/pipeline_all`
- 已打出的镜像包：`zhujiangdu/agentarts/drawing-recognize-agentarts-arm64.tar`（2026-12-01 17:27 构建，标签 `drawing-recognize:agentarts`）

当前工作区源码晚于该 tar。第 12 节单独记录包内实测与当前源码的差异。下文第 1 节到第 11 节按当前源码和 Dockerfile 描述下一次打包会得到的运行方式。

## 1. 镜像定位

这是一个单进程 CPU 镜像，不是图纸审核整栈，也不是 GPU 推理镜像。

容器启动后只跑识图智能体。进程内直接调用尺寸流水线和文本四块流水线，不在容器里再起 dimension-service、text-extract、Redis、ARQ Worker 或算力服务。版面检测、符号检测、OCR 和视觉语言模型都通过 HTTP 访问容器外的地址。GPU 权重不进镜像。

AgentArts 运行时只接受 ARM64 镜像。已打出的包平台为 `linux/arm64`、变体 `v8`。

| 项 | 值 |
| --- | --- |
| 基础镜像 | `python:3.11-slim-bookworm` |
| 已打出包中的 Python | 3.11.18 |
| 工作目录 | `/app` |
| 监听 | `0.0.0.0`，端口见第 6 节 |
| 启动命令 | `opentelemetry-instrument python -m drawing_recognize` |
| 平台入口配置 | `drawing_recognize.app:app` |
| 运行用户 | 未设置 `USER`，镜像内为 root |
| Docker `HEALTHCHECK` | 无 |
| `VOLUME` | 无 |

## 2. 打包方式

构建上下文是仓库根目录 `zhujiangdu/agentarts/inforcenterrag`。Dockerfile 只复制两个业务目录，其余目录即使出现在上下文里也不会进入镜像。

在 **Ubuntu 22.04 ARM64**、已安装 Docker 和 `agentarts-sdk` 的机器上，于仓库根目录执行：

```bash
docker build -t drawing-recognize:agentarts .

pip install agentarts-sdk
agentarts configure --entrypoint drawing_recognize.app:app
agentarts launch
```

`agentarts launch` 按根目录 Dockerfile 构建 ARM64 镜像，推到华为云 SWR，并部署到 AgentArts 运行时。仓库说明中的区域是西南-贵阳一（`cn-southwest-2`）。SWR 组织名、镜像仓库名和运行时实例名不在本仓库里，以当时 `agentarts configure` 写入的本地配置为准。

Dockerfile 自身没有 `--platform`。在 x86_64 上直接 `docker build` 会打出 amd64 镜像，AgentArts 运行时不接受。需要在 ARM64 机器上构建，或显式使用 ARM64 构建器。

构建步骤：

1. 把 Debian 与 pip 源换成华为云镜像。
2. 安装 OpenCV 运行库：`libgl1`、`libglib2.0-0`、`libgomp1`。
3. 安装 `drawing_recognize/requirements.txt`，再安装 `drawing-intelligence/pipeline_all/requirements.txt`。
4. 安装 AgentArts LangChain/LangGraph 观测探针 whl（见第 13 节）。
5. 复制 `drawing_recognize` 到 `/app/drawing_recognize`。
6. 复制 `drawing-intelligence/pipeline_all` 到 `/app/drawing-intelligence/pipeline_all`。
7. 设置 `PYTHONUNBUFFERED=1`、`PYTHONPATH=/app`，声明端口 8080，启动命令为 `opentelemetry-instrument python -m drawing_recognize`。

pip 默认索引：

```text
https://repo.huaweicloud.com/repository/pypi/simple
```

可用构建参数 `PIP_INDEX_URL` 覆盖。

`drawing_recognize/requirements.txt` 含 `agentarts-sdk`。镜像里装上 SDK 后，`drawing_recognize.app:app` 会走平台运行时应用，而不是纯本地 FastAPI。见第 6 节。

## 3. 构建时排除的内容

`.dockerignore` 在复制前生效。下列内容不会进入镜像：

| 排除项 | 原因 |
| --- | --- |
| `.git`、`__pycache__`、`.pytest_cache`、`*.pyc` | 版本库与字节码 |
| `**/.env` | 模型地址和密钥只在运行时注入 |
| `drawing_recognize/data` | 运行时上传和产物目录，不把本机数据打进去 |
| `drawing_recognize/tests` | 智能体单测 |
| `*.pt`、`*.pth`、`*.pdparams`、`*.pdiparams`、`**/model_weights` | GPU / 推理权重 |
| `drawing-intelligence/pipeline_all/models_cache` | 离线模型缓存 |
| `ai-model-service`、`drawing_parse_service`、`license_server`、`drawing_service_tools` | 不在本镜像的复制范围内；忽略规则再挡一层 |

Dockerfile 没有复制这些兄弟目录，忽略规则是双重保险。

`.dockerignore` **没有**排除 `pipeline_all` 里的测试、文档、`keys/signing_public.pem` 和 `license.yaml`。这些会随 `pipeline_all` 整目录进入镜像。已打出的包中，`pipeline_all` 层有 1229 个文件，其中包含各服务的 `tests`。

## 4. 镜像内目录分布

容器内业务代码只有两处。

```text
/app
├── drawing_recognize/                          智能体进程、页面、平台协议
└── drawing-intelligence/pipeline_all/          尺寸与文本流水线及其配置
```

`PYTHONPATH=/app`。智能体代码以 `drawing_recognize` 导入。流水线代码在首次识图时把 `/app/drawing-intelligence/pipeline_all` 插入 `sys.path`，再导入 `dimension_service`、`text_extract_service`、`pipeline_shared`。

### 4.1 `/app/drawing_recognize`

已打出的镜像中该层约 1.6 MB、37 个文件。当前源码目录约 1.7 MB，其中页面静态资源约 1.6 MB。

| 路径 | 作用 |
| --- | --- |
| `__main__.py` | 进程入口，用 uvicorn 挂 `app` |
| `app.py` | 平台应用或本地 FastAPI、探活、上传、识图 |
| `activity.py` | 进行中的识图计数，决定 `/ping` 返回 `Healthy` 还是 `HealthyBusy` |
| `agent.py` | LangGraph：有图纸时并行跑两个工具，再调用对话模型 |
| `config.py` | 启动时读环境变量，并补齐访问方式、密钥头和算力根地址 |
| `paths.py` | 数据目录、流水线源码路径 |
| `uploads.py` | 平台上传落盘，按 `file_id` 取回 |
| `jobs.py` | 识图页文本任务，进程内线程执行，不经过 Redis |
| `tools/dimension_extract.py` | 进程内调用尺寸流水线 |
| `tools/text_regions.py` | 进程内调用文本四块流水线 |
| `routes/` | 识图页使用的 `/api/dimension`、`/api/text`、`/api/recognize/page` |
| `web/` | 识图页面、PDF.js |
| `chains/`、`schemas/` | 页面结果组装 |

镜像中不包含 `drawing_recognize/tests`、`drawing_recognize/data`、`.env`。

### 4.2 `/app/drawing-intelligence/pipeline_all`

源码目录约 43 MB。已打出的镜像中该层压缩后约 43 MB。整目录被复制，智能体实际跑通识图时用到的是其中一部分。

识图路径实际加载：

| 目录 | 作用 |
| --- | --- |
| `dimension_service/` | 绘图区尺寸。智能体调用 `dimension_service.api.app._run_document`，不启动该服务的 HTTP 端口 |
| `text_extract_service/` | 标题栏、变更栏、明细表、技术要求。智能体调用 `text_extract_service.pipeline.runner.run_text_extract` |
| `pipeline_shared/` | 算力 HTTP 客户端、OpenAI 地址与密钥头、日志 |
| `drawing_review_service/config/` | 被上述两者的配置加载器引用，解析 YAML 和环境变量 |
| `config/text-extract.yaml`、`config/shared.yaml` | 文本流水线默认配置 |
| `dimension_service/config/default.yaml` | 尺寸流水线在本进程中的默认配置 |

一并进入镜像、但本进程不单独启动的服务代码：

`audit_engine_service`、`audit_model_service`、`config_schema_service`、`drawing_review_service` 主体、`eval_console_service`、`icplogin`、`orientation_service`、`standard_service`，以及 `paper2slices`、`text_coord`。

这些目录被复制是因为 Dockerfile 复制的是整个 `pipeline_all`，不是因为智能体进程会监听它们的端口。

许可相关文件也在镜像里，当前代码不使用：

- `license.yaml` 中 `license.enabled` 为 `false`。
- `pipeline_shared/license_guard.py` 的校验函数直接返回，不导入 `htlicense`。
- `keys/signing_public.pem` 会进入镜像。当前识图路径不读取它。

`pipeline_all/requirements.txt` 写明本镜像不安装 `torch`、`paddle`、`paddleocr`、`ultralytics`。已打出的包中可以确认没有这些包，已安装的与识图直接相关的版本见第 5 节。

## 5. 已安装的运行时软件

系统包只为 OpenCV 准备：`libgl1`、`libglib2.0-0`、`libgomp1`。基础镜像另带 `ca-certificates`、`netbase`、`tzdata`。

已打出镜像的 pip 层压缩后约 918 MB，是整包体积的主体。该层中与本智能体相关的版本：

| 包 | 镜像内版本 |
| --- | --- |
| agentarts-sdk | 0.1.12 |
| fastapi | 0.165.0 |
| uvicorn | 0.55.0 |
| langchain | 1.5.2 |
| langchain-core | 1.8.5 |
| langchain-openai | 1.8.5 |
| langgraph | 1.2.24 |
| numpy | 2.4.6 |
| opencv-python | 5.1.0.95 |
| pillow | 13.0.0 |
| pymupdf | 2.2 |
| pyyaml | 6.0.4 |
| httpx | 0.29.0 |
| requests | 2.34.2 |
| python-dotenv | 1.2.4 |
| pydantic | 2.14.4 |
| redis | 5.3.1 |
| arq | 0.28.0 |

`redis` 和 `arq` 随 `pipeline_all/requirements.txt` 装入。智能体识图路径不连接 Redis，也不启动 ARQ Worker。YAML 里的队列配置只在单独启动 dimension-service 或 text-extract 时才有意义，本镜像的启动命令不会做这件事。

`requirements.txt` 还声明了 `pyodbc`、`oracledb`、`pymysql`、`pycryptodome`。它们服务原审图栈的数据库和许可配套，识图主路径不使用。

## 6. 进程如何启动

镜像命令：

```text
python -m drawing_recognize
```

`__main__.py` 在导入应用前先导入 `drawing_recognize.config`，再交给 uvicorn：

| 项 | 取值 |
| --- | --- |
| 地址 | 环境变量 `HOST`，缺省 `0.0.0.0` |
| 端口 | `AGENT_RUN_PORT`，否则 `PORT`，否则 `8080` |
| 进程数 | uvicorn 默认 1 个进程，Dockerfile 没有 `--workers` |

`create_app()` 的选择：

1. 环境变量 `DRAWING_RECOGNIZE_LOCAL` 为 `1`、`true` 或 `TRUE` 时，即使装了 SDK 也使用本地 FastAPI。
2. 能导入 `agentarts.sdk.AgentArtsRuntimeApp` 时，使用平台运行时应用。镜像内已安装 SDK，云上默认走这条。
3. 导入失败时，使用本地 FastAPI，协议路径保持一致，便于没有 SDK 的环境调试。

平台应用做三件事：

- `@app.ping`：返回 `Healthy` 或 `HealthyBusy` 字符串。
- `@app.entrypoint`：处理平台 `POST /invocations`，调用 `handle_invocation`。
- 把完整业务 FastAPI 挂到 `/`。识图页、`/health`、`/ping`、上传和识别仍在同一进程。

平台运行时自身只内置 `/ping`、`/invocations`、`/ws`。上传和识图是自定义路径。网关要按前缀转发，部署使用的 `.agentarts_config.yaml` 需要：

```yaml
runtime:
  invoke_config:
    url_match_type: PREFIX_MATCH
```

未设置前缀匹配时，网关只放行 `/invocations`，`/invocations/files` 和 `/invocations/recognize` 到不了容器。

云上调用形如：

- `POST /runtimes/{运行时名称}/invocations/files`
- `POST /runtimes/{运行时名称}/invocations/recognize`

`.agentarts_config.yaml` 由 `agentarts configure` 写在构建机本地，不进镜像。

## 7. 健康检查

镜像配置里没有 Docker `HEALTHCHECK`。已打出的镜像包中 `Healthcheck` 为空。容器是否健康，由 AgentArts 访问应用的 `/ping` 决定，不由 Docker 健康检查决定。

### 7.1 平台探活

当前源码在平台应用上注册：

```text
@app.ping
返回 "HealthyBusy" 或 "Healthy"
```

这是给 AgentArts 的探活。返回值是字符串，不是 JSON。识别在工作线程里执行时，探活仍要立刻返回，并用 `HealthyBusy` 表示当前有识图任务。

SDK 把这个字符串写成 HTTP 响应的具体格式由 `agentarts-sdk` 0.1.12 决定，本仓库没有再包一层。

### 7.2 业务进程上的 HTTP 探活

挂到同一进程的 FastAPI 另外提供：

| 方法与路径 | 空闲 | 有识图任务进行中 |
| --- | --- | --- |
| `GET /ping` | `{"status":"Healthy"}` | `{"status":"HealthyBusy"}` |
| `GET /health` | `{"status":"ok","service":"drawing_recognize"}` | 与是否忙无关，始终为 `ok` |

`/health` 只表示进程能响应，不表示模型或算力服务可达，也不表示当前有没有识图任务。

本地没有 SDK 时，平台探活和业务探活是同一个 `GET /ping`。装有 SDK 时，平台 `@app.ping` 与 FastAPI `GET /ping` 同时存在。AgentArts 网关探活打的是平台运行时的 `/ping`。

### 7.3 什么情况会变成 HealthyBusy

`activity.inflight` 是进程内计数，有任务进入加一，结束减一。计数大于 0 时为忙。

会计入的路径：

- 平台 `POST /invocations`，以及由它转来的按 `file_id` 识图
- 识图页 `POST /api/dimension/...` 的尺寸提取
- 识图页文本任务线程（`jobs.py` 创建任务后在后台线程执行）

不会计入的路径：

- `GET /ping`、`GET /health`
- 只上传、不识别
- `POST /api/recognize/page`。该接口直接调用智能体，没有进入 `track()`

因此页面若走 `/api/recognize/page`，平台探活在识别期间仍可能看到 `Healthy`。平台协议入口和尺寸、文本页面入口会看到 `HealthyBusy`。

### 7.4 探活会不会被识图堵住

业务 FastAPI 的 `POST /invocations` 使用 `asyncio.to_thread`，识别不占事件循环，同进程的 `/ping` 仍能返回。

当前源码里平台 `@app.entrypoint` 是同步函数，直接调用 `handle_invocation`。识图本身可能持续数分钟。若 SDK 在事件循环线程里调用这个同步函数，识别期间新的 `/ping` 会排在该调用之后。本仓库没有 SDK 的线程模型说明，不能据此断定云上探活一定不被阻塞。

`HealthyBusy` 的作用是告诉平台“进程还活着，但正在处理请求”。平台收到 `HealthyBusy` 之后是继续派发、停止派发，还是仍按超时重启，由 AgentArts 运行时策略决定，本仓库没有这份策略。

## 8. 对外接口

同一进程同时提供平台协议和识图页。

| 方法与路径 | 作用 |
| --- | --- |
| `GET /` | 识图页 |
| `GET /ping` | 探活，见第 7 节 |
| `GET /health` | 进程存活，不反映模型是否可用 |
| `POST /invocations` | 平台对话入口。正文用 `message` 或 `prompt`；带容器内路径时加 `file_path`、`page` |
| `POST /invocations/files`、`POST /files` | 上传。平台走 JSON：`filename`、`file_base64`。本地还接受 multipart 字段 `file` |
| `POST /invocations/recognize`、`POST /recognize` | 按 `file_id` 识图。可选 `message` 或 `prompt`、`page` |
| `POST /api/dimension/...` | 识图页绘图区 |
| `POST /api/text/...`、`GET /api/jobs/{job_id}` | 识图页文本四块，先建任务再轮询 |
| `POST /api/recognize/page` | 单页并行识图 |
| `POST /api/drawing-upload` | 页面归档上传 |

上传成功只返回 `file_id`。文件写到数据目录 `uploads/{file_id}/source{后缀}`，旁边有 `meta.json`。

允许的后缀：`.png`、`.jpg`、`.jpeg`、`.bmp`、`.tif`、`.tiff`、`.webp`、`.pdf`。内容以 `%PDF-` 开头时按 PDF 处理。

识图返回 JSON：`response`、`status`、`drawing`、`text`。带 `file_id` 时一并返回。有平台 `session_id` 时写入结果。

有图纸时，两个工具在线程池里并行：

- 绘图区尺寸：`extract_drawing_dimensions`
- 文本四块：`extract_text_regions`

然后由对话模型根据工具结果做简短说明。未配置对话模型时，工具仍会执行，`response` 里是条数摘要，不调用对话接口。没有图纸且没有对话模型时，`status` 为 `error`。

工具异常时，平台入口捕获后返回 `status=error` 和异常文本，进程不退出。`/api/recognize/page` 会把异常变成 HTTP 4xx/5xx。

## 9. 运行时必须由外部环境注入的内容

密钥和模型地址不进镜像。本地调试放在 `drawing_recognize/.env`，该文件被 `.dockerignore` 排除。云上由运行时注入同名环境变量。

`config.py` 在进程启动时执行一次：去掉密钥值里误写的 `Bearer ` 前缀；空缺时把访问方式补成 `direct`，密钥头补成 `Authorization`；用 `VLM_API_TOKEN` 补 `DIMENSION_VLM_API_TOKEN`；若设置了 `DRAWING_LAYOUT_URL`，取其源站写入 `AI_MODEL_SERVICE_URL` 和 `LAYOUT_API_BASE_URL`。

### 9.1 对话模型

| 变量 | 作用 |
| --- | --- |
| `MODEL_URL` | 对话地址 |
| `MODEL_NAME` | 模型名 |
| `MODEL_API_KEY` | 密钥。未设置则不创建对话模型 |
| `MODEL_ACCESS` | `direct` 或 `proxy`，缺省 `direct` |
| `MODEL_API_KEY_HEADER` | 缺省 `Authorization` |

`direct`：地址已以 `/v1` 或 `/v2` 结尾则保持，否则补 `/v1`，再拼 `/chat/completions`。请求头为 `Authorization: Bearer <密钥>`。

`proxy`：地址改写到 `{端点}/inference/v1`，再拼 `/chat/completions`。请求头用 `MODEL_API_KEY_HEADER`，值不加 `Bearer`。

### 9.2 文本四块使用的视觉模型

文本流水线读取 `VLM_API_BASE_URL`（或 `VLM_BASE_URL`）、`VLM_MODEL_NAME`、`VLM_API_TOKEN`。未设置时使用镜像内 `config/shared.yaml`：

- 地址 `http://ai.hoteamsoft.com:8801/v1`
- 模型 `Qwen3.8-27B`
- 密钥为空

空密钥时，文本结构化调用会在请求视觉模型阶段失败。这是运行时配置问题，不是镜像里带了可用密钥。

`VLM_ACCESS` 缺省 `direct`。文本侧端点解析走 OpenAI 兼容规则：补 `/v1`，直连时加 `Bearer`。它和对话模型不是同一套 `MODEL_*` 变量。

### 9.3 绘图区尺寸使用的视觉模型

本进程调用尺寸流水线时，配置文件固定为镜像内：

```text
/app/drawing-intelligence/pipeline_all/dimension_service/config/default.yaml
```

原因是智能体直接调用 `_run_document`，不会触发 dimension-service 自己的 HTTP 启动逻辑。因此环境变量 `DIMENSION_CONFIG`、`PIPELINE_CONFIG` **不会**切换这份配置。

该 YAML 中的视觉模型默认值是 `https://www.autodl.art/api/v1`、模型名 `Qwen3.5-397B-A17B`。下列环境变量可以覆盖端点和密钥，无需改 YAML：

| 变量 | 作用 |
| --- | --- |
| `DIMENSION_VLM_API_BASE_URL` | 尺寸视觉模型地址 |
| `DIMENSION_VLM_MODEL_NAME` | 尺寸视觉模型名 |
| `DIMENSION_VLM_API_TOKEN` | 尺寸视觉模型密钥。空则依次看 `VLM_API_TOKEN`、`VLM_API_TOKENS`、`LLM_API_TOKEN` |
| `DIMENSION_VLM_ACCESS` | 缺省跟随 `VLM_ACCESS` |
| `DIMENSION_VLM_API_KEY_HEADER` | 缺省跟随 `VLM_API_KEY_HEADER` |

`config.py` 会把 `VLM_API_TOKEN` 抄到 `DIMENSION_VLM_API_TOKEN`。它不会把 `VLM_API_BASE_URL` 抄到 `DIMENSION_VLM_API_BASE_URL`。只配置文本视觉模型地址时，尺寸视觉模型仍走 `default.yaml` 里的地址。

### 9.4 版面、符号和 OCR

四路检测都不在本进程加载权重，只发 HTTP multipart。

| 变量 | 未设置时的路径 |
| --- | --- |
| `DRAWING_LAYOUT_URL` | `{AI_MODEL_SERVICE_URL}/v1/drawing/layout/detect` |
| `DRAWING_SYMBOL_URL` | `{AI_MODEL_SERVICE_URL}/v1/drawing/symbol/detect` |
| `DRAWING_OCR_TEXT_URL` | `{AI_MODEL_SERVICE_URL}/v1/drawing/ocr/text/recognize` |
| `DRAWING_OCR_DIMENSION_URL` | `{AI_MODEL_SERVICE_URL}/v1/drawing/ocr/dimension/recognize` |

`AI_MODEL_SERVICE_URL` 的来源顺序：

1. 已有环境变量 `AI_MODEL_SERVICE_URL`
2. `config.py` 从 `DRAWING_LAYOUT_URL` 取出的源站
3. 镜像内 `config/shared.yaml` 的 `http://127.0.0.1:8100`

镜像内没有算力服务。三个地址都没配时，请求会打到容器内的 `127.0.0.1:8100`，识图会在检测阶段失败。云上必须把四路地址指到 AgentArts 容器能够访问的算力服务或模型代理。

密钥与访问方式：

| 变量 | 作用 |
| --- | --- |
| `COMPUTE_API_KEY` | 四路检测共用密钥 |
| `COMPUTE_ACCESS` | `direct` 或 `proxy`，缺省 `direct` |
| `COMPUTE_API_KEY_HEADER` | 缺省 `Authorization` |
| `DRAWING_LAYOUT_MODEL`、`DRAWING_SYMBOL_MODEL`、`DRAWING_OCR_TEXT_MODEL`、`DRAWING_OCR_DIMENSION_MODEL` | 仅 `COMPUTE_ACCESS=proxy` 时写入请求字段 `model` |

`direct` 使用 `Authorization: Bearer <密钥>`。`proxy` 使用指定请求头且不加 `Bearer`。`DRAWING_*_URL` 已设置时按该完整地址调用，代码不会再自动插入 `/inference`。代理模式应把 URL 写成代理上的完整调用地址。

超时默认 180 秒，429 最多再试 3 次。该重试只覆盖单次检测请求，不覆盖整页识图。

### 9.5 其他影响进程的变量

| 变量 | 作用 |
| --- | --- |
| `AGENT_RUN_PORT`、`PORT` | 监听端口，优先前者 |
| `HOST` | 监听地址，缺省 `0.0.0.0` |
| `DRAWING_RECOGNIZE_LOCAL` | 为 `1` / `true` / `TRUE` 时强制本地 FastAPI |
| `DRAWING_RECOGNIZE_DATA` | 数据目录。未设置时为 `/app/drawing_recognize/data` |
| `TEXT_EXTRACT_CONFIG` | 文本流水线配置路径。未设置时用包内 `default.yaml`，它再包含 `config/text-extract.yaml` |
| `PDF_STRUCTURE_EXTRACT_MODE` | 文本结构化模式。未设置时采用 YAML 中的 `crop_only` |
| `PDF_USE_DUAL_PANEL` | 是否把 OCR 双面板送给视觉模型。未设置时采用 YAML 中的关闭 |
| `agentarts_agentops_otel_agent_apm_enable` | Trace 开关，需为 `true` |
| `agent_resource_id` | 观测智能体 ID |
| `agent_name` | 观测智能体名称 |
| `agentarts_agentops_apm_token` | APM 接入 Token |
| `agentarts_agentops_apm_exporter_endpoint` | APM 上报地址 |
| `agentarts_agentops_otel_agent_aom_enable` | Metric 开关；请求次数依赖此项为 `true` |
| `agentarts_agentops_aom_access_code` | AOM 接入凭证 |
| `agentarts_agentops_aom_exporter_endpoint` | AOM 上报地址 |
| `agentarts_agentops_aom_prometheus_id` | AOM Prometheus 实例 ID |
| `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` | 是否上报 LLM 输入/输出正文 |

观测相关变量取值来自 AgentArts「接入中心」，详见第 15 节。不要打进镜像。

PDF 光栅 DPI 在智能体侧固定为 150，与尺寸配置 `pdf.dpi: 150`、文本配置 `raster_dpi: 150` 一致。

## 10. 数据目录与重启后的状态

镜像不声明数据卷。默认目录 `/app/drawing_recognize/data` 在第一次使用时创建，位于容器可写层。

| 子目录 | 内容 |
| --- | --- |
| `uploads/{file_id}/` | 平台上传的原文件和 `meta.json` |
| `dimension/{uuid}/` | 尺寸流水线产物 |
| `text/{uuid}/` | 文本四块产物 |
| `recognize/{uuid}/` | 页面单页识别的输入 |
| `staged/{uuid}/` | 识图页暂存 |
| `archive/` | `/api/drawing-upload` 的副本 |

`file_id` 只在这个目录里有效。容器重建或换实例后，旧 `file_id` 找不到文件。平台协议要求先上传、再按 `file_id` 识别，两次请求必须落到同一可写目录。当前镜像没有把该目录挂到外部卷。

文本流水线还会在服务目录下写日志，默认是：

```text
/app/drawing-intelligence/pipeline_all/text_extract_service/data/logs/text_extract.log
```

尺寸流水线的日志相对 `dimension_service` 目录。这些路径同样在容器可写层，重启后不保留。进程以 root 运行，默认可以写这些目录。

识图页的文本任务表只在内存中。进程退出后，未取走的 `job_id` 消失。

## 11. 一次识图的进程内路径

平台按文件识图时：

1. `POST /invocations/files` 把文件写入数据目录，返回 `file_id`。此步不调用模型。
2. `POST /invocations/recognize` 按 `file_id` 找到文件，进入 `handle_invocation`，探活计数加一。
3. LangGraph 发现有文件路径，并行执行尺寸工具和文本工具。
4. 尺寸工具在本进程跑 `default.yaml` 对应的流水线：PDF 先转成页图，再通过 HTTP 做版面、符号和尺寸 OCR，然后调用尺寸视觉模型。
5. 文本工具在本进程跑文本流水线：按 150 DPI 光栅化指定页，通过 HTTP 做版面和文本 OCR，再调用文本视觉模型抽出四块。
6. 两个工具都返回后，若配置了对话模型，再请求一次对话接口生成 `response`。
7. 探活计数减一。`/ping` 从 `HealthyBusy` 回到 `Healthy`。

任一步外部 HTTP 不可达，该次识图失败。进程保持监听，下一次 `/ping` 仍可返回。失败不会在镜像内自动切换到本地权重，因为镜像里没有权重。

## 12. 已打出的镜像包

文件：`zhujiangdu/agentarts/drawing-recognize-agentarts-arm64.tar`

| 项 | 实测 |
| --- | --- |
| 格式 | OCI 镜像布局，同时带 Docker `manifest.json` |
| 大小 | 约 1.3 GB |
| 构建时间 | 2026-12-01 17:27:23 +08:00 |
| 标签 | `drawing-recognize:agentarts` |
| 平台 | `linux/arm64/v8` |
| 层数 | 11 |
| 命令 | `python -m drawing_recognize` |
| 工作目录 | `/app` |
| 环境变量 | 基础镜像变量，另加 `PYTHONUNBUFFERED=1`、`PYTHONPATH=/app` |
| 暴露端口 | `8080/tcp` |
| 健康检查 | 无 |
| 入口 | 无 Docker `ENTRYPOINT` |

体积主要在三层：pip 安装约 918 MB，基础镜像中的 Python 与系统层约 100 MB 和 51 MB，`pipeline_all` 约 43 MB。`drawing_recognize` 约 1.6 MB。

该包的构建历史与当前 Dockerfile 的步骤一致，复制进去的也是上述两个目录，没有 `.env`、没有 `drawing_recognize/tests`、没有 `models_cache`、没有权重文件。

该包里的 `app.py` 与当前源码有两处影响运行的差别：

1. 包内平台应用只有 `@app.entrypoint`，没有 `@app.ping`。探活依赖挂进去的 FastAPI `GET /ping`。当前源码增加了 `@app.ping`，直接向平台返回 `Healthy` 或 `HealthyBusy`。
2. 包内平台入口是 `async def`。当前源码改为同步 `def`。两者函数体都是同步调用识图，没有在平台入口里使用 `asyncio.to_thread`。
3. 包内 `__init__.py` 没有 `RECOGNIZE_BUILD`。当前源码启动时会打印 `BUILD=20261202-1124`。

因此，若云上跑的是这份 tar，探活行为以包内 FastAPI `GET /ping` 为准；按当前源码重新 `agentarts launch` 之后，才会带上 `@app.ping`。

## 13. 对智能体运行的直接影响

下列事项会改变云上能否启动、探活是否通过、识图是否成功。

1. 架构必须是 ARM64。x86_64 镜像不能部署到该运行时。
2. 容器内必须能导入 `agentarts-sdk`。当前依赖文件已包含它，已打出的包版本为 0.1.12。导入失败时进程仍能以本地 FastAPI 启动，但不再是平台运行时应用。
3. 监听端口必须是平台注入的 `AGENT_RUN_PORT` 或 `PORT`。代码已按这个顺序读取。
4. 网关必须使用 `PREFIX_MATCH`，否则上传和按文件识图的自定义路径被网关拒绝。
5. 镜像没有 Docker 健康检查。平台只看应用 `/ping`。`/health` 不表达忙碌，也不检查外部模型。
6. 识别期间平台入口是同步调用。需要确认 SDK 是否在独立线程执行入口；若在事件循环线程执行，长时间识图会使探活排队。
7. 对话、文本视觉模型、尺寸视觉模型、四路检测是四组配置。只注入 `MODEL_*` 时，工具仍会调用视觉模型和算力服务，对话摘要则跳过。
8. 未注入算力地址时，检测请求发往容器内 `127.0.0.1:8100`，识图失败。
9. 尺寸视觉模型不会自动继承 `VLM_API_BASE_URL`。未单独设置 `DIMENSION_VLM_API_BASE_URL` 时使用 `default.yaml` 中的地址。
10. 镜像内没有 GPU 权重，也没有算力进程。外部检测服务或模型代理不可达时，本进程无法降级到本地推理。
11. `file_id` 存在容器可写层。没有外部卷时，重启、缩容或换实例后不能继续用旧 `file_id`。
12. 许可校验当前关闭。镜像里的 `license.yaml` 和公钥不会阻止识图，也不提供许可能力。
13. `pipeline_all` 中的 Redis、数据库、审核、评测代码在镜像内，但启动命令不运行它们。不要按整栈端口（8068、8070、8080 网关等）理解本容器。本容器只有智能体一个端口。
14. 未注入观测探针环境变量（见第 15 节）时，AgentArts 观测看板统计不到请求次数、Token 与调用链。

## 14. 本仓库没有写明、不能从镜像推断的事项

- AgentArts 收到 `HealthyBusy` 后的调度和重启策略。
- `agentarts-sdk` 0.1.12 把 `@app.ping` 的字符串写成何种 HTTP 正文，以及入口函数运行在哪个线程。
- 平台注入环境变量的具体清单、密钥托管位置和网络是否允许访问算力与模型地址。
- SWR 仓库地址、运行时副本数、CPU 与内存限额、请求超时。
- 数据目录是否在平台侧另外挂了卷。镜像定义本身没有卷。
- 观测接入生成的 `agent_resource_id`、APM Token 与上报 endpoint 的具体值。

这些事项要对照当前运行时的 `.agentarts_config.yaml` 和 AgentArts 控制台确认，不能从 Dockerfile 推导。

## 15. 观测埋点（LangChain/LangGraph 探针）

依据：[LangChain/LangGraph 接入观测](https://support.huaweicloud.com/ops-agentarts/agentarts_14_0159.html)。

未接探针或只开 Trace 不开 Metric 时，观测看板统计不到请求次数。当前源码已做：

1. Dockerfile 安装 `huaweicloud_opentelemetry_instrumentation_langchain` whl。
2. 启动命令改为 `opentelemetry-instrument python -m drawing_recognize`。
3. `drawing_recognize/__init__.py` 在探针未自动加载时调用官方 `auto_instrument()` 兜底；已由 `opentelemetry-instrument` 加载时跳过，避免重复插桩。
4. `handle_invocation` 把 `session_id` / `user_id` 写入 OTel Baggage。

云上必须注入（值从「观测 > 接入中心 > LangChain/LangGraph」生成，**Trace 与 Metric 都要勾选**）：

```bash
# Trace
agentarts_agentops_otel_agent_apm_enable=true
agent_resource_id=<智能体 ID>
agent_name=<智能体名称>
agentarts_agentops_apm_token=<APM Token>
agentarts_agentops_apm_exporter_endpoint=<APM 上报地址>

# Metric（请求次数依赖这组；缺省时启动摘要为 metrics=off）
agentarts_agentops_otel_agent_aom_enable=true
agentarts_agentops_aom_access_code=<AOM access code>
agentarts_agentops_aom_exporter_endpoint=<AOM 上报地址>
agentarts_agentops_aom_prometheus_id=<Prometheus 实例 ID>
```

可选：`OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true|false` 控制是否上报 LLM 输入/输出正文。

启动日志应恰好一行 `[AgentArts-OTel] ... | trace=on -> ... | metrics=on -> ...`。出现 `is true but ... is missed, service disabled` 表示对应服务凭证缺项。未开 APM/AOM 开关时跳过探针，业务不受影响。
