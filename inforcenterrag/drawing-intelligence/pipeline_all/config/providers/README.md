# LLM / VLM 提供商预设

任意 **OpenAI 兼容** Chat Completions 网关均可接入：改 `api_base_url` + `model_name` + Token。

## 文本轨：解析与审核拆开

| 配置块 | 用途 | 典型服务 |
|--------|------|----------|
| **`llm`** | 文本审核（纯语义 JSON） | audit-model |
| **`vlm`** | 解析 / 打标 / 视觉审核（多模态） | text-extract、audit 视觉轨 |

两者 `model_name` **可以不同**。例如审核用快模型、解析试更强模型：

```yaml
_include:
  - providers/autodl.yaml

llm:
  api_tokens:
    - id: autodl-1
      token: "Bearer sk-你的密钥"
  model_name: qwen3-vl-plus      # 审核：偏快

vlm:
  api_token: "Bearer sk-你的密钥"
  model_name: qwen3.6-plus       # 解析：可另选
```

**只认 `shared.local.yaml` 顶层的 `_include` / `llm` / `vlm`。**  
不要在 shared.local 里堆 `provider_secrets`（易与生效配置混淆）。跨平台囤密钥请用可选的 `provider_secrets.local.yaml`（运行时不读）。

## 切换方式（推荐）

编辑 `pipeline_all/config/shared.local.yaml`（gitignore）：

```yaml
_include:
  - providers/autodl.yaml   # 或 hoteamsoft.yaml / seetacloud.yaml

llm:
  api_tokens:
    - id: autodl-1
      token: "Bearer sk-你的密钥"
  model_name: qwen3-vl-plus

vlm:
  api_token: "Bearer sk-你的密钥"
  model_name: qwen3-vl-plus
```

私域 SeetaCloud 示例（Token 可用 `EMPTY`）：

```yaml
_include:
  - providers/seetacloud.yaml

llm:
  api_tokens:
    - id: seetacloud-1
      token: EMPTY
  model_name: Qwen3.8-27B

vlm:
  api_token: EMPTY
  model_name: Qwen3.8-27B
```

深度合并顺序：`shared.yaml` → `shared.local.yaml`（及其 `_include` 的 provider）→ 各服务专有 yaml。

## 环境变量（优先级高于 YAML）

| 变量 | 说明 |
|------|------|
| `LLM_API_BASE_URL` / `VLM_API_BASE_URL` | 端点根（含或不含 `/v1` 均可） |
| `LLM_MODEL_NAME` / `VLM_MODEL_NAME` | 模型名 |
| `LLM_PROVIDER` / `VLM_PROVIDER` | 仅日志标签 |
| `LLM_TIMEOUT_SEC` / `VLM_TIMEOUT_SEC` | 超时秒 |
| `LLM_API_TOKEN` / `VLM_API_TOKEN` | 密钥 |

Compose：写在 `deploy/.env`。

## 自建提供商

复制本目录任一 yaml，改名后 `_include: providers/你的.yaml` 即可。

## 现成预设

| 文件 | 说明 |
|------|------|
| [hoteamsoft.yaml](hoteamsoft.yaml) | 内网 `ai.hoteamsoft.com:8801` · `Qwen3.6-35B-A3B` |
| [autodl.yaml](autodl.yaml) | AutoDL `https://www.autodl.art/api/v1` · 默认 `qwen3-vl-plus` |
| [seetacloud.yaml](seetacloud.yaml) | 私域 vLLM（SeetaCloud） |
| [selfpc-qwen35-122b.yaml](selfpc-qwen35-122b.yaml) | 自部署 `222.173.29.146:18000` · `qwen3.5-122b-a10b` |
