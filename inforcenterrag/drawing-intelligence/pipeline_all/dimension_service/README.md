# 尺寸识别服务（标注信息提取）

工程图纸尺寸/特殊标注提取服务（`dimension_service` Python 包）。

> **在 drawing-intelligence 中的位置**：本目录即为正式包（原 `dimension_service_latest`）。  
> Gateway 通过 `drawing_review_service.parse.dimension_client` HTTP 调用本服务（默认 **:8068**）。  
> 归档备查：`dimension_service_legacy/`、`dimension_service_new/`（勿再 import）。

> **详细说明文档**：[docs/说明文档.md](docs/说明文档.md)（架构、配置、输出格式、FAQ）  
> **HTTP API 文档**：[docs/API.md](docs/API.md)（接口说明、响应字段，供前端查阅）

## 快速开始（pipeline_all 集成）

```bash
cd /home/ht/lmz/code/Langchain/pipeline_all
export PYTHONPATH=.

# HTTP 服务（推荐）
bash dimension_service/scripts/run_server.sh
# 等价：python -m dimension_service.serve

curl -sS http://127.0.0.1:8068/health
curl -sS http://127.0.0.1:8068/v1/dimension/attribute-types | head
```

配置：`dimension_service/config/default.yaml`（`base_dir` 默认本包目录）。  
自研权重：`pipeline_all/model_weights/registry.yaml`（`layout_rtdetr` / `symbol_dfine`）。  
也可用 `PIPELINE_CONFIG` / `DIMENSION_SERVICE_HOST` / `DIMENSION_SERVICE_PORT` 覆盖。

---

## 安装依赖

推荐使用 conda 环境 **`paddle`**（Python 3.10）。本服务同时使用 **PyTorch**（检测）与 **PaddlePaddle**（OCR）两套深度学习运行时。

#### 深度学习运行时

| 包 | paddle 环境已验证版本 | 用途 |
|----|----------------------|------|
| `torch` | **2.5.1+cu118** | `ultralytics` 底层，RT-DETR / YOLO |
| `torchvision` | **0.20.1+cu118** | `ultralytics` 配套 |
| `paddlepaddle-gpu` | **3.2.1** | `paddleocr` 底层，OCR 推理 |

CUDA 11.8 安装示例（请按本机 CUDA 版本调整源地址）：

```bash
conda activate paddle
pip install torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cu118
python -m pip install paddlepaddle-gpu==3.2.1 -i https://www.paddlepaddle.org.cn/packages/stable/cu118/
```

#### 其余依赖

```bash
cd /home/ht/lmz/code/Langchain/pipeline_all/dimension_service
pip install -r requirements.txt
```

### 命令行

**推荐**（无需设置 `PYTHONPATH`）：

```bash
python cli.py \
  --image /path/to/drawing.png \
  --out-dir ./output/test \
  -v
```

模块方式（需将上一级目录加入包搜索路径）：

```bash
export PYTHONPATH=..   # 或 cd .. 后执行下方命令
python -m dimension_service.cli \
  --image /path/to/drawing.png \
  --out-dir ./output/test \
  -v
```

### Python API

```python
from dimension_service.config import load_config
from dimension_service.pipeline import DimensionExtractionPipeline

cfg = load_config()  # 默认读取 config/default.yaml
result = DimensionExtractionPipeline(cfg).run("drawing.png", "./output")
print(result.export_rows)
```

### HTTP 服务

**推荐**（自 `pipeline_all`，见上文「快速开始」）：

```bash
export PYTHONPATH=/home/ht/lmz/code/Langchain/pipeline_all
python -m dimension_service.serve
# 或：bash dimension_service/scripts/run_server.sh
```

| 端点 | 说明 |
|------|------|
| `GET /health` | 健康检查 |
| `POST /v1/dimension/extract` | 按服务器本地路径识别（图片或 PDF） |
| `POST /v1/dimension/extract/upload` | 上传图片或 PDF 识别 |

上传接口在 `save_artifacts=true` 时将产物写入 `output/<uuid>/`（见 [docs/API.md](docs/API.md)）。

**前端测试页**：`前端测试/`（`python serve.py`，默认端口 8765），支持图纸缩放、检测框联动、尺寸属性展示。

## 目录结构

```
dimension_service/          # ← 运行目录（cd 到这里）
├── config/                 # default.yaml、dimension_attribute_pool.yaml
├── weights/                # 已废弃（见 README；权重在 ../model_weights/）
├── modules/                # layout / symbol / ocr / vlm / dimension_classify / result_export
├── pipeline/               # 全流程编排
├── api/                    # FastAPI
├── 前端测试/               # 上传测试页（静态）
├── output/                 # HTTP 上传默认识别产物（按 uuid 分子目录）
├── logs/                   # dimension_service.log
├── docs/                   # 说明文档
├── requirements.txt
├── cli.py
└── schemas.py
```

## 配置

- 默认：`config/default.yaml`
- 覆盖：`export PIPELINE_CONFIG=config/default.yaml` 或其它绝对路径
- VLM Token：`export VLM_API_TOKEN=Bearer ...`
- 尺寸属性池：`config/dimension_attribute_pool.yaml`（导出前分类，默认过滤 `unclassified`）
