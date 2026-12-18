"""``python -m drawing_recognize`` 启动识图页与接口。"""

from __future__ import annotations

import os

import uvicorn

import drawing_recognize.config  # 启动前加载模型环境变量
from drawing_recognize.app import app


def main() -> None:
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("AGENT_RUN_PORT") or os.getenv("PORT") or "8080")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
