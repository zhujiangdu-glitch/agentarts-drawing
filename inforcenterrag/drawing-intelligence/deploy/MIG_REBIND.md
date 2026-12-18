# MIG 切片重建后：重绑算力容器

现场路径：`/data/drawing-review-package/ai-model-service/deploy`  
正式绑定请用 **MIG UUID**（`nvidia.com/gpu=MIG-xxxx`），不要用整卡 / `gpus: all`。

---

## 0. 查看新 UUID

```bash
nvidia-smi -L
# 记下 MIG-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
```

---

## 1. 刷 CDI（切/删 MIG 后必做）

```bash
sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
```

不刷则常见报错：`unresolvable CDI devices nvidia.com/gpu=MIG-...`

---

## 2. 改 compose.yml

```bash
cd /data/drawing-review-package/ai-model-service/deploy
vim compose.yml
```

把 `devices` 改成新 UUID，例如：

```yaml
devices:
  - nvidia.com/gpu=MIG-8eec106d-efe5-5bd3-ac4a-529763669cb9
  # 从附录 F / nvidia-smi -L 领片后填写，禁止整卡引用
```

> 正式环境用 **MIG UUID**。短名 `0:0` 写法见文末附录实验。

---

## 3. 重启容器

```bash
cd /data/drawing-review-package/ai-model-service/deploy
docker compose up -d --force-recreate --no-build --pull never
```

核对：

```bash
# 端口按现场 compose 映射（例：18100→8100）
curl -sf http://127.0.0.1:18100/health
docker compose exec ai-model-service nvidia-smi -L
```

---

## 附录：试 CDI 短名 `0:0`（实验）

短写法 `失败`。

先确认 CDI 有该名：

```bash
grep -E 'name:|MIG-' /etc/cdi/nvidia.yaml | head -40
```

再用**短写法**：

```yaml
devices:
  - "nvidia.com/gpu=0:0"
```

然后执行上面的第 3 步。当前重启失败，无法识别短写法。