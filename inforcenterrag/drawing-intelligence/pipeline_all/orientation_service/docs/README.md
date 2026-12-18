# 图纸方向校正服务（orientation-service）

独立 HTTP 服务（默认 **:8069**），负责工程图纸方向检测与校正。可嵌入 review-gateway 流水线，也可作为**独立微服务**被任意上游 HTTP 调用。

## 两种集成模式

| 模式 | 端点 | 适用场景 |
|------|------|----------|
| **共享盘 / 同机编排** | `POST /v1/orientation/correct` | gateway 与 orientation 共享 `data/jobs/`；JSON 传**服务端绝对路径** |
| **独立解耦** | `POST /v1/orientation/correct/upload` | 跨机、无 NFS；**multipart 上传**图像，HTTP 下载校正结果 |

```
独立集成:
  客户端 --multipart--> orientation-service
              |--(layout upload)--> dimension-service
              +--> GET /artifacts/{work_id}/upright

同机编排 (gateway):
  gateway --JSON path--> orientation-service --JSON path--> dimension layout
              +--> 校正图写回 job 目录 --> text/dimension 继续 path 解析
```

## ID 说明：`work_id` vs 编排里的 `job_id`

三者**不是同一个东西**，分属不同服务、不同用途：

| 名称 | 所属 | 含义 | 谁生成 |
|------|------|------|--------|
| **`job_id`**（审图任务） | review-gateway | 一次审图任务的全局 ID；目录 `drawing_review_service/data/jobs/{job_id}/` | gateway 创建 `ReviewJob` 时 `uuid4().hex` |
| **`task_id`**（下游子任务） | dimension / text-extract | 各服务 `/v1/jobs` 的异步任务 ID；gateway 提交时**传入同一个 `job_id`** 作为 `task_id`，便于日志关联 | 默认 = gateway 的 `job_id`；未传则各服务自行 uuid |
| **`work_id`** | orientation-service | **仅本服务**一次校正请求的工件 ID；upload 时用于 `GET /artifacts/{work_id}/...` 下载 | upload：`uuid4().hex`；path：多为 `output_dir` 目录名 |

关系示意（gateway 同机 path 模式，**同一张图纸**）：

```
review-gateway job_id = "abc123..."
    ├─ orientation   work_id ≈ "orientation"（输出在 .../parse/orientation/，与审图 job_id 无强制一致）
    ├─ text-extract    task_id = "abc123..."（与审图 job_id 相同）
    └─ dimension       task_id = "abc123..."（与审图 job_id 相同）
```

要点：

- **`work_id` ≠ 审图 `job_id`**：orientation 内部标识，主要用于 upload 模式的 artifact 下载 URL。
- **dimension 与 text 的 `task_id` 字符串相同**：gateway 在双轨解析时把**同一个** `job.job_id` 传给两服务，方便日志/排查；但任务记录分别在 dimension Redis 与 text-extract Redis，**不是同一条队列记录**。
- **orientation 目前不传、也不复用审图 `job_id`**；path 模式下校正产物直接写在 gateway 的 `parse/orientation/` 下，不依赖 `work_id` 做编排。

## 算法

1. 版面检测（dimension `layout/detect` 或 `layout/detect/upload`）
2. **table / note** 面积 top-5 → PP-LCNet_x1_0_doc_ori 逐块分类
3. 按预测方向计票；并列：**上 > 左 > 下 > 右**
4. 无 table/note → 0°；写出 `page_upright.png`

### 角度字段语义

| 字段 | 含义 |
|------|------|
| `detected_rotation_deg` | 输入图相对「正向可读」的**顺时针**偏转，取值 `0 / 90 / 180 / 270`。例如 `90` 表示图纸的「上」现在指向图像右侧（文字需逆时针 90° 才可读）。 |
| `correction_rotation_deg` | 与 `detected_rotation_deg` 相同；表示为校正回正向所施加的旋转量（非 0 时会生成校正图）。 |
| `correction_applied` | 是否实际写盘/提供校正图；`detected_rotation_deg=0` 时为 `false`。 |
| `detected_dir` | 中文方位：`上 / 右 / 下 / 左`，与 `detected_rotation_deg` 一一对应（0°→上，90°→右，180°→下，270°→左）。 |

> 校正规则：对 `detected_rotation_deg=90` 的图做 PIL 逆旋转（等价于逆时针 90° / 顺时针 270°），得到正向图。与离线评测 `eval_vote_ori.py` 一致。

## 启动

### 本机一键（推荐）

```bash
cd drawing-intelligence
./scripts/run_local_stack.sh
curl -s http://127.0.0.1:8069/health
```

### 日志

| 文件 | 内容 |
|------|------|
| `orientation_service/logs/orientation_service.log` | 业务日志（投票、layout 调用、模型加载、API 摘要） |
| `logs/local/orientation.log` | 一键脚本下 uvicorn stdout（含 HTTP 访问） |

配置见 `config/orientation-service.yaml` 的 `logging` 段；环境变量 `ORIENTATION_SERVICE_LOG_DIR` 可覆盖目录。

停止：`./scripts/stop_local_stack.sh`

### 单独启动

```bash
cd pipeline_all
export PIPELINE_CONFIG=config/orientation-service.yaml
python -m orientation_service.serve
# 或 ./orientation_service/scripts/run_server.sh
```

依赖 dimension-service（8068）已启动。Docker Compose 见 `deploy/compose.yml` 的 `orientation` 服务。

健康检查：`GET /health`

---

## API

外部集成请参阅 **[API.md](./API.md)**（端点、字段、错误码、调用示例）。

---

## Gateway 集成

`config/review-gateway.yaml`：

```yaml
parse:
  orientation_service:
    enabled: true
    base_url: http://127.0.0.1:8069
    timeout_sec: 180
    call_mode: path    # 同机共享盘；跨机无共享盘改为 upload（需另存校正图到本地）
```

| 行为 | 说明 |
|------|------|
| `call_mode: path` | gateway 传 job 目录路径（默认） |
| `call_mode: upload` | gateway multipart 上传；服务返回 `artifact_urls`，gateway **自动下载**校正图到 job 目录 |
| 失败 | fail-open，用原图继续 |

> **注意**：gateway 全链路（text + dimension）仍依赖共享盘 path。若 gateway 与 orientation 分机且 `call_mode: upload`，需额外设计「校正图拉回 gateway」或统一对象存储——当前 upload 模式主要面向**独立方向判定 API** 消费者。

---

## 配置

| 键 | 说明 |
|----|------|
| `storage.base_dir` | 上传任务根目录 |
| `layout_service.mode` | `path` / `upload` — path 模式调 layout JSON；upload 模式调 layout multipart |
| `server.public_base_url` | 响应中 `artifact_urls` 前缀 |

跨机部署示例：

```yaml
layout_service:
  base_url: http://dimension-host:8068
  mode: upload
```

---

## 测试

```bash
cd pipeline_all
python -m pytest orientation_service/tests/ -q
python -m pytest drawing_review_service/tests/test_page_orientation.py -q
```
