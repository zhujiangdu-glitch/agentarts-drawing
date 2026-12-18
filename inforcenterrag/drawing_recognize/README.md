# drawing_recognize

智能识图智能体，按华为云智果（AgentArts）高代码运行时接入。

- `agent.py`：LangGraph `StateGraph`。有图纸时调用两个 LangChain Tool，再由 `ChatOpenAI` 概括。
- `app.py`：`GET /ping`、`POST /invocations`，以及上传 `POST /invocations/files`、识图 `POST /invocations/recognize`。安装 `agentarts-sdk` 后改为 `AgentArtsRuntimeApp`，后两个接口注册为 `/files` 和 `/recognize`。
- 识图页仍可用，绘图区和文本四块走同一套 Tool。
- 模型地址和密钥都在环境变量里，本地使用 `drawing_recognize/.env`。

## 本地启动

在仓库根目录执行：

```bash
python -m drawing_recognize
```

- 识图页：`http://127.0.0.1:8080/`
- 健康检查：`GET /ping`，空闲返回 `{"status":"Healthy"}`
- 上传图纸：`POST /invocations/files`。JSON 正文为 `filename` 和 `file_base64`，成功返回 `file_id`。本地也可以用 multipart 字段 `file`
- 按文件识图：`POST /invocations/recognize`。正文为 `file_id`，可选 `message`（或 `prompt`）和 `page`。返回 `response`、`status`、`drawing`、`text`
- 原平台入口仍可用：`POST /invocations`，正文使用 `message` 或 `prompt`，带容器内路径时增加 `file_path` 和 `page`

模型地址和密钥只放在 `drawing_recognize/.env`。密钥只写本身。对话、VLM 和四路检测都会带上各自的密钥。`*_ACCESS=direct` 时请求头是 `Authorization: Bearer <密钥>`。对话地址已经以 `/v1` 或 `/v2` 结尾时保持不变，否则补 `/v1`，再拼 `/chat/completions`。VLM 直接在配置的地址后拼 `/chat/completions`。`proxy` 时地址写成模型代理的完整调用地址，请求头名称用对应的 `*_API_KEY_HEADER`，值不加 `Bearer`。四路检测各自使用 `DRAWING_*_URL`。未配置 `MODEL_API_KEY` 或 `MODEL_URL` 时，工具仍会执行，响应里不会调用对话模型。

## 发布

镜像定义在仓库根目录的 `Dockerfile`。里面包含 `drawing_recognize` 和 `drawing-intelligence/pipeline_all`，不包含 GPU 权重，也不包含 `.env`。

在 **Ubuntu 22.04 ARM64**、已安装 Docker 和 `agentarts-sdk` 的机器上，于仓库根目录执行：

```bash
pip install agentarts-sdk
agentarts configure --entrypoint drawing_recognize.app:app
agentarts launch
```

`agentarts launch` 会按根目录 `Dockerfile` 构建 ARM64 镜像，推到华为云 SWR，并部署到 AgentArts 运行时。区域使用西南-贵阳一（`cn-southwest-2`）。

上传和识图是自定义路径。部署使用的 `.agentarts_config.yaml` 需要把运行时路由设为前缀匹配，否则网关只放行 `/invocations`：

```yaml
runtime:
  invoke_config:
    url_match_type: PREFIX_MATCH
```

云上调用地址分别为 `POST /runtimes/{运行时名称}/invocations/files` 和 `POST /runtimes/{运行时名称}/invocations/recognize`。

运行时注入 `drawing_recognize/.env` 里的地址和密钥，不要把 `.env` 打进镜像。公网模型 `*_ACCESS=direct`，私网模型代理 `*_ACCESS=proxy`，并把对应 URL 写成代理上的完整调用地址。

## 观测埋点（请求次数 / Token / 调用链）

按 [LangChain/LangGraph 接入观测](https://support.huaweicloud.com/ops-agentarts/agentarts_14_0159.html) 接入华为云探针后，才能在 AgentArts「观测」里统计请求次数等指标。

1. 在 AgentArts「观测与优化 > 观测 > 接入中心」选择 LangChain/LangGraph，**Trace 与 Metric 都勾选**，生成 APP Key。
2. 将平台给出的环境变量注入运行时（不要写进镜像）：

```bash
# Trace（调用链）——缺一不可，否则启动摘要里 trace 会异常
export agentarts_agentops_otel_agent_apm_enable=true
export agent_resource_id="<your-agent-id>"
export agent_name="<your-agent-name>"
export agentarts_agentops_apm_token="<apm-token>"
export agentarts_agentops_apm_exporter_endpoint="<apm-endpoint>"

# Metric（请求次数等）——未配时启动摘要为 metrics=off，看板统计不到请求次数
export agentarts_agentops_otel_agent_aom_enable=true
export agentarts_agentops_aom_access_code="<aom-access-code>"
export agentarts_agentops_aom_exporter_endpoint="<aom-endpoint>"
export agentarts_agentops_aom_prometheus_id="<prom-id>"

# 可选：是否上报 LLM 输入/输出正文
export OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true
```

3. 镜像已安装探针，并以 `opentelemetry-instrument python -m drawing_recognize` 启动。
4. 调用时可在请求体或平台 context 中带 `session_id` / `user_id`，会写入 OTel Baggage，便于会话与用户分析。
5. 启动日志应恰好一行 `[AgentArts-OTel] ... | trace=on -> ... | metrics=on -> ...`。若出现 `is true but ... is missed, service disabled`，说明对应 Trace/Metric 凭证缺项。
