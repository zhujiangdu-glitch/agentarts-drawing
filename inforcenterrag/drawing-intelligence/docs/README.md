# 文档索引

## 必读（整理 / Git）

| 文档 | 说明 |
|------|------|
| [仓库与源码真相](REPO_AND_SOURCE_OF_TRUTH.md) | `drawing-intelligence` vs `pipeline_all`、进 Git 清单 |
| [IMPLEMENTATION_PLAN](IMPLEMENTATION_PLAN.md) | 阶段进度（含 hardened） |

## 架构

| 文档 | 说明 |
|------|------|
| [服务边界与-gateway-职责](architecture/服务边界与-gateway-职责.md) | 各服务职责、gateway 包含/不包含 |
| [消费链路与任务状态机](architecture/消费链路与任务状态机.md) | Job 生命周期、解析/审核编排 |
| [审核双路径与audit-engine](architecture/审核双路径与audit-engine.md) | 模型审/代码审分流、报告字段、schema 同步 |

## 数据

| 文档 | 说明 |
|------|------|
| [目录与存储规范](data/目录与存储规范.md) | `data/` 下 jobs、rules、standards 等 |
| [核心数据结构](data/核心数据结构.md) | UnifiedDrawingModel、Rule、AuditResult |

## 工程

| 文档 | 说明 |
|------|------|
| [配置参数说明](engineering/配置参数说明.md) | 全项目配置项与环境变量 |
| [任务队列与并发](engineering/任务队列与并发.md) | ARQ 进程模型 |
| [Redis与本地部署](engineering/Redis与本地部署.md) | Redis 三种场景 + 启动顺序 |
| [前后端分离与测试部署](engineering/前后端分离与测试部署.md) | 可选 Vite 方案 |
| [review-gateway-api.md](engineering/review-gateway-api.md) | 第三方对接 gateway `/api/*` |
| [账户登录集成说明](engineering/账户登录集成说明.md) | PLM 账号登录、Session、配置与 API |

## CAD / 源图纸解析（pipeline_all 内）

| 文档 | 路径 |
|------|------|
| **CAD 源图纸解析服务接口** | `pipeline_all/drawing_review_service/docs/CAD源图纸解析服务接口.md` |
| DWG 消费说明 | `pipeline_all/drawing_review_service/docs/DWG_PARSE.md` |
| PRT 消费说明 | `pipeline_all/drawing_review_service/docs/PRT_PARSE.md` |

## 评测（仍在 pipeline_all）

| 文档 | 路径 |
|------|------|
| 真值体系 | `pipeline_all/drawing_review_service/docs/eval/真值体系构建说明.md` |
| 实验报告模板 | `pipeline_all/drawing_review_service/docs/eval/实验报告模板.md` |
| 流程图 | `pipeline_all/drawing_review_service/docs/pipeline流程图.mmd` |

## 部署

| 文档 | 说明 |
|------|------|
| [deploy/README.md](../deploy/README.md) | 同机 Compose、资源 limit、健康检查、dimension |
| [MIGRATION_VERIFY](../deploy/MIGRATION_VERIFY.md) | 迁移验收（镜像实验放在整理进 Git 之后） |
