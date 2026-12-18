"""8093 PRT cell viz CLI."""

from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="PRT 单元格可视化服务（8093）")
    sub = parser.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve", help="启动 Web 服务")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument(
        "--port",
        type=int,
        default=None,
        help="监听端口；省略则读 text-extract.yaml prt_text.debug.cell_viz_port",
    )
    serve.add_argument("--reload", action="store_true")
    args = parser.parse_args()
    if args.cmd != "serve":
        parser.print_help()
        raise SystemExit(1)

    import uvicorn

    from text_extract_service.debug_ports import resolve_cell_viz_port

    port = resolve_cell_viz_port("prt_text", fallback=8093, cli_port=args.port)
    uvicorn.run(
        "text_extract_service.prt_text.debug.cell_viz.api.app:app",
        host=args.host,
        port=port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
