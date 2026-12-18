# 图纸方向校正集成说明

## 定位

orientation-service 是**可独立部署**的方向判定微服务，不仅服务于 review-gateway 同机编排，也支持任意 HTTP 客户端通过 **upload + 下载** 集成。

## 架构

```mermaid
flowchart TB
  subgraph same_host [同机编排 - gateway]
    GW[review-gateway]
    GW -->|JSON path| ORI1[orientation :8069]
    ORI1 -->|JSON path| LAY1[dimension layout]
    ORI1 --> JOB[data/jobs/...]
    GW --> TXT[text-extract]
    GW --> DIM[dimension]
    JOB --> TXT
    JOB --> DIM
  end

  subgraph standalone [独立集成 - 任意客户端]
    CLI[外部服务 / 脚本]
    CLI -->|multipart upload| ORI2[orientation :8069]
    ORI2 -->|layout upload| LAY2[dimension layout]
    CLI -->|GET artifact| ORI2
  end
```

## 两种调用契约

### A. 共享盘 JSON（`POST /v1/orientation/correct`）

- 传 `image_path` + 可选 `output_dir`
- 要求调用方与服务端共享文件系统
- **review-gateway 默认**（`call_mode: path`）

### B. HTTP 上传（`POST /v1/orientation/correct/upload`）

- multipart 传图，无需共享盘
- 返回 `work_id` + `artifact_urls`
- layout 内部走 `layout/detect/upload`，orientation 与 dimension 可分机
- 适合第三方系统、Serverless、跨 VPC 集成

## Gateway 与独立模式边界

| 场景 | 推荐 |
|------|------|
| gateway + text + dimension 同机 | `call_mode: path` |
| 仅要方向角 / 校正图，自行下游 | upload API |
| gateway 与 orientation 分机 | 需共享存储或对象存储中间层；**不宜**单独 `call_mode: upload` 而不拉回校正图 |

## 已确认策略

| 项 | 决策 |
|----|------|
| 失败策略 | fail-open（gateway） |
| 默认开关 | `enabled: true` |
| layout 跨机 | `layout_service.mode: upload` |
| 字段命名 | `detected_rotation_deg` / `correction_rotation_deg` |
| PDF 多页 | 按页独立校正 |

详见 [orientation_service/README.md](../orientation_service/README.md)。**外部集成 API 文档**：[orientation_service/docs/API.md](../orientation_service/docs/API.md)。
