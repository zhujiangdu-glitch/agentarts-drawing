"""命令行入口。

支持单张图片与批量目录两种运行模式；参数可通过 CLI 或配置文件 ``run`` 段指定。
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

# 须在 import dimension_service 之前执行：直接 python cli.py 时 cwd 会遮蔽包根目录。
_PKG_ROOT = Path(__file__).resolve().parent.parent
_PKG_ROOT_STR = str(_PKG_ROOT)
if _PKG_ROOT_STR not in sys.path:
    sys.path.insert(0, _PKG_ROOT_STR)

from dimension_service.config import load_config
from dimension_service.pipeline import DimensionExtractionPipeline
from dimension_service.utils.logging_setup import setup_logging_from_config

_DEFAULT_CONFIG = Path(__file__).resolve().parent / "config" / "default.yaml"


def main(argv: list[str] | None = None) -> int:
    """CLI 主函数：解析参数、加载配置并执行 Pipeline。

    运行模式：
        - 单张：``--image`` + ``--out-dir``，或配置 ``run.image_path`` / ``run.out_dir``。
        - 批量：``--image-dir`` + ``--out-dir``，或配置 ``run.image_dir`` / ``run.out_dir``
          （未传 ``--image`` 时生效）。

    Args:
        argv: 命令行参数列表；为 None 时使用 ``sys.argv[1:]``。

    Returns:
        进程退出码：0 表示成功，1 表示参数不足或配置缺失。
    """
    parser = argparse.ArgumentParser(description="工程图纸尺寸识别服务")
    parser.add_argument(
        "--config",
        type=str,
        default=str(_DEFAULT_CONFIG),
        help="配置文件路径",
    )
    parser.add_argument("--image", type=str, default=None, help="单张输入图片路径")
    parser.add_argument("--image-dir", type=str, default=None, help="批量输入图片目录")
    parser.add_argument("--out-dir", type=str, default=None, help="输出目录（单张为结果目录，批量为根目录）")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出 INFO 日志")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    log_path = setup_logging_from_config(cfg)
    if not args.verbose:
        for handler in logging.getLogger().handlers:
            if isinstance(handler, logging.StreamHandler) and not isinstance(
                handler, logging.FileHandler
            ):
                handler.setLevel(logging.WARNING)

    logger = logging.getLogger(__name__)
    logger.info("CLI 启动 config=%s log_file=%s", cfg.config_path, log_path)
    pipeline = DimensionExtractionPipeline(cfg)

    image_path = args.image or cfg.run_image_path
    image_dir = args.image_dir or cfg.run_image_dir
    out_dir = args.out_dir or cfg.run_out_dir

    # 批量模式：遍历 image_dir 下所有图片，每张输出到 out_dir/<stem>/
    use_batch = bool(image_dir) and not args.image
    if use_batch:
        if not out_dir:
            print("批量模式请指定 --out-dir，或在配置 run 段中设置 out_dir", file=sys.stderr)
            return 1
        t_all = time.time()
        logger.info("批量模式 image_dir=%s out_dir=%s", image_dir, out_dir)
        for file in sorted(os.listdir(image_dir)):
            if file.lower().endswith((".png", ".jpg", ".jpeg")):
                ip = os.path.join(image_dir, file)
                od = os.path.join(out_dir, Path(file).stem)
                print(f"\n========== {file} ==========")
                logger.info("处理文件: %s -> %s", ip, od)
                result = pipeline.run(ip, od)
                logger.info(
                    "完成 file=%s rows=%d elapsed=%.2fs csv=%s",
                    file,
                    len(result.export_rows),
                    result.elapsed_sec,
                    result.artifact_paths.get("export_csv", ""),
                )
                print(f"导出: {result.artifact_paths.get('export_csv', '')}")
        logger.info("批量完成 total_elapsed=%.2fs", time.time() - t_all)
        print(f"\n批量运行总时间: {time.time() - t_all:.2f} 秒")
        return 0

    if not image_path or not out_dir:
        print(
            "请指定 --image 与 --out-dir（单张），或 --image-dir 与 --out-dir（批量），"
            "或在配置 run 段中设置",
            file=sys.stderr,
        )
        return 1

    print(f"配置: {cfg.config_path}")
    logger.info("单张模式 image=%s out_dir=%s", image_path, out_dir)
    result = pipeline.run(image_path, out_dir)
    logger.info(
        "完成 rows=%d elapsed=%.2fs csv=%s viz=%s",
        len(result.export_rows),
        result.elapsed_sec,
        result.artifact_paths.get("export_csv", ""),
        result.artifact_paths.get("export_viz", ""),
    )
    print(f"CSV: {result.artifact_paths.get('export_csv', '')}")
    print(f"可视化: {result.artifact_paths.get('export_viz', '')}")
    print(f"总耗时: {result.elapsed_sec:.2f} 秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
