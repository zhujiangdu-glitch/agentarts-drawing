"""规则持久化 CRUD。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from uuid import uuid4

from drawing_review_service.models.rule_model import (
    AnyRule,
    NaturalLanguageRule,
    RuleCategory,
    StructuredRule,
    rule_from_dict,
)
from drawing_review_service.models.schemas import FewShotExample, RuleDefinition, RuleType, Severity, utc_now_iso
from drawing_review_service.models.package_membership import (
    ALL_RULES_PACKAGE,
    merge_package_ids,
    normalize_package_ids,
    rule_belongs_to_package,
)

RuleRecord = Union[NaturalLanguageRule, StructuredRule]


class RuleRegistry:
    """规则持久化。

    双目录：
    - ``rules/*.json``：出厂种子规则（如 PDF 九包）
    - ``rules/_local/*.json``：部署后新建 / 本机扩展（不入库）

    列表合并两者；新建默认写 ``_local``；已存在于出厂目录的规则仍原地更新。
    """

    def __init__(self, rules_dir: Path) -> None:
        self.rules_dir = rules_dir
        self.rules_dir.mkdir(parents=True, exist_ok=True)
        self.local_dir = rules_dir / "_local"
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.examples_dir = rules_dir / "_examples"
        self.examples_dir.mkdir(parents=True, exist_ok=True)
        self._order_path = rules_dir / "_rule_order.json"

    def _shipped_path(self, rule_id: str) -> Path:
        return self.rules_dir / f"{rule_id}.json"

    def _local_path(self, rule_id: str) -> Path:
        return self.local_dir / f"{rule_id}.json"

    def _path(self, rule_id: str) -> Path:
        """读取路径：出厂优先，其次本机；都不存在时指向本机（供新建）。"""
        shipped = self._shipped_path(rule_id)
        if shipped.is_file():
            return shipped
        local = self._local_path(rule_id)
        if local.is_file():
            return local
        return local

    def _path_for_write(self, rule_id: str) -> Path:
        """写入路径：已出厂则原地更新，否则写本机。"""
        shipped = self._shipped_path(rule_id)
        if shipped.is_file():
            return shipped
        return self._local_path(rule_id)

    def _iter_rule_files(self):
        for p in sorted(self.rules_dir.glob("*.json")):
            if p.name.startswith("_"):
                continue
            yield p
        if self.local_dir.is_dir():
            for p in sorted(self.local_dir.glob("*.json")):
                if p.name.startswith("_"):
                    continue
                # 同 id 出厂优先，跳过本机重复
                if self._shipped_path(p.stem).is_file():
                    continue
                yield p

    def _load_rule_orders(self) -> Dict[str, List[str]]:
        if not self._order_path.is_file():
            return {}
        try:
            data = json.loads(self._order_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        raw = data.get("by_package") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            return {}
        out: Dict[str, List[str]] = {}
        for pkg, ids in raw.items():
            if not isinstance(ids, list):
                continue
            cleaned: List[str] = []
            seen: set = set()
            for item in ids:
                rid = str(item or "").strip()
                if not rid or rid in seen:
                    continue
                cleaned.append(rid)
                seen.add(rid)
            out[str(pkg)] = cleaned
        return out

    def _save_rule_orders(self, orders: Dict[str, List[str]]) -> None:
        payload = {"by_package": {str(k): list(v) for k, v in (orders or {}).items()}}
        self._order_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_rule_orders(self) -> Dict[str, List[str]]:
        """返回各规则包内的 rule_id 顺序（含 all_rules）。"""
        return self._load_rule_orders()

    def _rule_ids_for_package_scope(self, package_id: str) -> List[str]:
        pkg = (package_id or "all_rules").strip() or "all_rules"
        rules = self.list_rules(enabled_only=False, include_deleted=False)
        if pkg == "all_rules":
            return [r.rule_id for r in rules]
        return [r.rule_id for r in rules if rule_belongs_to_package(r.package_ids, pkg)]

    def _merge_order(self, preferred: List[str], available: List[str]) -> List[str]:
        avail = {str(x) for x in available}
        out: List[str] = []
        seen: set = set()
        for rid in preferred or []:
            rid = str(rid or "").strip()
            if not rid or rid in seen or rid not in avail:
                continue
            out.append(rid)
            seen.add(rid)
        for rid in available:
            rid = str(rid or "").strip()
            if rid and rid not in seen:
                out.append(rid)
                seen.add(rid)
        return out

    def ordered_rule_ids(self, package_id: str) -> List[str]:
        pkg = (package_id or "all_rules").strip() or "all_rules"
        orders = self._load_rule_orders()
        return self._merge_order(orders.get(pkg) or [], self._rule_ids_for_package_scope(pkg))

    def reorder_rules(self, package_id: str, rule_ids: List[str]) -> Dict[str, List[str]]:
        """按给定顺序重排某包（或全部规则视图）内的规则。"""
        pkg = (package_id or "all_rules").strip() or "all_rules"
        available = self._rule_ids_for_package_scope(pkg)
        cleaned = self._merge_order(list(rule_ids or []), available)
        orders = self._load_rule_orders()
        orders[pkg] = cleaned
        self._save_rule_orders(orders)
        return self.get_rule_orders()

    def _append_rule_to_orders(self, rule_id: str, package_id: str) -> None:
        rid = str(rule_id or "").strip()
        if not rid:
            return
        pkg = (package_id or ALL_RULES_PACKAGE).strip() or ALL_RULES_PACKAGE
        orders = self._load_rule_orders()
        for key in {pkg, ALL_RULES_PACKAGE}:
            cur = [x for x in (orders.get(key) or []) if x != rid]
            cur.append(rid)
            orders[key] = cur
        self._save_rule_orders(orders)

    def _append_rule_to_package_orders(self, rule_id: str, package_ids: List[str]) -> None:
        for pkg in normalize_package_ids(package_ids):
            self._append_rule_to_orders(rule_id, pkg)

    def _remove_rule_from_orders(self, rule_id: str) -> None:
        rid = str(rule_id or "").strip()
        if not rid:
            return
        orders = self._load_rule_orders()
        changed = False
        for key, ids in list(orders.items()):
            nxt = [x for x in ids if x != rid]
            if len(nxt) != len(ids):
                orders[key] = nxt
                changed = True
        if changed:
            self._save_rule_orders(orders)

    def _move_rule_in_orders(self, rule_id: str, *, from_package: str, to_package: str) -> None:
        rid = str(rule_id or "").strip()
        if not rid:
            return
        src = (from_package or "all_rules").strip() or "all_rules"
        dst = (to_package or "all_rules").strip() or "all_rules"
        orders = self._load_rule_orders()
        if src != "all_rules":
            orders[src] = [x for x in (orders.get(src) or []) if x != rid]
        if dst != "all_rules":
            cur = [x for x in (orders.get(dst) or []) if x != rid]
            cur.append(rid)
            orders[dst] = cur
        # all_rules 顺序：保留原位置；若不存在则追加
        all_cur = list(orders.get("all_rules") or [])
        if rid not in all_cur:
            all_cur.append(rid)
            orders["all_rules"] = all_cur
        self._save_rule_orders(orders)

    def list_rules(
        self,
        *,
        enabled_only: bool = False,
        include_deleted: bool = False,
    ) -> List[AnyRule]:
        out: List[AnyRule] = []
        for p in self._iter_rule_files():
            rule = rule_from_dict(json.loads(p.read_text(encoding="utf-8")))
            if rule.is_deleted() and not include_deleted:
                continue
            if enabled_only and not rule.enabled:
                continue
            out.append(rule)
        return out

    def list_rules_ordered(
        self,
        package_id: str = "all_rules",
        *,
        enabled_only: bool = False,
        include_deleted: bool = False,
    ) -> List[AnyRule]:
        """按包内自定义顺序返回规则（缺省顺序的规则排在后面）。"""
        rules = self.list_rules(enabled_only=enabled_only, include_deleted=include_deleted)
        pkg = (package_id or "all_rules").strip() or "all_rules"
        if pkg != "all_rules":
            rules = [r for r in rules if rule_belongs_to_package(r.package_ids, pkg)]
        by_id = {r.rule_id: r for r in rules}
        ordered_ids = self._merge_order(
            self._load_rule_orders().get(pkg) or [],
            [r.rule_id for r in rules],
        )
        return [by_id[rid] for rid in ordered_ids if rid in by_id]
    def get_rule(self, rule_id: str, *, include_deleted: bool = False) -> Optional[AnyRule]:
        p = self._path(rule_id)
        if not p.is_file():
            return None
        rule = rule_from_dict(json.loads(p.read_text(encoding="utf-8")))
        if rule.is_deleted() and not include_deleted:
            return None
        return rule

    def save_rule(self, rule: RuleRecord) -> RuleRecord:
        rule.validate()
        if not rule.updated_at:
            rule.updated_at = utc_now_iso()
        p = self._path_for_write(rule.rule_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rule.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return rule

    def create_rule(
        self,
        *,
        name: str,
        rule_type: RuleType,
        target_area_or_class: str,
        audit_prompt: str,
        severity: str = "WARNING",
        package_id: str = "all_rules",
        package_ids: Optional[List[str]] = None,
        drawing_formats: Optional[List[str]] = None,
        rule_source: str = "industry_standard",
        modification_suggestion: str = "",
        few_shot_positive: Optional[List[FewShotExample]] = None,
        few_shot_negative: Optional[List[FewShotExample]] = None,
        text_audit_grain: str = "area",
        annotation_type: Optional[Dict[str, Any]] = None,
        property: str = "",
    ) -> NaturalLanguageRule:
        pkg_ids = normalize_package_ids(package_ids, legacy_single=package_id)
        grain = str(text_audit_grain or "area").strip().lower()
        if grain not in ("area", "item"):
            grain = "area"
        now = utc_now_iso()
        anno: Optional[Dict[str, Any]] = None
        if isinstance(annotation_type, dict) and str(annotation_type.get("value") or "").strip():
            anno = {
                "id": str(annotation_type.get("id") or ""),
                "label_zh": str(annotation_type.get("label_zh") or ""),
                "value": str(annotation_type.get("value") or "").strip(),
                "parentField": str(annotation_type.get("parentField") or ""),
            }
        rule = NaturalLanguageRule(
            rule_id=uuid4().hex[:12],
            name=name,
            rule_category=RuleCategory.NATURAL_LANGUAGE,
            review_area="",
            text_audit_grain=grain,
            rule_type=rule_type,
            target_area_or_class=target_area_or_class,
            audit_prompt=audit_prompt,
            property=property or "",
            annotation_type=anno,
            severity=Severity(severity) if isinstance(severity, str) else severity,
            package_ids=pkg_ids,
            drawing_formats=list(drawing_formats or ["PDF"]),
            rule_source=rule_source or "industry_standard",
            modification_suggestion=modification_suggestion or "",
            created_at=now,
            updated_at=now,
            few_shot_examples={
                "reference": [],
                "positive": few_shot_positive or [],
                "negative": few_shot_negative or [],
            },
        )
        rule.validate()
        saved = self.save_rule(rule)  # type: ignore[return-value]
        self._append_rule_to_package_orders(saved.rule_id, saved.package_ids)
        return saved  # type: ignore[return-value]

    def create_structured_rule(
        self,
        *,
        name: str,
        review_area: str,
        conditions: List[Dict[str, Any]],
        severity: str = "WARNING",
        package_id: str = "all_rules",
        package_ids: Optional[List[str]] = None,
        drawing_formats: Optional[List[str]] = None,
        rule_source: str = "industry_standard",
        modification_suggestion: str = "",
        text_audit_grain: str = "area",
    ) -> StructuredRule:
        pkg_ids = normalize_package_ids(package_ids, legacy_single=package_id)
        grain = str(text_audit_grain or "area").strip().lower()
        if grain not in ("area", "item"):
            grain = "area"
        now = utc_now_iso()
        rule = StructuredRule(
            rule_id=uuid4().hex[:12],
            name=name,
            rule_category=RuleCategory.STRUCTURED,
            review_area=str(review_area or "").strip(),
            text_audit_grain=grain,
            severity=Severity(severity) if isinstance(severity, str) else severity,
            package_ids=pkg_ids,
            drawing_formats=list(drawing_formats or ["PDF"]),
            rule_source=rule_source or "industry_standard",
            modification_suggestion=modification_suggestion or "",
            created_at=now,
            updated_at=now,
            conditions=[dict(x) for x in (conditions or []) if isinstance(x, dict)],
        )
        rule.validate()
        saved = self.save_rule(rule)  # type: ignore[return-value]
        self._append_rule_to_package_orders(saved.rule_id, saved.package_ids)
        return saved  # type: ignore[return-value]

    def update_rule(self, rule_id: str, **fields) -> AnyRule:
        rule = self.get_rule(rule_id)
        if rule is None:
            raise KeyError(f"规则不存在: {rule_id}")
        prev_ids = set(normalize_package_ids(rule.package_ids))
        data = rule.to_dict()
        data.update({k: v for k, v in fields.items() if v is not None})
        if "package_id" in fields and fields.get("package_id") is not None and "package_ids" not in fields:
            data["package_ids"] = normalize_package_ids(None, legacy_single=fields.get("package_id"))
        data.pop("batch_size", None)
        data.pop("audit_conditions", None)
        data.pop("review_scope", None)
        data["updated_at"] = utc_now_iso()
        updated = rule_from_dict(data)
        updated.rule_id = rule_id
        saved = self.save_rule(updated)
        new_ids = set(normalize_package_ids(saved.package_ids))
        for removed in prev_ids - new_ids:
            if removed == ALL_RULES_PACKAGE:
                continue
            orders = self._load_rule_orders()
            orders[removed] = [x for x in (orders.get(removed) or []) if x != rule_id]
            self._save_rule_orders(orders)
        for added in new_ids - prev_ids:
            if added != ALL_RULES_PACKAGE:
                self._append_rule_to_orders(rule_id, added)
        return saved

    def delete_rule(self, rule_id: str, *, soft: bool = False) -> bool:
        p = self._path(rule_id)
        if not p.is_file():
            return False
        if soft:
            rule = self.get_rule(rule_id, include_deleted=True)
            if rule is None:
                return False
            rule.deleted_at = utc_now_iso()
            rule.updated_at = rule.deleted_at
            p.write_text(json.dumps(rule.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            self._remove_rule_from_orders(rule_id)
            return True
        p.unlink()
        self._remove_rule_from_orders(rule_id)
        ex_dir = self.examples_dir / rule_id
        if ex_dir.is_dir():
            shutil.rmtree(ex_dir)
        return True

    def store_example_image(
        self,
        rule_id: str,
        *,
        kind: str,
        filename: str,
        content: bytes,
    ) -> str:
        """保存 few-shot 示例图，返回绝对路径。"""
        dest_dir = self.examples_dir / rule_id / kind
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        dest.write_bytes(content)
        return str(dest.resolve())

    def delete_example(self, rule_id: str, *, kind: str, index: int) -> NaturalLanguageRule:
        if kind not in ("reference", "positive", "negative"):
            raise ValueError("kind 须为 reference、positive 或 negative")
        rule = self.get_rule(rule_id)
        if rule is None:
            raise KeyError(f"规则不存在: {rule_id}")
        if not isinstance(rule, NaturalLanguageRule):
            raise TypeError("仅自然语言规则支持 few-shot 示例")
        examples = rule.few_shot_examples.setdefault(kind, [])
        if index < 0 or index >= len(examples):
            raise IndexError(f"示例索引越界: {index}")
        removed = examples.pop(index)
        img = Path(removed.img_path)
        try:
            if img.is_file() and img.resolve().is_relative_to(self.examples_dir.resolve()):
                img.unlink()
        except ValueError:
            pass
        return self.save_rule(rule)  # type: ignore[return-value]

    def update_example_description(
        self,
        rule_id: str,
        *,
        kind: str,
        index: int,
        description: str,
    ) -> NaturalLanguageRule:
        if kind not in ("reference", "positive", "negative"):
            raise ValueError("kind 须为 reference、positive 或 negative")
        rule = self.get_rule(rule_id)
        if rule is None:
            raise KeyError(f"规则不存在: {rule_id}")
        if not isinstance(rule, NaturalLanguageRule):
            raise TypeError("仅自然语言规则支持 few-shot 示例")
        examples = rule.few_shot_examples.setdefault(kind, [])
        if index < 0 or index >= len(examples):
            raise IndexError(f"示例索引越界: {index}")
        examples[index].description = description
        return self.save_rule(rule)  # type: ignore[return-value]

    def add_rules_to_packages(
        self,
        rule_ids: List[str],
        *,
        package_ids: List[str],
        remove_from_packages: Optional[List[str]] = None,
    ) -> int:
        """将规则加入一个或多个规则包；可选从指定包中移除。"""
        targets = [p for p in normalize_package_ids(package_ids) if p != ALL_RULES_PACKAGE]
        if not targets:
            raise ValueError("至少选择一个目标规则包")
        remove_from = [p for p in normalize_package_ids(remove_from_packages or []) if p != ALL_RULES_PACKAGE]
        changed = 0
        for rid in rule_ids:
            rule = self.get_rule(rid)
            if rule is None:
                continue
            prev = set(normalize_package_ids(rule.package_ids))
            rule.package_ids = merge_package_ids(rule.package_ids, targets, remove=remove_from)
            rule.updated_at = utc_now_iso()
            p = self._path(rule.rule_id)
            p.write_text(json.dumps(rule.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            new = set(normalize_package_ids(rule.package_ids))
            for pkg in targets:
                if pkg not in prev:
                    self._append_rule_to_orders(rule.rule_id, pkg)
            for pkg in remove_from:
                if pkg in prev and pkg not in new:
                    orders = self._load_rule_orders()
                    orders[pkg] = [x for x in (orders.get(pkg) or []) if x != rule.rule_id]
                    self._save_rule_orders(orders)
            changed += 1
        return changed

    def remove_rules_from_package(self, rule_ids: List[str], *, package_id: str) -> int:
        """仅从指定规则包移除关联，不删除规则本身。"""
        pkg = (package_id or "").strip()
        if not pkg or pkg == ALL_RULES_PACKAGE:
            raise ValueError("不能从「全部规则」视图执行移除")
        removed = 0
        for rid in rule_ids:
            rule = self.get_rule(rid)
            if rule is None:
                continue
            if not rule_belongs_to_package(rule.package_ids, pkg):
                continue
            rule.package_ids = merge_package_ids(rule.package_ids, add=[], remove=[pkg])
            rule.updated_at = utc_now_iso()
            p = self._path(rule.rule_id)
            p.write_text(json.dumps(rule.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            orders = self._load_rule_orders()
            orders[pkg] = [x for x in (orders.get(pkg) or []) if x != rule.rule_id]
            self._save_rule_orders(orders)
            removed += 1
        return removed

    def move_rules_to_package(self, rule_ids: List[str], *, package_id: str) -> int:
        """兼容旧接口：移动到目标包（默认从其它非 all_rules 包移出）。"""
        target = package_id or ALL_RULES_PACKAGE
        return self.add_rules_to_packages(rule_ids, package_ids=[target], remove_from_packages=[])

    def _clone_few_shot_for_copy(
        self,
        few_shot: Any,
        *,
        dest_rule_id: str,
    ) -> Dict[str, List[Dict[str, str]]]:
        """复制 few-shot 示例图到新 rule_id 目录，并返回新路径列表。"""
        src = few_shot if isinstance(few_shot, dict) else {}
        out: Dict[str, List[Dict[str, str]]] = {
            "reference": [],
            "positive": [],
            "negative": [],
        }
        for kind in ("reference", "positive", "negative"):
            items = src.get(kind) or []
            if not isinstance(items, list):
                continue
            for ex in items:
                if isinstance(ex, dict):
                    img = str(ex.get("img_path") or "").strip()
                    desc = str(ex.get("description") or "")
                else:
                    img = str(getattr(ex, "img_path", "") or "").strip()
                    desc = str(getattr(ex, "description", "") or "")
                new_path = img
                if img:
                    src_path = Path(img)
                    if src_path.is_file():
                        dest_dir = self.examples_dir / dest_rule_id / kind
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest = dest_dir / src_path.name
                        if dest.exists():
                            dest = dest_dir / f"{uuid4().hex[:8]}_{src_path.name}"
                        shutil.copy2(src_path, dest)
                        new_path = str(dest.resolve())
                out[kind].append({"img_path": new_path, "description": desc})
        return out

    def copy_rules_to_package(
        self, rule_ids: List[str], *, package_id: str, keep_name: bool = False
    ) -> Dict[str, Any]:
        """深拷贝规则到目标包（新 rule_id；原规则保留；示例图一并复制）。

        与 move 相同：历史规则可能校验失败，复制时仍落盘，避免「过时标注目标」阻断。
        keep_name=True 时保留原名称（跨包添加已有规则）；默认追加「（副本）」。
        """
        target_pkg = package_id or "all_rules"
        copied_rows: List[Dict[str, str]] = []
        for rid in rule_ids or []:
            rule = self.get_rule(rid)
            if rule is None:
                continue
            data = rule.to_dict()
            new_id = uuid4().hex[:12]
            now = utc_now_iso()
            name = str(data.get("name") or "").strip()
            if not keep_name:
                if name and not name.endswith("（副本）"):
                    name = f"{name}（副本）"
                name = name or "（副本）"
            data["rule_id"] = new_id
            data["name"] = name or "未命名规则"
            data["package_ids"] = [target_pkg]
            data.pop("package_id", None)
            data["created_at"] = now
            data["updated_at"] = now
            data.pop("deleted_at", None)
            if "few_shot_examples" in data or isinstance(rule, NaturalLanguageRule):
                data["few_shot_examples"] = self._clone_few_shot_for_copy(
                    data.get("few_shot_examples") or {},
                    dest_rule_id=new_id,
                )
            new_rule = rule_from_dict(data)
            new_rule.rule_id = new_id
            # 优先走 validate；失败则仍写盘（与 move 对历史规则的宽容一致）
            try:
                self.save_rule(new_rule)
            except ValueError:
                p = self._path(new_id)
                p.write_text(
                    json.dumps(new_rule.to_dict(), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            self._append_rule_to_orders(new_id, target_pkg)
            copied_rows.append({"source_rule_id": rid, "rule_id": new_id})
        return {"copied": len(copied_rows), "rules": copied_rows}

    def resolve_package_rule_ids(self, package_ids: List[str], *, enabled_only: bool = True) -> List[str]:
        """将规则包 ID 展开为去重后的 rule_id 列表（all_rules 表示全部启用规则）。"""
        rules = self.list_rules(enabled_only=enabled_only)
        id_set: set[str] = set()
        for pkg_id in package_ids or []:
            if pkg_id == "all_rules":
                id_set.update(r.rule_id for r in rules)
            else:
                for r in rules:
                    if rule_belongs_to_package(r.package_ids, pkg_id):
                        id_set.add(r.rule_id)
        return sorted(id_set)

    def fork_rule_from_payload(self, source_rule_id: str, data: Dict[str, Any]) -> AnyRule:
        """另存为新规则：基于表单内容创建新 rule_id，复制 few-shot；名称与包归属以 payload 为准。"""
        source = self.get_rule(source_rule_id)
        if source is None:
            raise KeyError(f"规则不存在: {source_rule_id}")
        payload = dict(data or {})
        new_id = uuid4().hex[:12]
        now = utc_now_iso()
        name = str(payload.get("name") or source.name or "").strip() or "未命名规则"
        payload["rule_id"] = new_id
        payload["name"] = name
        payload["created_at"] = now
        payload["updated_at"] = now
        payload.pop("deleted_at", None)
        if "package_ids" not in payload:
            payload["package_ids"] = normalize_package_ids([ALL_RULES_PACKAGE])
        src_dict = source.to_dict()
        if "few_shot_examples" in src_dict or isinstance(source, NaturalLanguageRule):
            payload["few_shot_examples"] = self._clone_few_shot_for_copy(
                src_dict.get("few_shot_examples") or {},
                dest_rule_id=new_id,
            )
        new_rule = rule_from_dict(payload)
        new_rule.rule_id = new_id
        try:
            saved = self.save_rule(new_rule)
        except ValueError:
            p = self._path(new_id)
            p.write_text(json.dumps(new_rule.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            saved = new_rule
        for pkg in normalize_package_ids(saved.package_ids):
            if pkg != ALL_RULES_PACKAGE:
                self._append_rule_to_orders(new_id, pkg)
        return saved
