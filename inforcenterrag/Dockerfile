# 识图智能体镜像。构建上下文是仓库根目录。
# AgentArts 运行时只接受 ARM64 镜像，请在 Ubuntu 22.04 ARM64 上构建。
#
#   docker build -t drawing-recognize:agentarts .
#   agentarts configure --entrypoint drawing_recognize.app:app
#   agentarts launch

FROM python:3.11-slim-bookworm

WORKDIR /app

ARG PIP_INDEX_URL=https://repo.huaweicloud.com/repository/pypi/simple

RUN sed -i \
      -e 's|deb.debian.org|mirrors.huaweicloud.com|g' \
      -e 's|security.debian.org|mirrors.huaweicloud.com|g' \
      /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
      libgl1 \
      libglib2.0-0 \
      libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY drawing_recognize/requirements.txt /tmp/drawing_recognize-requirements.txt
COPY drawing-intelligence/pipeline_all/requirements.txt /tmp/pipeline-requirements.txt

# AgentArts LangChain/LangGraph 观测探针（西南-贵阳一）。
# 文档：https://support.huaweicloud.com/ops-agentarts/agentarts_14_0159.html
ARG AGENTARTS_OTEL_WHL_URL=https://obs-apm2-cn-southwest-2.obs.cn-southwest-2.myhuaweicloud.com/PYTHON/version.26.11.30/huaweicloud_opentelemetry_instrumentation_langchain-1.0.1-py3-none-any.whl

RUN pip config set global.index-url "${PIP_INDEX_URL}" \
    && pip install --upgrade pip \
    && pip install -r /tmp/drawing_recognize-requirements.txt \
    && pip install -r /tmp/pipeline-requirements.txt \
    && pip install "${AGENTARTS_OTEL_WHL_URL}" --force-reinstall

COPY drawing_recognize /app/drawing_recognize
COPY drawing-intelligence/pipeline_all /app/drawing-intelligence/pipeline_all

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

EXPOSE 8080

# 官方推荐：用 opentelemetry-instrument 自动加载探针。
# 进程内仅在未自动加载时调用 huawei_langchain.auto_instrument() 兜底。
CMD ["opentelemetry-instrument", "python", "-m", "drawing_recognize"]
