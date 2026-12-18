# 标准管理 / 配置管理密文解密：现场替换与验证

> 标准管理、配置管理上传 PDF 与审图共用旁路解密；均由各服务 `parse.file_crypto.enabled` 控制。  
> 配置管理补丁若尚未打进你手头的 app 包，需重新 build/pack 后再 load。

研发机包目录（示例）：`/tmp/drawing-release-app-std-crypto-1009/`（含标准管理）；配置管理需用含 `config_schema` 解密逻辑的更新包。

| 文件 | 说明 |
|------|------|
| `drawing-migrate-app.tar.gz` | 业务镜像（标准/配置上传会判密/解密） |
| `drawing-intelligence-deploy.tar.gz` | 含 docker yaml 片段；**不要整包覆盖现场 deploy** |

只换 **app 镜像 + yaml 开关**，不算力、不换 DEK。

---

## 1. 拷到现场并 load 镜像

```bash
cd /data/drawing-review-package/product/deploy
gunzip -c /path/to/drawing-migrate-app.tar.gz | docker load
docker images drawing-intelligence/app:latest
```

---

## 2. 打开解密开关（相关服务都要 true）

| 模块 | yaml |
|------|------|
| 审图上传 | `deploy/config/review-gateway.docker.yaml` |
| 标准管理 | `deploy/config/standard.docker.yaml` |
| 配置管理 | `deploy/config/config-schema.docker.yaml` |

只开一边，对应模块的密文 PDF 仍不会解密。

每份里 `parse.file_crypto` 示例：

```yaml
parse:
  file_crypto:
    enabled: true
    base_url: http://host.docker.internal:18074
    timeout_sec: 120
    keep_ciphertext: true
    plaintext_subdir: plain
```

宿主机 file-crypto 须已在 `:18074` 跑着（与审图密文相同）。

---

## 3. 重建容器

```bash
cd /data/drawing-review-package/product/deploy
docker compose up -d --force-recreate --no-build --pull never \
  standard config-schema gateway gateway-worker
```
---

## 4. 验证

**4.1 容器内确认新代码**

```bash
docker compose exec -T standard python -c "from inspect import getsource; from standard_service.standards.manager import StandardManager; s=getsource(StandardManager.create_from_upload); print('decrypt' if 'maybe_decrypt_staged_file' in s else 'MISSING')"
```

应打印 `decrypt`。

**4.2 明文标准 PDF**  
标准管理上传一份未加密 PDF，应照常切片（与以前一致）。

**4.3 密文标准 PDF**  
上传一份与审图相同加密方式的 PDF：

- 任务应能切片，不应立刻失败
- 工作目录应有明文：  
  `.../drawing_review_service/data/standards/<id>/plain/<文件名>.pdf`  
  密文原件仍在 `<id>/` 下（`keep_ciphertext: true`）

```bash
# 把 <id> 换成刚上传的 standard_id
ls /data/drawing-review-package/product/pipeline_all/drawing_review_service/data/standards/<id>/
ls /data/drawing-review-package/product/pipeline_all/drawing_review_service/data/standards/<id>/plain/ 2>/dev/null || echo "无 plain（可能是明文或未解密）"
```

**4.4 失败时看日志**

```bash
docker compose logs standard --tail 80 | grep -E 'file_crypto|解密|inspect'
```

`enabled=true` 且解密失败会阻断上传（接口报错），不会拿密文去切片。

---

## 回退

两份 yaml 的 `enabled` 改回 `false`，再：

```bash
docker compose up -d --force-recreate standard gateway gateway-worker
```
