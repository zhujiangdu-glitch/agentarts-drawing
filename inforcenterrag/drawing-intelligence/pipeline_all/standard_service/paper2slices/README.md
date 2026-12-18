# paper2slices（standard-service 切片库）

**归属**：`standard_service`（非独立进程）。

物理路径：`pipeline_all/standard_service/paper2slices/`。  
兼容：`pipeline_all/paper2slices` → 本目录的 **symlink**。

| 内容 | 用途 |
|------|------|
| `creat_md/` | 标准 PDF 版面切片 / Markdown 生成 |
| `vlm调用demo.py` 等 | 历史 demo |

**谁用**：`standard_service.standards.slice_runner`（`sys.path` 插入本目录后 `from creat_md.*`）。

CLI（需 `PYTHONPATH` 含本目录或经 symlink）：

```bash
cd pipeline_all/standard_service/paper2slices
python -m creat_md.run_slice --help
```
