"""规则包导入 / 导出（zip）。

约定：
- 仅迁移「规则包 + 包内规则 + 例图」；写入目标一律落 ``rules/_local``，永不覆盖出厂种子。
- ``schema_version`` 用于跨版本校验；不兼容时拒绝导入。
"""

from __future__ import annotations

import io
import json
import logging
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from drawing_review_service.models.package_membership import (
    ALL_RULES_PACKAGE,
    normalize_package_ids,
    rule_belongs_to_package,
)
from drawing_review_service.models.rule_model import rule_from_dict
from drawing_review_service.models.schemas import utc_now_iso
from drawing_review_service.path_compat import (
    example_storage_relpath,
    extract_examples_relpath,
    resolve_example_img_path,
)
from drawing_review_service.rules.packages import RulePackageStore
from drawing_review_service.rules.registry import RuleRegistry

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = frozenset({1})

# rule_id 已存在时的策略
RULE_ID_LINK = "link"  # 把已有规则重新挂到导入包（适合删包后再导入）
RULE_ID_COPY = "copy"  # 生成新 rule_id 深拷贝
RULE_ID_SKIP = "skip"  # 跳过该条


class PackageTransferError(ValueError):
    """导入/导出业务错误。"""


def _safe_zip_name(name: str) -> str:
    raw = (name or "rule-package").strip() or "rule-package"
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", raw)
    return cleaned[:80] or "rule-package"


def _unique_package_name(store: RulePackageStore, desired: str) -> str:
    base = (desired or "").strip() or "导入规则包"
    names = {str(p.get("name") or "") for p in store.list_packages()}
    if base not in names:
        return base
    for i in range(2, 1000):
        cand = f"{base} ({i})"
        if cand not in names:
            return cand
    return f"{base}-{uuid4().hex[:6]}"


def _rewrite_examples_for_zip(
    rule_data: Dict[str, Any],
    *,
    rule_id: str,
    rules_dir: Path,
) -> Tuple[Dict[str, Any], List[Tuple[str, bytes, str]]]:
    """改写例图路径为 zip 内相对路径；返回 (rule_dict, [(zip_arcname, bytes, kind)])."""
    data = json.loads(json.dumps(rule_data, ensure_ascii=False))
    few = data.get("few_shot_examples") if isinstance(data.get("few_shot_examples"), dict) else {}
    blobs: List[Tuple[str, bytes, str]] = []
    new_few: Dict[str, List[Dict[str, str]]] = {
        "reference": [],
        "positive": [],
        "negative": [],
    }
    for kind in ("reference", "positive", "negative"):
        items = few.get(kind) or []
        if not isinstance(items, list):
            continue
        for ex in items:
            if not isinstance(ex, dict):
                continue
            desc = str(ex.get("description") or "")
            raw = str(ex.get("img_path") or "").strip()
            entry: Dict[str, str] = {"description": desc, "img_path": ""}
            if raw:
                resolved = resolve_example_img_path(raw, rules_dir=rules_dir)
                if resolved and Path(resolved).is_file():
                    fname = Path(resolved).name
                    arc = f"examples/{rule_id}/{kind}/{fname}"
                    blobs.append((arc, Path(resolved).read_bytes(), kind))
                    entry["img_path"] = arc
            new_few[kind].append(entry)
    data["few_shot_examples"] = new_few
    return data, blobs


def build_package_export_zip(
    registry: RuleRegistry,
    packages: RulePackageStore,
    package_id: str,
) -> Tuple[bytes, str]:
    """导出单个规则包为 zip；返回 (bytes, download_filename)。"""
    pkg_id = str(package_id or "").strip()
    if not pkg_id or pkg_id == ALL_RULES_PACKAGE:
        raise PackageTransferError("不能导出「全部规则」视图，请选择具体规则包")
    pkg = packages.get_package(pkg_id)
    if pkg is None:
        raise PackageTransferError("规则包不存在")

    rules = [
        r
        for r in registry.list_rules(enabled_only=False, include_deleted=False)
        if rule_belongs_to_package(r.package_ids, pkg_id)
    ]
    order = registry.ordered_rule_ids(pkg_id)
    order_set = {r.rule_id for r in rules}
    order = [x for x in order if x in order_set] + [r.rule_id for r in rules if r.rule_id not in set(order)]

    manifest = {
        "format": "drawing_review_rule_package",
        "schema_version": SCHEMA_VERSION,
        "exported_at": utc_now_iso(),
        "package": {
            "source_package_id": pkg_id,
            "name": pkg.get("name") or pkg_id,
            "icon": pkg.get("icon") or "folder",
            "shipped_source": bool(pkg.get("shipped") or pkg.get("builtin")),
        },
        "rule_ids": order,
        "rule_count": len(rules),
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr(
            "package.json",
            json.dumps(
                {
                    "source_package_id": pkg_id,
                    "name": pkg.get("name") or pkg_id,
                    "icon": pkg.get("icon") or "folder",
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        zf.writestr("order.json", json.dumps({"rule_ids": order}, ensure_ascii=False, indent=2))
        for rule in rules:
            data = rule.to_dict()
            # 导出时去掉归属，导入再挂到新包，避免残留外站 package_id
            data["package_ids"] = []
            data.pop("package_id", None)
            rewritten, blobs = _rewrite_examples_for_zip(
                data, rule_id=rule.rule_id, rules_dir=registry.rules_dir
            )
            zf.writestr(
                f"rules/{rule.rule_id}.json",
                json.dumps(rewritten, ensure_ascii=False, indent=2),
            )
            for arc, content, _kind in blobs:
                zf.writestr(arc, content)

    filename = f"{_safe_zip_name(str(pkg.get('name') or pkg_id))}.rules.zip"
    return buf.getvalue(), filename


def _read_zip_json(zf: zipfile.ZipFile, name: str) -> Any:
    try:
        raw = zf.read(name)
    except KeyError as e:
        raise PackageTransferError(f"数据包缺少 {name}") from e
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise PackageTransferError(f"无法解析 {name}: {e}") from e


def _load_bundle(zf: zipfile.ZipFile) -> Dict[str, Any]:
    manifest = _read_zip_json(zf, "manifest.json")
    if not isinstance(manifest, dict):
        raise PackageTransferError("manifest.json 格式无效")
    if str(manifest.get("format") or "") != "drawing_review_rule_package":
        raise PackageTransferError("不是有效的规则包导出文件")
    try:
        ver = int(manifest.get("schema_version") or 0)
    except (TypeError, ValueError) as e:
        raise PackageTransferError("schema_version 无效") from e
    if ver not in SUPPORTED_SCHEMA_VERSIONS:
        raise PackageTransferError(
            f"不支持的数据包版本 schema_version={ver}（支持 {sorted(SUPPORTED_SCHEMA_VERSIONS)}）"
        )

    package_meta = _read_zip_json(zf, "package.json")
    if not isinstance(package_meta, dict):
        raise PackageTransferError("package.json 格式无效")
    name = str(package_meta.get("name") or "").strip()
    if not name:
        raise PackageTransferError("数据包缺少规则包名称")

    order_raw = _read_zip_json(zf, "order.json") if "order.json" in zf.namelist() else {"rule_ids": []}
    order = []
    if isinstance(order_raw, dict):
        for x in order_raw.get("rule_ids") or []:
            rid = str(x or "").strip()
            if rid:
                order.append(rid)

    rules: List[Dict[str, Any]] = []
    for info in zf.infolist():
        if info.is_dir():
            continue
        name_path = info.filename.replace("\\", "/")
        if not name_path.startswith("rules/") or not name_path.endswith(".json"):
            continue
        try:
            data = json.loads(zf.read(info).decode("utf-8"))
        except Exception as e:
            raise PackageTransferError(f"无法解析 {name_path}: {e}") from e
        if not isinstance(data, dict):
            continue
        rid = str(data.get("rule_id") or Path(name_path).stem).strip()
        if not rid:
            continue
        data["rule_id"] = rid
        rules.append(data)

    by_id = {str(r.get("rule_id")): r for r in rules}
    ordered_rules: List[Dict[str, Any]] = []
    seen: set = set()
    for rid in order:
        if rid in by_id and rid not in seen:
            ordered_rules.append(by_id[rid])
            seen.add(rid)
    for rid, r in by_id.items():
        if rid not in seen:
            ordered_rules.append(r)

    return {
        "manifest": manifest,
        "package": package_meta,
        "rules": ordered_rules,
        "zf": zf,
    }


def preview_package_import(
    registry: RuleRegistry,
    packages: RulePackageStore,
    zip_bytes: bytes,
    *,
    on_rule_id_conflict: str = RULE_ID_LINK,
) -> Dict[str, Any]:
    """预检导入（不落库）。"""
    strategy = (on_rule_id_conflict or RULE_ID_LINK).strip().lower()
    if strategy not in (RULE_ID_LINK, RULE_ID_COPY, RULE_ID_SKIP):
        raise PackageTransferError("on_rule_id_conflict 须为 link / copy / skip")

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        bundle = _load_bundle(zf)
        desired_name = str(bundle["package"].get("name") or "").strip()
        final_name = _unique_package_name(packages, desired_name)
        pkg_action = "create" if final_name == desired_name else "rename"

        rule_actions: List[Dict[str, Any]] = []
        summary = {"create": 0, "link": 0, "copy": 0, "skip": 0}
        for rule in bundle["rules"]:
            rid = str(rule.get("rule_id") or "")
            rname = str(rule.get("name") or rid)
            existing = registry.get_rule(rid, include_deleted=False)
            shipped = registry._shipped_path(rid).is_file()  # noqa: SLF001 — 出厂保护
            if existing is None:
                action = "create"
                reason = "新建规则"
            elif strategy == RULE_ID_SKIP:
                action = "skip"
                reason = "规则已存在，按策略跳过"
            elif strategy == RULE_ID_COPY or shipped:
                # 出厂规则禁止改写，强制拷贝为新 ID
                action = "copy"
                reason = "出厂规则禁止覆盖，将复制为新规则" if shipped else "规则已存在，将复制为新规则"
            else:
                action = "link"
                reason = "规则已存在，将重新挂到导入包"
            summary[action] = summary.get(action, 0) + 1
            rule_actions.append(
                {
                    "source_rule_id": rid,
                    "name": rname,
                    "action": action,
                    "reason": reason,
                    "shipped": shipped,
                }
            )

        return {
            "ok": True,
            "schema_version": int(bundle["manifest"].get("schema_version") or SCHEMA_VERSION),
            "package": {
                "source_package_id": str(bundle["package"].get("source_package_id") or ""),
                "name": desired_name,
                "final_name": final_name,
                "icon": str(bundle["package"].get("icon") or "folder"),
                "rule_count": len(bundle["rules"]),
            },
            "package_action": {"action": pkg_action, "final_name": final_name},
            "rules": rule_actions,
            "summary": summary,
            "on_rule_id_conflict": strategy,
        }


def _materialize_examples_from_zip(
    zf: zipfile.ZipFile,
    rule_data: Dict[str, Any],
    *,
    dest_rule_id: str,
    rules_dir: Path,
) -> Dict[str, Any]:
    """从 zip 拷贝例图到本机 _examples，并改写为相对路径。"""
    data = json.loads(json.dumps(rule_data, ensure_ascii=False))
    few = data.get("few_shot_examples") if isinstance(data.get("few_shot_examples"), dict) else {}
    new_few: Dict[str, List[Dict[str, str]]] = {
        "reference": [],
        "positive": [],
        "negative": [],
    }
    for kind in ("reference", "positive", "negative"):
        items = few.get(kind) or []
        if not isinstance(items, list):
            continue
        for ex in items:
            if not isinstance(ex, dict):
                continue
            desc = str(ex.get("description") or "")
            raw = str(ex.get("img_path") or "").strip().replace("\\", "/")
            entry: Dict[str, str] = {"description": desc, "img_path": ""}
            if raw:
                # zip 内路径 examples/{old_id}/kind/file 或历史 _examples/...
                candidates = [raw]
                rel = extract_examples_relpath(raw)
                if rel:
                    candidates.append(rel)
                content: Optional[bytes] = None
                fname = Path(raw).name or "example.bin"
                for cand in candidates:
                    try:
                        content = zf.read(cand)
                        fname = Path(cand).name
                        break
                    except KeyError:
                        continue
                if content is not None:
                    dest_dir = rules_dir / "_examples" / dest_rule_id / kind
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest = dest_dir / fname
                    if dest.exists():
                        dest = dest_dir / f"{uuid4().hex[:8]}_{fname}"
                    dest.write_bytes(content)
                    entry["img_path"] = example_storage_relpath(dest_rule_id, kind, dest.name)
            new_few[kind].append(entry)
    data["few_shot_examples"] = new_few
    return data


def commit_package_import(
    registry: RuleRegistry,
    packages: RulePackageStore,
    zip_bytes: bytes,
    *,
    on_rule_id_conflict: str = RULE_ID_LINK,
) -> Dict[str, Any]:
    """确认导入并落库（仅 _local）。"""
    preview = preview_package_import(
        registry,
        packages,
        zip_bytes,
        on_rule_id_conflict=on_rule_id_conflict,
    )
    strategy = preview["on_rule_id_conflict"]
    action_by_id = {a["source_rule_id"]: a for a in preview["rules"]}

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        bundle = _load_bundle(zf)
        final_name = preview["package"]["final_name"]
        created_pkg = packages.create_package(final_name)
        new_pkg_id = created_pkg["package_id"]

        imported_rule_ids: List[str] = []
        results: List[Dict[str, Any]] = []

        for rule_data in bundle["rules"]:
            src_id = str(rule_data.get("rule_id") or "")
            plan = action_by_id.get(src_id) or {"action": "create"}
            action = plan.get("action") or "create"

            if action == "skip":
                results.append({"source_rule_id": src_id, "action": "skip", "rule_id": src_id})
                continue

            if action == "link":
                existing = registry.get_rule(src_id)
                if existing is None:
                    action = "create"
                else:
                    registry.add_rules_to_packages([src_id], package_ids=[new_pkg_id])
                    imported_rule_ids.append(src_id)
                    results.append({"source_rule_id": src_id, "action": "link", "rule_id": src_id})
                    continue

            # create or copy
            dest_id = src_id if action == "create" else uuid4().hex[:12]
            if action == "create" and (
                registry.get_rule(dest_id) is not None or registry._shipped_path(dest_id).is_file()  # noqa: SLF001
            ):
                dest_id = uuid4().hex[:12]
                action = "copy"

            materialized = _materialize_examples_from_zip(
                zf,
                rule_data,
                dest_rule_id=dest_id,
                rules_dir=registry.rules_dir,
            )
            materialized["rule_id"] = dest_id
            materialized["package_ids"] = [new_pkg_id]
            materialized.pop("package_id", None)
            materialized["updated_at"] = utc_now_iso()
            if not materialized.get("created_at"):
                materialized["created_at"] = utc_now_iso()

            try:
                rule_obj = rule_from_dict(materialized)
                rule_obj.package_ids = normalize_package_ids([new_pkg_id])
                # 强制写入 _local：若同 id 出厂已存在，上面已改 dest_id
                saved = registry.save_rule(rule_obj)
                registry._append_rule_to_orders(saved.rule_id, new_pkg_id)  # noqa: SLF001
                imported_rule_ids.append(saved.rule_id)
                results.append(
                    {
                        "source_rule_id": src_id,
                        "action": action,
                        "rule_id": saved.rule_id,
                    }
                )
            except Exception as e:
                logger.exception("导入规则失败 source=%s", src_id)
                results.append(
                    {
                        "source_rule_id": src_id,
                        "action": "error",
                        "rule_id": "",
                        "error": str(e),
                    }
                )

        # 按导出顺序重排
        if imported_rule_ids:
            # 保持结果中的出现顺序
            ordered = []
            seen = set()
            for item in results:
                rid = str(item.get("rule_id") or "")
                if rid and rid not in seen and item.get("action") in ("create", "copy", "link"):
                    ordered.append(rid)
                    seen.add(rid)
            registry.reorder_rules(new_pkg_id, ordered)

        return {
            "ok": True,
            "package": created_pkg,
            "summary": preview["summary"],
            "rules": results,
            "preview": preview,
        }
