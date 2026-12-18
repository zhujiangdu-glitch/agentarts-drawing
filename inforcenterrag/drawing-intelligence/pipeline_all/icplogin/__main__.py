"""命令行：python -m icplogin --user 编号 --password 密码"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from icplogin.auth import LoginError, authenticate


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="InforCenter 账号密码 + 许可校验")
    parser.add_argument("--user", required=True, help="用户编号 ECODE")
    parser.add_argument("--password", required=True, help="明文密码")
    parser.add_argument("--config", default=None, help="license.yaml 路径")
    parser.add_argument("--no-license", action="store_true", help="只校验账号密码，不查许可")
    args = parser.parse_args(argv)
    try:
        result = authenticate(
            args.user,
            args.password,
            check_lic=not args.no_license,
            config_path=args.config,
        )
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0
    except LoginError as ex:
        print(
            json.dumps(
                {"ok": False, "code": ex.code, "message": ex.message},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
