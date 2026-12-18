#!/usr/bin/env python3
"""将规则 JSON 从单一 package_id 迁移为 package_ids 数组。"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.models.package_membership import normalize_package_ids, parse_package_ids_from_dict


def migrate_rules_dir(rules_dir: Path, *, dry_run: bool = False) -> dict:
    stats = {"scanned": 0, "updated": 0, "skipped": 0, "errors": []}
    if not rules_dir.is_dir():
        raise FileNotFoundError(f"规则目录不存在: {rules_dir}")

    for path in sorted(rules_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        stats["scanned"] += 1
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"{path.name}: 读取失败 {exc}")
            continue
        if not isinstance(data, dict):
            stats["skipped"] += 1
            continue

        pkg_ids = parse_package_ids_from_dict(data)
        legacy = str(data.get("package_id") or "").strip()
        has_ids = isinstance(data.get("package_ids"), list) and bool(data.get("package_ids"))
        if has_ids and normalize_package_ids(data.get("package_ids")) == pkg_ids:
            stats["skipped"] += 1
            continue

        data["package_ids"] = pkg_ids
        data["package_id"] = pkg_ids[0] if pkg_ids else "all_rules"
        if dry_run:
            stats["updated"] += 1
            continue
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        stats["updated"] += 1

    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="迁移规则 package_id → package_ids")
    parser.add_argument(
        "--rules-dir",
        type=Path,
        default=_PIPELINE_ALL / "drawing_review_service" / "data" / "rules",
        help="规则 JSON 目录",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅统计，不写盘")
    parser.add_argument("--backup", action="store_true", help="迁移前备份整个 rules 目录")
    args = parser.parse_args()
    rules_dir = args.rules_dir.expanduser().resolve()

    if args.backup and not args.dry_run:
        backup = rules_dir.parent / f"{rules_dir.name}_backup_package_ids"
        if backup.exists():
            print(f"备份目录已存在: {backup}", file=sys.stderr)
            return 2
        shutil.copytree(rules_dir, backup)
        print(f"已备份到: {backup}")

    stats = migrate_rules_dir(rules_dir, dry_run=args.dry_run)
    mode = "（dry-run）" if args.dry_run else ""
    print(
        f"完成{mode}: scanned={stats['scanned']} updated={stats['updated']} "
        f"skipped={stats['skipped']} errors={len(stats['errors'])}"
    )
    for err in stats["errors"]:
        print(f"  - {err}", file=sys.stderr)
    return 1 if stats["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
