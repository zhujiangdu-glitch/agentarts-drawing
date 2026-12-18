# CAD 源图纸解析专机 · 对内点检（配置项）

> 对内对齐用，非客户填写。审图栈不内置 CAD，上传 `.dwg`/`.prt` 时外调专机。现场动作见 [DELIVERY_HANDOFF.md](./DELIVERY_HANDOFF.md) §3.2⑦。

| # | 需要什么 | 写哪里 / 回填 | 说明 |
|---|---------|---------------|------|
| 1 | 本现场是否启用 DWG / PRT | 要 / 不要 | 不要可关 `cad_parse_service.enabled` |
| 2 | DWG 专机地址 | `http://IP:端口`（常见 **18761**） | `review-gateway.docker.yaml` → `base_url` |
| 3 | PRT 专机地址 | `http://IP:端口`（常见 **18762**） | 同上 → `prt_base_url` |
| 4 | API 形态 | 默认 `deployed` + `/api/v1` | 与 CAD 侧约定一致即可 |
| 5 | 业务机 → 专机网络 | 通 / 不通 | 防火墙放行上述端口 |
| 6 | 改完后重启 | `gateway` + `gateway-worker` recreate | **不必**重打业务镜像 |
