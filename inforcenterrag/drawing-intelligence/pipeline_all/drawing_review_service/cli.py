"""命令行入口。"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[1]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.config import load_config
from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.logging.job_context import setup_job_logging_from_config
from drawing_review_service.models.schemas import RuleType
from drawing_review_service.rules.registry import RuleRegistry


def cmd_seed_rules(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    reg = RuleRegistry(cfg.rules_dir)
    samples = [
        {
            "name": "标题栏图号完整性",
            "rule_type": RuleType.TEXT_AREA,
            "target_area_or_class": "title_block",
            "audit_prompt": "检查标题栏是否包含「图号」或等价字段，且 value 不为空/null。缺失则 FAIL。",
        },
        {
            "name": "形位公差基准字母检查",
            "rule_type": RuleType.KNOWN_ANNOTATION,
            "target_area_or_class": "gdt",
            "audit_prompt": "检查形位公差框格：若存在基准列，基准字母应与 row_raw 第三段一致；符号与 feature 名称应匹配（如 // 对应平行度）。明显不匹配则 FAIL。",
        },
    ]
    for s in samples:
        reg.create_rule(**s)
        print(f"已创建规则: {s['name']}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    mgr = JobManager(cfg)
    rule_ids = args.rules
    if not rule_ids:
        rule_ids = [r.rule_id for r in mgr.registry.list_rules(enabled_only=True)]
    if not rule_ids:
        print("无可用规则，请先运行 seed-rules", file=sys.stderr)
        return 1
    jobs = mgr.create_and_run(
        args.image, rule_ids, pages_spec=getattr(args, "pages", None), task_name=getattr(args, "task_name", "") or ""
    )
    if len(jobs) == 1:
        print(json.dumps(jobs[0].to_dict(), ensure_ascii=False, indent=2))
        return 0 if jobs[0].status.value == "DONE" else 1
    print(json.dumps([j.to_dict() for j in jobs], ensure_ascii=False, indent=2))
    return 0 if all(j.status.value == "DONE" for j in jobs) else 1


def cmd_serve(args: argparse.Namespace) -> int:
    import os

    import uvicorn

    cfg = load_config(args.config)
    srv = (cfg.raw or {}).get("server") or {}
    host = (
        args.host
        if args.host is not None
        else os.environ.get("REVIEW_GATEWAY_HOST")
        or str(srv.get("host") or "0.0.0.0")
    )
    if args.port is not None:
        port = args.port
    elif os.environ.get("REVIEW_GATEWAY_PORT"):
        port = int(os.environ["REVIEW_GATEWAY_PORT"])
    else:
        port = int(srv.get("port") or 8080)
    uvicorn.run(
        "drawing_review_service.api.app:app",
        host=host,
        port=port,
        reload=False,
    )
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    from drawing_review_service.workers.__main__ import main as worker_main

    worker_main()
    return 0


def _setup_logging_from_config(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    setup_job_logging_from_config(cfg)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="工程图纸智能审核服务")
    p.add_argument("--config", default=None, help="配置文件路径")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("seed-rules", help="写入示例审核规则")
    sp.set_defaults(func=cmd_seed_rules)

    rp = sub.add_parser("run", help="执行单次审核任务")
    rp.add_argument("--image", required=True, help="输入图纸路径")
    rp.add_argument("--rules", nargs="*", default=[], help="规则 ID 列表，默认全部启用规则")
    rp.add_argument("--pages", default=None, help="PDF 页码：1 / all / 1,3-5")
    rp.add_argument("--task-name", default="", help="任务名称（便于查找）")
    rp.set_defaults(func=cmd_run)

    sv = sub.add_parser("serve", help="启动 Web 服务")
    sv.add_argument(
        "--host",
        default=None,
        help="监听地址；省略则读 review-gateway.yaml server.host",
    )
    sv.add_argument(
        "--port",
        type=int,
        default=None,
        help="监听端口；省略则读 review-gateway.yaml server.port",
    )
    sv.set_defaults(func=cmd_serve)

    wk = sub.add_parser("worker", help="启动 ARQ Worker（需 REDIS_URL）")
    wk.set_defaults(func=cmd_worker)

    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return 1
    _setup_logging_from_config(args)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
