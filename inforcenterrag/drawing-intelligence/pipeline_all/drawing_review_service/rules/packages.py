"""规则包（分组）持久化。

双目录：
- ``rules/_packages.json``：出厂种子（如 PDF 九包），随产品入库
- ``rules/_local/_packages.json``：部署后新建/本机扩展，不入库

UI ``list_packages`` 合并两者；``create_package`` 只写入 ``_local``。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from drawing_review_service.models.schemas import utc_now_iso

BUILTIN_PACKAGES: List[Dict[str, Any]] = [
    {"package_id": "all_rules", "name": "全部规则", "builtin": True, "icon": "folder"},
    {"package_id": "fire_safety", "name": "消防安全组", "builtin": True, "icon": "fire"},
    {"package_id": "structural_safety", "name": "结构安全组", "builtin": True, "icon": "building"},
]

BUILTIN_PACKAGE_IDS = frozenset(p["package_id"] for p in BUILTIN_PACKAGES)
PROTECTED_PACKAGE_IDS = frozenset({"all_rules"})


def _empty_state() -> Dict[str, Any]:
    return {
        "packages": [],
        "builtin_renames": {},
        "deleted_builtin": [],
        "hidden_shipped": [],
        "order": [],
    }


def _normalize_packages(raw: Any, *, shipped: bool) -> List[Dict[str, Any]]:
    packages: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return packages
    for item in raw:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("package_id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not pid or not name or pid in PROTECTED_PACKAGE_IDS or pid in BUILTIN_PACKAGE_IDS:
            continue
        packages.append(
            {
                "package_id": pid,
                "name": name,
                "builtin": bool(item.get("builtin")) if shipped else False,
                "shipped": shipped,
                "icon": str(item.get("icon") or "folder"),
                "created_at": str(item.get("created_at") or ""),
            }
        )
    return packages


class RulePackageStore:
    def __init__(self, rules_dir: Path) -> None:
        self.rules_dir = rules_dir
        self.rules_dir.mkdir(parents=True, exist_ok=True)
        self.local_dir = rules_dir / "_local"
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.path = rules_dir / "_packages.json"  # 出厂
        self.local_path = self.local_dir / "_packages.json"
        self._migrate_legacy_local_packages()

    def _migrate_legacy_local_packages(self) -> None:
        """兼容整理时生成的 ``_packages.local.json``。"""
        legacy = self.local_dir / "_packages.local.json"
        if self.local_path.is_file() or not legacy.is_file():
            return
        try:
            data = json.loads(legacy.read_text(encoding="utf-8"))
        except Exception:
            return
        pkgs = _normalize_packages(data.get("packages") if isinstance(data, dict) else None, shipped=False)
        if not pkgs:
            return
        state = _empty_state()
        state["packages"] = pkgs
        state["order"] = [p["package_id"] for p in pkgs]
        self._save_local_state(state)

    def _load_json(self, path: Path) -> Dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _load_shipped_packages(self) -> List[Dict[str, Any]]:
        data = self._load_json(self.path)
        return _normalize_packages(data.get("packages"), shipped=True)

    def _load_local_state(self) -> Dict[str, Any]:
        data = self._load_json(self.local_path)
        if not data:
            return _empty_state()
        packages = _normalize_packages(data.get("packages"), shipped=False)
        renames = data.get("builtin_renames") or {}
        deleted = data.get("deleted_builtin") or []
        hidden = data.get("hidden_shipped") or []
        order_raw = data.get("order") or []
        return {
            "packages": packages,
            "builtin_renames": {
                str(k): str(v).strip()
                for k, v in renames.items()
                if str(k) not in PROTECTED_PACKAGE_IDS and str(v).strip()
            },
            "deleted_builtin": [
                str(x) for x in deleted if str(x) not in PROTECTED_PACKAGE_IDS
            ],
            "hidden_shipped": [str(x).strip() for x in hidden if str(x).strip()],
            "order": [str(x).strip() for x in order_raw if str(x).strip()],
        }

    def _save_local_state(self, state: Dict[str, Any]) -> None:
        payload = {
            "packages": [
                {
                    "package_id": p["package_id"],
                    "name": p["name"],
                    "builtin": False,
                    "icon": p.get("icon") or "folder",
                    "created_at": p.get("created_at") or "",
                }
                for p in (state.get("packages") or [])
            ],
            "builtin_renames": state.get("builtin_renames") or {},
            "deleted_builtin": state.get("deleted_builtin") or [],
            "hidden_shipped": state.get("hidden_shipped") or [],
            "order": state.get("order") or [],
        }
        self.local_path.parent.mkdir(parents=True, exist_ok=True)
        self.local_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _shipped_ids(self) -> set:
        return {p["package_id"] for p in self._load_shipped_packages()}

    def list_packages(self) -> List[Dict[str, Any]]:
        local = self._load_local_state()
        deleted = set(local["deleted_builtin"])
        hidden = set(local["hidden_shipped"])
        renames = local["builtin_renames"]
        by_id: Dict[str, Dict[str, Any]] = {}

        for pkg in BUILTIN_PACKAGES:
            pid = pkg["package_id"]
            if pid in deleted:
                continue
            item = dict(pkg)
            item["shipped"] = True
            if pid in renames:
                item["name"] = renames[pid]
            by_id[pid] = item

        for pkg in self._load_shipped_packages():
            pid = pkg["package_id"]
            if pid in hidden:
                continue
            item = dict(pkg)
            if pid in renames:
                item["name"] = renames[pid]
            by_id[pid] = item

        for pkg in local["packages"]:
            by_id[pkg["package_id"]] = dict(pkg)

        ordered: List[Dict[str, Any]] = []
        seen: set = set()
        if "all_rules" in by_id:
            ordered.append(by_id["all_rules"])
            seen.add("all_rules")
        for pid in local.get("order") or []:
            if pid in seen or pid not in by_id:
                continue
            ordered.append(by_id[pid])
            seen.add(pid)
        for pid, pkg in by_id.items():
            if pid not in seen:
                ordered.append(pkg)
        return ordered

    def reorder_packages(self, package_ids: List[str]) -> List[Dict[str, Any]]:
        """按给定 id 顺序重排（「全部规则」强制置顶；未知 id 忽略）。顺序写入 _local。"""
        current = {p["package_id"]: p for p in self.list_packages()}
        cleaned: List[str] = []
        seen: set = set()
        for raw in package_ids or []:
            pid = str(raw or "").strip()
            if not pid or pid in seen or pid not in current:
                continue
            if pid == "all_rules":
                continue
            cleaned.append(pid)
            seen.add(pid)
        for pid in current:
            if pid not in seen and pid != "all_rules":
                cleaned.append(pid)
                seen.add(pid)
        state = self._load_local_state()
        state["order"] = cleaned
        self._save_local_state(state)
        return self.list_packages()

    def create_package(self, name: str) -> Dict[str, Any]:
        clean = (name or "").strip()
        if not clean:
            raise ValueError("规则包名称不能为空")
        self._validate_unique_name(clean)
        state = self._load_local_state()
        pkg = {
            "package_id": uuid4().hex[:12],
            "name": clean,
            "builtin": False,
            "shipped": False,
            "icon": "folder",
            "created_at": utc_now_iso(),
        }
        state["packages"].append(
            {
                "package_id": pkg["package_id"],
                "name": pkg["name"],
                "builtin": False,
                "icon": "folder",
                "created_at": pkg["created_at"],
            }
        )
        order = [str(x) for x in (state.get("order") or []) if str(x) != pkg["package_id"]]
        order.append(pkg["package_id"])
        state["order"] = order
        self._save_local_state(state)
        return pkg

    def get_package(self, package_id: str) -> Optional[Dict[str, Any]]:
        for pkg in self.list_packages():
            if pkg["package_id"] == package_id:
                return pkg
        return None

    def _validate_unique_name(self, name: str, *, exclude_package_id: str = "") -> str:
        clean = (name or "").strip()
        if not clean:
            raise ValueError("规则包名称不能为空")
        for pkg in self.list_packages():
            if pkg["package_id"] != exclude_package_id and pkg["name"] == clean:
                raise ValueError(f"规则包名称已存在: {clean}")
        return clean

    def rename_package(self, package_id: str, name: str) -> Dict[str, Any]:
        if package_id in PROTECTED_PACKAGE_IDS:
            raise ValueError("「全部规则」不可重命名")
        clean = self._validate_unique_name(name, exclude_package_id=package_id)
        state = self._load_local_state()

        for pkg in state["packages"]:
            if pkg["package_id"] == package_id:
                pkg["name"] = clean
                self._save_local_state(state)
                return {**pkg, "shipped": False, "builtin": False}

        # 出厂包 / 内置包：改名写入本机 overlay，不改出厂文件
        if package_id in BUILTIN_PACKAGE_IDS or package_id in self._shipped_ids():
            state["builtin_renames"][package_id] = clean
            self._save_local_state(state)
            renamed = self.get_package(package_id)
            if renamed is None:
                raise ValueError("规则包不存在或不可编辑")
            return renamed

        raise ValueError("规则包不存在或不可编辑")

    def delete_package(self, package_id: str) -> None:
        if package_id in PROTECTED_PACKAGE_IDS:
            raise ValueError("「全部规则」不可删除")
        state = self._load_local_state()
        before = len(state["packages"])
        state["packages"] = [p for p in state["packages"] if p["package_id"] != package_id]
        if len(state["packages"]) != before:
            state["order"] = [x for x in (state.get("order") or []) if x != package_id]
            self._save_local_state(state)
            return

        if package_id in BUILTIN_PACKAGE_IDS:
            if package_id not in state["deleted_builtin"]:
                state["deleted_builtin"].append(package_id)
            state["builtin_renames"].pop(package_id, None)
            self._save_local_state(state)
            return

        if package_id in self._shipped_ids():
            if package_id not in state["hidden_shipped"]:
                state["hidden_shipped"].append(package_id)
            state["builtin_renames"].pop(package_id, None)
            state["order"] = [x for x in (state.get("order") or []) if x != package_id]
            self._save_local_state(state)
            return

        raise ValueError("规则包不存在或不可删除")
