# drawing-intelligence 业务镜像（gateway + 下游），不含 GPU 推理栈
# 构建上下文：产品根（含 pipeline_all/ 与 deploy/）
#   cd drawing-intelligence/deploy && docker compose build
#
# GPU 推理在独立的 ai-model-service（:8100）

ARG BASE_IMAGE=python:3.11-slim-bookworm
FROM ${BASE_IMAGE}

WORKDIR /app/pipeline_all

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

# libgl/gomp：OpenCV 后处理；unixodbc：gateway 登录 pyodbc
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
      sed -i 's|http://deb.debian.org|http://mirrors.tuna.tsinghua.edu.cn|g; s|http://security.debian.org|http://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources; \
    fi; \
    if [ -f /etc/apt/sources.list ]; then \
      sed -i 's|http://deb.debian.org|http://mirrors.tuna.tsinghua.edu.cn|g; s|http://security.debian.org|http://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list; \
    fi; \
    apt-get update && apt-get install -y --no-install-recommends \
      libgl1 \
      libglib2.0-0 \
      libgomp1 \
      unixodbc \
      unixodbc-dev \
    && rm -rf /var/lib/apt/lists/*

RUN pip config set global.timeout 600 \
    && pip config set global.retries 10 \
    && pip config set global.index-url "${PIP_INDEX_URL}" \
    && pip config set global.trusted-host "pypi.tuna.tsinghua.edu.cn pypi.org files.pythonhosted.org"

COPY pipeline_all/requirements.txt /tmp/requirements.txt

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r /tmp/requirements.txt

ARG HTLICENSE_INDEX_URL=http://10.0.62.250:8081/simple
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install "htlicense>=0.3.5" \
        -i "${HTLICENSE_INDEX_URL}" \
        --trusted-host 10.0.62.250

COPY pipeline_all/ /app/pipeline_all/
COPY deploy/config/ /app/deploy/config/

ENV PYTHONPATH=/app/pipeline_all
ENV PYTHONUNBUFFERED=1
