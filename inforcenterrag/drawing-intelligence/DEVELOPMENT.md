# 在 InforCenterRAG/drawing-intelligence 上开发与测试

本目录是**智能审图产品根**（文档 + `pipeline_all` 可运行源码）。  
**Phase 8**：`pipeline_all/` = apps 根；`apps/` 仅为导航 stub，勿在 stub 下写实现。  
**请使用本机路径**：`~/lmz/code/Langchain/InforCenterRAG/drawing-intelligence`（不要与 `/home/ht/lmz/code/InforCenterRAG` 搞混）。

源码真相与分层：[docs/REPO_AND_SOURCE_OF_TRUTH.md](docs/REPO_AND_SOURCE_OF_TRUTH.md)。

## 1. 工作目录

```bash
cd ~/lmz/code/Langchain/InforCenterRAG/drawing-intelligence
export PYTHONPATH="$PWD/pipeline_all:${PYTHONPATH:-}"
```

## 2. 本机密钥与权重

| 文件/目录 | 说明 |
|-----------|------|
| `pipeline_all/config/shared.local.yaml` | LLM Token（gitignore） |
| `pipeline_all/dimension_service/config/vlm.local.yaml` | dimension VLM（gitignore） |
| 同级 `ai-model-service/model_weights/` | 自研权重（**入库**；勿再放回本仓） |
| `pipeline_all/models_cache/paddlex/` | 应用仓占位；开源 Paddle 缓存在算力仓 |
| `pipeline_all/text_extract_service/assets/` | 文本轨 002/fonts/layout_dec（顶层入口：`text_coord/` symlink） |

Compose 可用 `deploy/.env` 注入 `LLM_API_TOKEN` / `VLM_API_TOKEN`。

## 3. 初始业务数据（已从旧环境同步）

位于 `pipeline_all/drawing_review_service/data/`：

| 内容 | 目录 / 文件 | 约量 |
|------|-------------|------|
| **审核规则** | `rules/*.json` | ~172 条 |
| **规则包** | `rules/_packages.json` | 9 个包（标题栏/明细栏/尺寸符号等） |
| **配置管理（模板）** | `template_config/` | `config.json` + 约 10 套模板 |

`jobs/` / `staging/` 未作为「初始参考」迁入（任务运行时会再生）。  
`standards/` 在磁盘上若已有可用来做标准管理演示（体积大，**默认不进 Git**）。

> Git 提交时：规则 JSON 可入库便于协作；`template_config` 里的 PDF/图较大，提交前请按 `.gitignore` 与团队约定勾选，避免误推大文件。

## 4. 启动服务

### 方式 A — 一键脚本（推荐）

先确保 Redis 在 `127.0.0.1:6379` 监听（本机 `redis-server` 或 Docker Redis 均可；无 `redis-cli` 时启动脚本会用 TCP 探测）。

```bash
cd ~/lmz/code/Langchain/InforCenterRAG/drawing-intelligence
chmod +x scripts/*.sh
./scripts/run_local_stack.sh
# Demo: http://127.0.0.1:8080/
# 量化实验: http://127.0.0.1:8091/
./scripts/stop_local_stack.sh   # 停止
```

日志：`logs/local/*.log`

### 方式 B — 分终端手动

```bash
cd ~/lmz/code/Langchain/InforCenterRAG/drawing-intelligence
export PYTHONPATH="$PWD/pipeline_all"
cd pipeline_all

python -m text_extract_service            # :8070
python -m text_extract_service.workers
python -m dimension_service.serve         # :8068
python -m dimension_service.workers
python -m orientation_service.serve       # :8069 方向校正（依赖 dimension layout）
python -m audit_model_service             # :8071 模型审核
python -m audit_engine_service            # :8075 代码审核（结构化规则）
python -m config_schema_service           # :8072
python -m standard_service                # :8073
python -m drawing_review_service.cli serve --host 0.0.0.0 --port 8080
python -m drawing_review_service.cli worker
python -m eval_console_service                # :8091 量化实验控制台
```

健康检查：

```bash
curl -s http://127.0.0.1:8080/health
curl -s http://127.0.0.1:8091/health
curl -s http://127.0.0.1:8068/health
curl -s http://127.0.0.1:8069/health
curl -s http://127.0.0.1:8070/health
curl -s http://127.0.0.1:8071/health
curl -s http://127.0.0.1:8075/health
curl -s http://127.0.0.1:8072/health
curl -s http://127.0.0.1:8073/health
```

### 方式 C — Docker Compose

```bash
cd deploy
cp -n .env.example .env   # 填 Token
docker compose up -d
```

## 5. Git（你用扩展提交即可）

目标分支：`2026/dev/RAG-9.7`。提交前确认 **不要** 勾选：

- `*.local.yaml`、`.env`
- `models_cache/paddlex/`、`models_cache/home/`（开源缓存）
- `dimension_service/weights/*.pt`（历史归档）
- `data/jobs`、`data/staging`、大体量 `data/standards`（除非团队明确要入库）

**应入库（算力仓）**：`ai-model-service/model_weights/**`。应用仓不再放权重。
