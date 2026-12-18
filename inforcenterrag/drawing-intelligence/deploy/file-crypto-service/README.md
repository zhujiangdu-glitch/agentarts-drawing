# file-crypto-service（审图旁路文件解密）

独立 HTTP 服务：检测/解密 EST·CDG（以 **900** 为主）。  
**不进**审图业务 Docker 镜像；gateway 通过配置开关按需调用。

## 推荐运行时（无需 Java）

现场已验证厂商 CLI `filelock900_test` 可拉密钥/解密后，本服务用 **Python3（仅标准库）** 包装同一 CLI，对外仍提供原 HTTP 接口。

| 模式 | 说明 |
|------|------|
| `mock` | 无 CLI 时链路自测 |
| `cli` / `native` | 调用 `filelock900_test`（`-i` / `-f` / `-d`） |

> 旧 Java+JNA 方案仍可用：`FILE_CRYPTO_RUNTIME=java ./scripts/run.sh`（需 JRE + jar）。

## 默认端口

**18074**（见 `deploy/端口登记表.md`）。

## 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | 存活 |
| GET | `/v1/ready` | 密钥是否就绪 |
| POST | `/v1/init` | 拉密钥（等同 CLI `-i`） |
| POST | `/v1/inspect` | 是否密文（`path=` form，等同 `-f`）。响应 `path` 回传请求值，解析后的绝对路径在 `resolved_path` |
| POST | `/v1/decrypt` | JSON：`path` + `output_path`；复制后再 `-d`。响应 `output_path` 回传请求值（容器可见），`resolved_output_path` 为宿主机真实路径 |


## 本机 mock

```bash
FILE_CRYPTO_MODE=mock ./scripts/run.sh
./scripts/smoke_mock.sh
```

## 现场 CLI（推荐）

1. 安装/放置 `libfilelock900.so`、lic、`filelock900_test`（`chmod +x`）  
2. 先用 CLI 点检（与包装服务同一 URL/IP）：
   ```bash
   ./filelock900_test -i --url http://中间件:8081/sec-server/s/rs/uni --ip 本机注册IP
   ./filelock900_test -f /path/密文
   ./filelock900_test -d /path/密文副本
   ```
3. 复制配置并启动：
   ```bash
   cp conf/application-local.env.example conf/application-local.env
   # 编辑 FILE_CRYPTO_CLI / SEC_URL / CLIENT_IP / LIB_DIR
   FILE_CRYPTO_MODE=cli ./scripts/run.sh
   curl -sf http://127.0.0.1:18074/v1/ready
   ```

## 打包

```bash
cd drawing-intelligence/deploy
OUT_DIR=/tmp/drawing-release bash scripts/pack_file_crypto_runtime.sh
# → drawing-migrate-file-crypto-runtime.tar.gz（含 python/ + scripts/ + conf/）
# 不含：so / lic / filelock900_test
```

## 与 gateway

`review-gateway.docker.yaml` → `parse.file_crypto.enabled`（默认 `false`）。  
开启后：`FILE_CRYPTO_SERVICE_URL=http://host.docker.internal:18074`，且 staging 与本服务共享宿主机路径。
