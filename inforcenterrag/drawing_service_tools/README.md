# 提供方工具：模型加密、license_store 生成、.so 编译

## 目录

| 文件/目录 | 说明 |
|-----------|------|
| `config.yaml` | 加密配置（MK、模型路径、license_store 输出） |
| `encrypt_weights.py` | 加密 `model.pt` → `model.pt.enc`，更新 registry 与 license_store |
| `generate_signing_keys.py` | 生成 License Server Ed25519 签名密钥对 |
| `build_so.py` | 编译审图服务 `pipeline_shared/model_crypto/*.py` 为 `.so` |
| `model_crypto/` | 模型信封加密 + DEK 主密钥包装 |

## 依赖

```bash
cd drawing_service_tools
pip install -r requirements.txt
```

## 使用顺序（开发阶段）

### 1. 生成签名密钥（首次）

```bash
python generate_signing_keys.py
```

输出到 `../license_server/keys/`。

### 2. 加密模型权重

确保 `../ai-model-service/model_weights/` 下存在明文 `model.pt`。

```bash
python encrypt_weights.py
```

将完成：

- 生成 `model.pt.enc`
- 更新 `ai-model-service/model_weights/registry.yaml`（path 改为 `.enc`，写入 sha256）
- 更新 `license_server/data/license_store.json`（`dek_wrapped`，MK 加密）
- 按配置删除明文 `.pt`

开发账号（写入 license_store）：`demo-customer` / `demo-customer-pass`

### 3. 编译核心模块为 .so（可选）

在**与部署相同的 Python 版本**下执行：

```bash
python build_so.py
```

产物写入 `drawing-intelligence/pipeline_all/pipeline_shared/model_crypto/*.so`。

## 主密钥（MK）

开发阶段 MK 写在 `config.yaml` 与 `license_server/config.yaml`，两者必须一致。

`license_store.json` 中只存 `dek_wrapped`（MK 加密后的 DEK），不存明文 DEK。

## 注意

- 本工具包**不进入**审图服务运行时，仅提供方发布流程使用。
- 加密逻辑与审图侧 `pipeline_shared/model_crypto` 信封格式一致（`MDLENC01`）。
