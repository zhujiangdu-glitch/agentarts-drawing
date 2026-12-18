"""评测数据集：CRUD + 多文件/文件夹上传。"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from eval_console_service.coverage import coverage_matrix, drawing_gt_flags
from eval_console_service.gt_instances import (
    build_instances_from_gt_b,
    split_ocr_det_labelme,
    validate_yolo_mirrors_against_gt_b,
)
from eval_console_service.gt_vlm import (
    apply_annotation_vlm_to_instances,
    apply_gt_g_items,
    merge_subtype_attrs,
)
from eval_console_service.gt_text import (
    apply_table_tag_items,
    normalize_gt_e_payload,
    remap_table_tags_to_new_layout,
)
from eval_console_service.gt_naming import (
    GT_SLOT_HELP,
    classify_uploads,
    default_class_names,
    yolo_txt_to_labelme,
)
from eval_console_service.gt_annotation_pack import (
    has_annotation_parse_gt,
    is_annotation_parse_labelme,
    write_annotation_parse_bundle,
)

_SAFE = re.compile(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(name: str, fallback: str = "ds") -> str:
    s = _SAFE.sub("_", (name or "").strip()).strip("_")
    return s[:80] or fallback


class DatasetStore:
    def __init__(self, datasets_dir: Path) -> None:
        self.datasets_dir = Path(datasets_dir)
        self.datasets_dir.mkdir(parents=True, exist_ok=True)

    def list_datasets(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for p in sorted(self.datasets_dir.iterdir()):
            if not p.is_dir() or p.name.startswith("."):
                continue
            meta = self._read_meta(p)
            if not meta:
                continue
            drawings = meta.get("drawings") or []
            cov = coverage_matrix(p, list(drawings))
            gt_c = int((cov.get("summary") or {}).get("C", {}).get("drawings_with_gt") or 0)
            out.append(
                {
                    "dataset_id": meta.get("dataset_id") or p.name,
                    "name": meta.get("name") or meta.get("dataset_id") or p.name,
                    "version": meta.get("version") or "",
                    "description": meta.get("description") or "",
                    "drawing_count": len(drawings),
                    "gt_c_file_count": gt_c,
                    "gt_coverage_summary": cov.get("summary") or {},
                    "path": str(p),
                    "updated_at": meta.get("updated_at") or "",
                }
            )
        return out

    def get_dataset(self, dataset_id: str) -> Dict[str, Any]:
        root = self._root(dataset_id)
        meta = self._read_meta(root)
        if not meta:
            raise FileNotFoundError(f"数据集不存在: {dataset_id}")
        drawings_out = []
        for d in meta.get("drawings") or []:
            did = str(d.get("drawing_id") or "")
            audit_dir = root / "drawings" / did / "gt" / "audit"
            rules = []
            if audit_dir.is_dir():
                rules = sorted(x.stem for x in audit_dir.glob("*.json"))
            item = dict(d)
            item["gt_c_rule_ids"] = rules
            item["gt"] = drawing_gt_flags(root / "drawings" / did / "gt")
            src = self.resolve_source(root, d)
            item["source_exists"] = src is not None and src.is_file()
            item["source_abs"] = str(src) if src else ""
            drawings_out.append(item)
        meta = dict(meta)
        meta.setdefault("name", meta.get("dataset_id") or dataset_id)
        meta["drawings"] = drawings_out
        meta["path"] = str(root)
        meta["coverage"] = coverage_matrix(root, list(meta.get("drawings") or []))
        return meta

    def get_coverage(self, dataset_id: str) -> Dict[str, Any]:
        root = self._root(dataset_id)
        meta = self._read_meta(root)
        if not meta:
            raise FileNotFoundError(dataset_id)
        cov = coverage_matrix(root, list(meta.get("drawings") or []))
        cov["dataset_id"] = dataset_id
        return cov

    def create_dataset(
        self,
        dataset_id: str,
        *,
        description: str = "",
        version: str = "0.1.0",
    ) -> Dict[str, Any]:
        did = _slug(dataset_id)
        root = self.datasets_dir / did
        if root.exists():
            raise FileExistsError(f"数据集已存在: {did}")
        (root / "drawings").mkdir(parents=True)
        meta = {
            "dataset_id": did,
            "name": did,
            "version": version or "0.1.0",
            "description": description or "",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "drawings": [],
        }
        self._write_meta(root, meta)
        return meta

    def update_dataset(
        self,
        dataset_id: str,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:
        """更新展示名称与描述（不改目录 dataset_id）。"""
        root = self._root(dataset_id)
        if not (root / "dataset.json").is_file():
            raise FileNotFoundError(f"数据集不存在: {dataset_id}")

        def _apply(meta: Dict[str, Any]) -> bool:
            if name is not None:
                nm = str(name).strip()
                if not nm:
                    raise ValueError("名称不能为空")
                meta["name"] = nm[:120]
            if description is not None:
                meta["description"] = str(description)
            meta["updated_at"] = _utc_now()
            if not meta.get("name"):
                meta["name"] = meta.get("dataset_id") or dataset_id
            return True

        self._update_meta(root, _apply)
        return self.get_dataset(dataset_id)

    def delete_dataset(self, dataset_id: str) -> None:
        root = self._root(dataset_id)
        if not root.exists():
            raise FileNotFoundError(dataset_id)
        shutil.rmtree(root)

    def add_files(
        self,
        dataset_id: str,
        files: List[Tuple[str, bytes]],
        *,
        pages: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        """上传多个文件；每个文件成为一个 drawing（默认第 1 页）。"""
        root = self._root(dataset_id)
        meta = self._read_meta(root)
        if not meta:
            raise FileNotFoundError(dataset_id)
        drawings: List[Dict[str, Any]] = list(meta.get("drawings") or [])
        existing = {str(d.get("drawing_id")) for d in drawings}
        added = []
        page_list = pages or [1]
        for filename, content in files:
            if not filename or not content:
                continue
            stem = _slug(Path(filename).stem, "dwg")
            drawing_id = stem
            n = 1
            while drawing_id in existing:
                n += 1
                drawing_id = f"{stem}_{n}"
            existing.add(drawing_id)
            ddir = root / "drawings" / drawing_id
            ddir.mkdir(parents=True, exist_ok=True)
            (ddir / "gt" / "audit").mkdir(parents=True, exist_ok=True)
            ext = Path(filename).suffix.lower() or ".bin"
            if ext not in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}:
                raise ValueError(f"不支持的文件类型: {filename}")
            src_name = f"source{ext}"
            (ddir / src_name).write_bytes(content)
            notes = ddir / "notes.md"
            if not notes.exists():
                notes.write_text(f"# {drawing_id}\n\n原文件名: {filename}\n", encoding="utf-8")
            entry = {
                "drawing_id": drawing_id,
                "source_file": src_name,
                "pages": list(page_list),
                "tags": [],
                "rule_ids": [],
                "original_filename": filename,
            }
            drawings.append(entry)
            added.append(entry)
        meta["drawings"] = drawings
        meta["updated_at"] = _utc_now()
        self._write_meta(root, meta)
        return {"dataset_id": dataset_id, "added": added, "drawing_count": len(drawings)}

    def resolve_source(self, root: Path, drawing: Dict[str, Any]) -> Optional[Path]:
        rel = str(drawing.get("source_file") or "source.png")
        cand = [
            root / "drawings" / str(drawing.get("drawing_id") or "") / Path(rel).name,
            root / rel,
            root / "drawings" / str(drawing.get("drawing_id") or "") / rel,
        ]
        for p in cand:
            if p.is_file():
                return p
        return None

    def read_gt_c(self, dataset_id: str, drawing_id: str, rule_id: str) -> Optional[Dict[str, Any]]:
        path = self._root(dataset_id) / "drawings" / drawing_id / "gt" / "audit" / f"{rule_id}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def write_gt_c(self, dataset_id: str, drawing_id: str, payload: Dict[str, Any]) -> Path:
        rule_id = str(payload.get("rule_id") or "")
        if not rule_id:
            raise ValueError("rule_id 必填")
        ddir = self._root(dataset_id) / "drawings" / drawing_id / "gt" / "audit"
        ddir.mkdir(parents=True, exist_ok=True)
        path = ddir / f"{rule_id}.json"
        data = dict(payload)
        data.setdefault("drawing_id", drawing_id)
        data.setdefault("reviewed_at", _utc_now())
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # 仅在 rule_id 首次出现时改 dataset.json，避免连点「更新真值」并发写坏元数据
        root = self._root(dataset_id)

        def _sync_rule_id(meta: Dict[str, Any]) -> bool:
            changed = False
            for d in list(meta.get("drawings") or []):
                if str(d.get("drawing_id")) != drawing_id:
                    continue
                rids = list(d.get("rule_ids") or [])
                if rule_id not in rids:
                    rids.append(rule_id)
                    d["rule_ids"] = rids
                    changed = True
                break
            if changed:
                meta["updated_at"] = _utc_now()
            return changed

        self._update_meta(root, _sync_rule_id)
        return path

    def write_gt_json(
        self,
        dataset_id: str,
        drawing_id: str,
        *,
        filename: str,
        payload: Dict[str, Any] | List[Any],
    ) -> Path:
        """写入 gt/*.json（GT-E/G 等结构化真值）。"""
        allowed = {
            "layout.json",
            "annotations.json",
            "text_ocr.json",
            "text_fields.json",
            "annotation_ocr.json",
            "annotation_vlm.json",
            "instances.json",
            "ocr_regions.json",
            "table_tags.json",
        }
        if filename not in allowed:
            raise ValueError(f"不支持的 GT 文件名: {filename}")
        ddir = self._root(dataset_id) / "drawings" / drawing_id / "gt"
        ddir.mkdir(parents=True, exist_ok=True)
        path = ddir / filename
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        def _touch(meta: Dict[str, Any]) -> bool:
            meta["updated_at"] = _utc_now()
            return True

        self._update_meta(self._root(dataset_id), _touch)
        return path

    def refresh_instances_json(
        self,
        dataset_id: str,
        drawing_id: str,
        *,
        ocr_regions: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """根据 GT-B（+可选 OCR 区）重写 gt/instances.json。

        保留已有 GT-G 细类（旧 instances / annotation_vlm），避免刷新框后丢人工录入。
        """
        gt_b = self.read_gt_json(dataset_id, drawing_id, "annotations.json")
        if not isinstance(gt_b, dict):
            return None
        regions = ocr_regions
        if regions is None:
            stored = self.read_gt_json(dataset_id, drawing_id, "ocr_regions.json")
            if isinstance(stored, dict):
                regions = list(stored.get("regions") or [])
            elif isinstance(stored, list):
                regions = stored
        prev = self.read_gt_json(dataset_id, drawing_id, "instances.json")
        doc = build_instances_from_gt_b(
            gt_b,
            drawing_id=drawing_id,
            ocr_regions=regions,
        )
        doc = merge_subtype_attrs(doc, prev if isinstance(prev, dict) else None)
        gt_g = self.read_gt_json(dataset_id, drawing_id, "annotation_vlm.json")
        doc = apply_annotation_vlm_to_instances(doc, gt_g)
        self.write_gt_json(dataset_id, drawing_id, filename="instances.json", payload=doc)
        return doc

    def save_gt_g_subtypes(
        self,
        dataset_id: str,
        drawing_id: str,
        items: List[Dict[str, Any]],
        *,
        reviewer: str = "eval-expert",
        notes: str = "",
        source_run_id: str = "",
    ) -> Dict[str, Any]:
        """人工保存 GT-G 细类：更新 instances + annotation_vlm.json。"""
        instances = self.read_gt_json(dataset_id, drawing_id, "instances.json")
        if not isinstance(instances, dict):
            instances = self.refresh_instances_json(dataset_id, drawing_id)
        if not isinstance(instances, dict):
            raise ValueError("无 GT-B/instances，无法录入 GT-G；请先上传目标检测真值")
        updated, vlm_doc = apply_gt_g_items(
            instances,
            items,
            drawing_id=drawing_id,
            reviewer=reviewer,
            notes=notes,
            source_run_id=source_run_id,
        )
        inst_path = self.write_gt_json(
            dataset_id, drawing_id, filename="instances.json", payload=updated
        )
        vlm_path = self.write_gt_json(
            dataset_id, drawing_id, filename="annotation_vlm.json", payload=vlm_doc
        )
        return {
            "ok": True,
            "instances_path": str(inst_path),
            "annotation_vlm_path": str(vlm_path),
            "filled_n": (vlm_doc.get("_meta") or {}).get("filled_n", 0),
            "universe_n": (vlm_doc.get("_meta") or {}).get("universe_n", 0),
            "gt_g": vlm_doc,
            "instances": updated,
        }

    def save_table_tags(
        self,
        dataset_id: str,
        drawing_id: str,
        items: List[Dict[str, Any]],
        *,
        reviewer: str = "eval-expert",
        notes: str = "",
        source_run_id: str = "",
    ) -> Dict[str, Any]:
        """保存 table 打标 GT（宇宙=GT-A table/note）。"""
        gt_a = self.read_gt_json(dataset_id, drawing_id, "layout.json")
        if not isinstance(gt_a, dict):
            raise ValueError("无 GT-A layout.json；请先上传版面检测真值")
        doc = apply_table_tag_items(
            gt_a,
            items,
            drawing_id=drawing_id,
            reviewer=reviewer,
            notes=notes,
            source_run_id=source_run_id,
        )
        path = self.write_gt_json(
            dataset_id, drawing_id, filename="table_tags.json", payload=doc
        )
        return {
            "ok": True,
            "path": str(path),
            "table_tags": doc,
            "filled_n": (doc.get("_meta") or {}).get("filled_n", 0),
            "universe_n": (doc.get("_meta") or {}).get("universe_n", 0),
        }

    def save_gt_e(
        self,
        dataset_id: str,
        drawing_id: str,
        payload: Dict[str, Any],
        *,
        reviewer: str = "eval-expert",
        notes: str = "",
        source_run_id: str = "",
    ) -> Dict[str, Any]:
        """保存 GT-E 四块字段结构化真值。"""
        doc = normalize_gt_e_payload(payload, drawing_id=drawing_id)
        doc["_meta"] = {
            "reviewer": reviewer,
            "reviewed_at": _utc_now(),
            "notes": notes,
            "source_run_id": source_run_id,
        }
        path = self.write_gt_json(
            dataset_id, drawing_id, filename="text_fields.json", payload=doc
        )
        return {"ok": True, "path": str(path), "gt_e": doc}

    def read_gt_json(self, dataset_id: str, drawing_id: str, filename: str) -> Optional[Any]:
        path = self._root(dataset_id) / "drawings" / drawing_id / "gt" / filename
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def pending_gt_queue(self, dataset_id: str, run_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """待确认节点队列：缺 GT 或（有 run 时）与 pred 可对照的节点。"""
        ds = self.get_dataset(dataset_id)
        queue: List[Dict[str, Any]] = []
        for d in ds.get("drawings") or []:
            did = str(d.get("drawing_id") or "")
            flags = d.get("gt") or drawing_gt_flags(self._root(dataset_id) / "drawings" / did / "gt")
            for key in ("A", "B", "C", "D", "E", "F", "G", "T"):
                if not (flags.get(key) or {}).get("present"):
                    queue.append(
                        {
                            "dataset_id": dataset_id,
                            "drawing_id": did,
                            "gt": key,
                            "reason": "missing",
                            "run_id": run_id or "",
                        }
                    )
        return queue

    def delete_drawing(self, dataset_id: str, drawing_id: str) -> None:
        root = self._root(dataset_id)
        if not (root / "dataset.json").is_file():
            raise FileNotFoundError(dataset_id)
        ddir = root / "drawings" / drawing_id
        if ddir.is_dir():
            shutil.rmtree(ddir)

        def _drop(meta: Dict[str, Any]) -> bool:
            meta["drawings"] = [
                d for d in (meta.get("drawings") or []) if str(d.get("drawing_id")) != drawing_id
            ]
            meta["updated_at"] = _utc_now()
            return True

        self._update_meta(root, _drop)

    def delete_gt(self, dataset_id: str, drawing_id: str, gt_key: str) -> None:
        """删除某张图的某一类 GT（A～G）。"""
        gt_key = gt_key.upper()
        gt_dir = self._root(dataset_id) / "drawings" / drawing_id / "gt"
        if not gt_dir.is_dir():
            raise FileNotFoundError(f"{dataset_id}/{drawing_id}")
        from eval_console_service.coverage import GT_FILES

        if gt_key == "C":
            audit = gt_dir / "audit"
            if audit.is_dir():
                shutil.rmtree(audit)
            audit.mkdir(parents=True, exist_ok=True)
        elif gt_key in GT_FILES:
            name = GT_FILES[gt_key]
            p = gt_dir / name
            if p.is_file():
                p.unlink()
            yolo = gt_dir / name.replace(".json", ".yolo.txt")
            if yolo.is_file():
                yolo.unlink()
        else:
            raise ValueError(f"未知 GT: {gt_key}")

        def _touch(meta: Dict[str, Any]) -> bool:
            meta["updated_at"] = _utc_now()
            return True

        self._update_meta(self._root(dataset_id), _touch)

    def ingest_bundle(
        self,
        *,
        dataset_id: str,
        files: List[Tuple[str, bytes]],
        description: str = "",
        version: str = "0.1.0",
        create_if_missing: bool = True,
        require_drawings: bool = True,
        allow_existing: bool = True,
        ignore_drawings: bool = False,
    ) -> Dict[str, Any]:
        """一次提交：图纸 + 带后缀真值；按 stem 关联。

        create_if_missing=True 时若数据集不存在则创建。
        allow_existing=False 时若已存在则 FileExistsError（用于「创建并上传」）。
        ignore_drawings=True 时跳过图纸（用于「替换真值」，避免同名图纸被加成 stem_2）。
        已有 GT 文件会被覆盖；替换 GT-A 时按框 IoU 迁移 table_tags。
        """
        did = _slug(dataset_id)
        root = self._root(did)
        drawings_in, gts_in = classify_uploads(files)
        if ignore_drawings:
            drawings_in = []
            if not gts_in:
                raise ValueError("请至少上传一份要替换的真值文件（文件名需与图纸 stem 对应）")
        if require_drawings and not drawings_in and not root.exists():
            raise ValueError("创建数据集至少需要上传一张图纸（PDF/图片）")
        if root.exists() and not allow_existing:
            raise FileExistsError(f"数据集已存在: {did}，请改用「追加到数据集」")
        if create_if_missing and not root.exists():
            self.create_dataset(did, description=description, version=version)
        elif not root.exists():
            raise FileNotFoundError(did)

        # 先写入图纸
        added_drawings = []
        if drawings_in:
            res = self.add_files(did, drawings_in)
            added_drawings = res.get("added") or []

        # stem → drawing_id 映射（含已有图纸的 original_filename stem）
        meta = self._read_meta(root) or {}
        stem_to_id: Dict[str, str] = {}
        for d in meta.get("drawings") or []:
            oid = str(d.get("drawing_id") or "")
            stem_to_id[oid] = oid
            orig = Path(str(d.get("original_filename") or "")).stem
            if orig:
                stem_to_id[orig] = oid
            # 原始未 slug 的情况
            stem_to_id[_slug(orig or oid)] = oid

        attached: List[Dict[str, Any]] = []
        replaced_gt: List[Dict[str, Any]] = []
        unmatched_gt: List[str] = []
        for g in gts_in:
            if g.get("unmatched") or g.get("gt_key") == "?":
                unmatched_gt.append(g.get("original") or "")
                continue
            stem = str(g.get("stem") or "")
            drawing_id = stem_to_id.get(stem) or stem_to_id.get(_slug(stem))
            if not drawing_id:
                unmatched_gt.append(g.get("original") or stem)
                continue
            try:
                info = self._attach_gt_bytes(
                    did,
                    drawing_id,
                    gt_key=str(g["gt_key"]),
                    target=str(g["target"]),
                    content=g["content"],
                    ext=str(g.get("ext") or ""),
                    rule_id=g.get("rule_id"),
                    original=str(g.get("original") or ""),
                )
                attached.append(info)
                if info.get("replaced"):
                    replaced_gt.append(info)
            except Exception as exc:  # noqa: BLE001
                unmatched_gt.append(f"{g.get('original')}: {exc}")

        cov = self.get_coverage(did)
        return {
            "dataset_id": did,
            "added_drawings": added_drawings,
            "attached_gt": attached,
            "replaced_gt": replaced_gt,
            "unmatched_gt": unmatched_gt,
            "drawing_count": len((self._read_meta(root) or {}).get("drawings") or []),
            "coverage": cov,
            "gt_slot_help": GT_SLOT_HELP,
        }

    def _attach_gt_bytes(
        self,
        dataset_id: str,
        drawing_id: str,
        *,
        gt_key: str,
        target: str,
        content: bytes,
        ext: str,
        rule_id: Optional[str] = None,
        original: str = "",
    ) -> Dict[str, Any]:
        gt_dir = self._root(dataset_id) / "drawings" / drawing_id / "gt"
        gt_dir.mkdir(parents=True, exist_ok=True)
        root = self._root(dataset_id)
        meta = self._read_meta(root) or {}
        drawing = next((d for d in (meta.get("drawings") or []) if d.get("drawing_id") == drawing_id), {})
        src = self.resolve_source(root, drawing) if drawing else None

        dest_json = gt_dir / (target if target.endswith(".json") else f"{Path(target).stem}.json")
        if gt_key == "C":
            dest_json = gt_dir / "audit" / f"{(rule_id or 'default')}.json"
        elif gt_key == "OCR_DET":
            dest_json = gt_dir / "ocr_regions.json"
        replaced = dest_json.is_file()
        prev_tags: Optional[Dict[str, Any]] = None
        if gt_key == "A" and replaced:
            prev_tags = self.read_gt_json(dataset_id, drawing_id, "table_tags.json")

        def _finish(info: Dict[str, Any], *, new_layout: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
            info["replaced"] = bool(replaced)
            if gt_key == "A" and replaced and isinstance(prev_tags, dict) and prev_tags.get("crops"):
                layout = new_layout if isinstance(new_layout, dict) else self.read_gt_json(
                    dataset_id, drawing_id, "layout.json"
                )
                if isinstance(layout, dict):
                    doc, stats = remap_table_tags_to_new_layout(
                        prev_tags, layout, drawing_id=drawing_id
                    )
                    self.write_gt_json(
                        dataset_id, drawing_id, filename="table_tags.json", payload=doc
                    )
                    info["table_tags_remap"] = stats
            return info

        if gt_key == "C":
            rid = rule_id or "default"
            audit_dir = gt_dir / "audit"
            audit_dir.mkdir(parents=True, exist_ok=True)
            path = audit_dir / f"{rid}.json"
            if ext == ".json":
                json.loads(content.decode("utf-8"))
                path.write_bytes(content)
            else:
                raise ValueError("GT-C 仅支持 JSON")
            # 同步 rule_ids
            meta2 = self._read_meta(root) or {}
            drawings = list(meta2.get("drawings") or [])
            for d in drawings:
                if str(d.get("drawing_id")) == drawing_id:
                    rids = list(d.get("rule_ids") or [])
                    if rid not in rids:
                        rids.append(rid)
                        d["rule_ids"] = rids
                    break
            meta2["drawings"] = drawings
            meta2["updated_at"] = _utc_now()
            self._write_meta(root, meta2)
            return _finish({"drawing_id": drawing_id, "gt": "C", "path": str(path), "original": original})

        # 标注解析全量包（扩展 LabelMe）→ 拆 B/F/G + instances
        if gt_key == "ANN_PARSE" or (
            gt_key in {"B", "F", "G", "OCR_DET"} and ext == ".json"
        ):
            if ext != ".json":
                if gt_key == "ANN_PARSE":
                    raise ValueError("标注解析全量包仅支持 LabelMe JSON")
            else:
                try:
                    peek = json.loads(content.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    peek = None
                if gt_key == "ANN_PARSE" or is_annotation_parse_labelme(peek):
                    if not isinstance(peek, dict):
                        raise ValueError("标注解析全量包根节点须为对象")
                    info = write_annotation_parse_bundle(
                        gt_dir, peek, drawing_id=drawing_id
                    )
                    info["drawing_id"] = drawing_id
                    info["original"] = original
                    return _finish(info)

        # OCR 区检混合 LabelMe：拆分 yolo 镜像 / OCR 小框，挂到 instances
        if gt_key == "OCR_DET":
            if ext != ".json":
                raise ValueError("OCR 区检仅支持 LabelMe JSON")
            data = json.loads(content.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("OCR 区检根节点须为对象")
            split = split_ocr_det_labelme(data)
            regions = list(split.get("ocr_regions") or [])
            ocr_path = self.write_gt_json(
                dataset_id,
                drawing_id,
                filename="ocr_regions.json",
                payload={"regions": regions, "meta": split.get("meta") or {}},
            )
            gt_b = self.read_gt_json(dataset_id, drawing_id, "annotations.json")
            mirror_check = None
            if isinstance(gt_b, dict):
                mirror_check = validate_yolo_mirrors_against_gt_b(
                    split.get("yolo_shapes") or [],
                    gt_b,
                )
            else:
                # 尚无 GT-B：若 yolo 框本身带中文/程序类名，可落为 GT-B
                yolo_lm = split.get("yolo_labelme") or {}
                yshapes = [
                    s for s in (yolo_lm.get("shapes") or [])
                    if isinstance(s, dict) and str(s.get("label") or "") not in {"yolo", "YOLO", "det", "detection"}
                ]
                if yshapes:
                    yolo_lm = dict(yolo_lm)
                    yolo_lm["shapes"] = yshapes
                    self.write_gt_json(
                        dataset_id, drawing_id, filename="annotations.json", payload=yolo_lm
                    )
                    gt_b = yolo_lm
            inst = self.refresh_instances_json(
                dataset_id, drawing_id, ocr_regions=regions
            )
            return _finish({
                "drawing_id": drawing_id,
                "gt": "OCR_DET",
                "path": str(ocr_path),
                "original": original,
                "ocr_regions_n": len(regions),
                "instances": (inst or {}).get("summary"),
                "yolo_mirror_check": mirror_check,
            })

        # A/B YOLO txt → LabelMe
        if ext == ".txt" and gt_key in {"A", "B"}:
            text = content.decode("utf-8", errors="replace")
            w = h = 1000
            if src and src.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}:
                try:
                    from PIL import Image

                    with Image.open(src) as im:
                        w, h = im.size
                except Exception:  # noqa: BLE001
                    pass
            labelme = yolo_txt_to_labelme(
                text,
                image_width=w,
                image_height=h,
                class_names=default_class_names(gt_key),
                image_path=src.name if src else "source.png",
            )
            # 保留原始 yolo
            (gt_dir / target.replace(".json", ".yolo.txt")).write_text(text, encoding="utf-8")
            path = self.write_gt_json(dataset_id, drawing_id, filename=target, payload=labelme)
            extra: Dict[str, Any] = {}
            if gt_key == "B":
                inst = self.refresh_instances_json(dataset_id, drawing_id)
                extra["instances"] = (inst or {}).get("summary")
            return _finish(
                {
                    "drawing_id": drawing_id,
                    "gt": gt_key,
                    "path": str(path),
                    "from": "yolo",
                    "original": original,
                    **extra,
                },
                new_layout=labelme if gt_key == "A" else None,
            )

        if ext == ".json":
            data = json.loads(content.decode("utf-8"))
            path = self.write_gt_json(dataset_id, drawing_id, filename=target, payload=data)
            extra = {}
            if gt_key == "B":
                inst = self.refresh_instances_json(dataset_id, drawing_id)
                extra["instances"] = (inst or {}).get("summary")
            return _finish(
                {
                    "drawing_id": drawing_id,
                    "gt": gt_key,
                    "path": str(path),
                    "original": original,
                    **extra,
                },
                new_layout=data if gt_key == "A" and isinstance(data, dict) else None,
            )

        raise ValueError(f"不支持的真值扩展名 {ext}（GT-{gt_key}）")

    def _root(self, dataset_id: str) -> Path:
        return self.datasets_dir / dataset_id

    @contextmanager
    def _meta_lock(self, root: Path) -> Iterator[None]:
        """串行化对 dataset.json 的读改写，避免并发 write_text 截断竞态。"""
        root.mkdir(parents=True, exist_ok=True)
        lock_path = root / ".dataset.json.lock"
        with open(lock_path, "a+", encoding="utf-8") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    def _read_meta(self, root: Path) -> Optional[Dict[str, Any]]:
        p = root / "dataset.json"
        if not p.is_file():
            return None
        raw = p.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            # 并发写常见：前半段已是完整 JSON，后面残留半截旧内容
            if "Extra data" in str(e):
                data, _ = json.JSONDecoder().raw_decode(raw)
            else:
                raise ValueError(f"无法解析数据集元数据 {p}: {e}") from e
        if not isinstance(data, dict):
            raise ValueError(f"数据集元数据格式错误（须为对象）: {p}")
        return data

    def _write_meta(self, root: Path, meta: Dict[str, Any]) -> None:
        """原子替换写入 dataset.json（同目录临时文件 + os.replace）。"""
        root.mkdir(parents=True, exist_ok=True)
        path = root / "dataset.json"
        text = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".dataset.json.", suffix=".tmp", dir=str(root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _update_meta(
        self,
        root: Path,
        mutator: Callable[[Dict[str, Any]], bool],
    ) -> None:
        """持锁读改写 meta。mutator 返回 True 时才落盘；Extra data 残留会自愈写回。"""
        with self._meta_lock(root):
            path = root / "dataset.json"
            need_rewrite = False
            if path.is_file():
                raw = path.read_text(encoding="utf-8")
                try:
                    meta = json.loads(raw)
                except json.JSONDecodeError as e:
                    if "Extra data" not in str(e):
                        raise ValueError(f"无法解析数据集元数据 {path}: {e}") from e
                    meta, _ = json.JSONDecoder().raw_decode(raw)
                    need_rewrite = True
                if not isinstance(meta, dict):
                    raise ValueError(f"数据集元数据格式错误（须为对象）: {path}")
            else:
                meta = {}
            changed = bool(mutator(meta))
            if changed or need_rewrite:
                self._write_meta(root, meta)
