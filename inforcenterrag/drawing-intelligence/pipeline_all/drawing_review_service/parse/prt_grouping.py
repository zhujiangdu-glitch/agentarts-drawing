"""PRT 上传分组：完整文件名（不含后缀）前缀匹配；主文件 + 多附属文件。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set
from uuid import uuid4


def _file_stem(filename: str) -> str:
    return Path(filename).stem


def _entry_filename(files: List[dict], index: int) -> str:
    return str(files[index].get("filename") or Path(files[index].get("staged_path", "")).name)


def is_proper_prefix(prefix_stem: str, stem: str) -> bool:
    """prefix_stem 为 stem 的真前缀（完整文件名，不含扩展名）。"""
    return bool(prefix_stem) and prefix_stem != stem and stem.startswith(prefix_stem)


def find_all_prefix_models(
    drawing_stem: str,
    candidates: List[tuple[int, str]],
    *,
    exclude_index: Optional[int] = None,
) -> List[int]:
    """返回所有真前缀匹配项（不限制数量，较长前缀优先）。"""
    hits: List[tuple[int, int]] = []
    for file_index, model_stem in candidates:
        if exclude_index is not None and file_index == exclude_index:
            continue
        if is_proper_prefix(model_stem, drawing_stem):
            hits.append((len(model_stem), file_index))
    hits.sort(key=lambda x: (-x[0], x[1]))
    return [fi for _, fi in hits]


def group_model_indices(group: dict) -> List[int]:
    """读取组内附属文件索引（兼容旧单模型字段）。"""
    raw = group.get("model_file_indices")
    if isinstance(raw, list) and raw:
        out: List[int] = []
        for x in raw:
            if isinstance(x, int) and x not in out:
                out.append(x)
        return out
    mi = group.get("model_file_index")
    if mi is not None and isinstance(mi, int):
        return [mi]
    return []


def build_prt_group(
    *,
    drawing_file_index: int,
    drawing_filename: str,
    model_file_indices: Optional[List[int]] = None,
    model_filenames: Optional[List[str]] = None,
    group_id: Optional[str] = None,
) -> Dict[str, Any]:
    indices = [int(x) for x in (model_file_indices or []) if isinstance(x, int)]
    names = [str(x) for x in (model_filenames or []) if str(x).strip()]
    if len(names) < len(indices):
        names.extend([""] * (len(indices) - len(names)))
    elif len(names) > len(indices):
        names = names[: len(indices)]
    return {
        "group_id": group_id or uuid4().hex[:12],
        "drawing_file_index": drawing_file_index,
        "drawing_filename": drawing_filename,
        "model_file_indices": indices,
        "model_filenames": names,
        "model_file_index": indices[0] if indices else None,
        "model_filename": names[0] if names else None,
    }


def referenced_file_indices(groups: List[dict]) -> Set[int]:
    refs: Set[int] = set()
    for g in groups or []:
        di = g.get("drawing_file_index")
        if isinstance(di, int):
            refs.add(di)
        refs.update(group_model_indices(g))
    return refs


def unassigned_file_indices(files: List[dict], groups: List[dict]) -> List[int]:
    """未出现在任何组（主文件或附属）中的 PRT 索引。"""
    prt_indices = [i for i, f in enumerate(files) if f.get("media_type") == "prt"]
    refs = referenced_file_indices(groups)
    return [i for i in prt_indices if i not in refs]


def ensure_orphan_groups(
    files: List[dict],
    groups: List[dict],
    *,
    excluded_indices: Optional[Sequence[int]] = None,
) -> List[dict]:
    """为完全游离的 PRT 各建一组（主文件=自身）；已排除的文件不自动建组。"""
    excluded = {int(x) for x in (excluded_indices or []) if isinstance(x, int)}
    out = list(groups or [])
    for i in unassigned_file_indices(files, out):
        if i in excluded:
            continue
        out.append(
            build_prt_group(
                drawing_file_index=i,
                drawing_filename=_entry_filename(files, i),
            )
        )
    return out


def _analyze_prt_indices(files: List[dict], prt_indices: List[int]) -> dict[int, str]:
    return {i: _file_stem(_entry_filename(files, i)) for i in prt_indices}


def _has_shorter_prefix(file_index: int, stems: dict[int, str], prt_indices: List[int]) -> bool:
    stem = stems[file_index]
    return any(is_proper_prefix(stems[j], stem) for j in prt_indices if j != file_index)


def _is_prefix_of_other(file_index: int, stems: dict[int, str], prt_indices: List[int]) -> bool:
    stem = stems[file_index]
    return any(is_proper_prefix(stem, stems[j]) for j in prt_indices if j != file_index)


def _is_only_attached(file_index: int, stems: dict[int, str], prt_indices: List[int]) -> bool:
    """仅作为他人真前缀、自身暂不单独成主文件行。"""
    return _is_prefix_of_other(file_index, stems, prt_indices) and not _has_shorter_prefix(
        file_index, stems, prt_indices
    )


def auto_group_prt_files(files: List[dict]) -> Dict[str, Any]:
    """自动分组：前缀匹配不限制数量；角色由分组关系决定，不假定 3D/2D 命名。"""
    if not files:
        return {
            "prt_groups": [],
            "model_pool": [],
            "non_prt_file_indices": [],
            "has_prt": False,
            "prt_file_count": 0,
        }

    prt_indices = [i for i, f in enumerate(files) if f.get("media_type") == "prt"]
    if not prt_indices:
        return {
            "prt_groups": [],
            "model_pool": [],
            "non_prt_file_indices": list(range(len(files))),
            "has_prt": False,
            "prt_file_count": 0,
        }

    stems = _analyze_prt_indices(files, prt_indices)
    all_candidates = [(i, stems[i]) for i in prt_indices]

    groups: List[Dict[str, Any]] = []
    for i in prt_indices:
        if _is_only_attached(i, stems, prt_indices):
            continue
        model_indices = find_all_prefix_models(stems[i], all_candidates, exclude_index=i)
        model_names = [_entry_filename(files, mi) for mi in model_indices]
        groups.append(
            build_prt_group(
                drawing_file_index=i,
                drawing_filename=_entry_filename(files, i),
                model_file_indices=model_indices,
                model_filenames=model_names,
            )
        )

    groups = ensure_orphan_groups(files, groups)
    pool = [
        {"file_index": i, "filename": _entry_filename(files, i)}
        for i in unassigned_file_indices(files, groups)
    ]

    return {
        "prt_groups": groups,
        "model_pool": pool,
        "non_prt_file_indices": [i for i, f in enumerate(files) if f.get("media_type") != "prt"],
        "has_prt": len(prt_indices) > 0,
        "prt_file_count": len(prt_indices),
    }


def normalize_prt_groups(
    files: List[dict],
    groups: List[dict],
    *,
    excluded_indices: Optional[Sequence[int]] = None,
) -> List[dict]:
    """校验并规整前端提交的分组。"""
    excluded = [int(x) for x in (excluded_indices or []) if isinstance(x, int)]
    excluded_set = set(excluded)
    n = len(files)
    out: List[dict] = []
    for raw in groups or []:
        if not isinstance(raw, dict):
            continue
        di = raw.get("drawing_file_index")
        if di is None or not isinstance(di, int) or di < 0 or di >= n:
            continue
        if di in excluded_set:
            continue
        dfname = _entry_filename(files, di)
        indices: List[int] = []
        for mi in group_model_indices(raw):
            if (
                isinstance(mi, int)
                and 0 <= mi < n
                and mi != di
                and mi not in indices
            ):
                indices.append(mi)
        names = [_entry_filename(files, mi) for mi in indices]
        out.append(
            build_prt_group(
                group_id=str(raw.get("group_id") or uuid4().hex[:12]),
                drawing_file_index=di,
                drawing_filename=dfname,
                model_file_indices=indices,
                model_filenames=names,
            )
        )
    # 用户提交的分组为准；不在保存时自动补游离组（避免「删除分组」后模型又被成行）
    return out


def resolve_group_paths(files: List[dict], group: dict) -> tuple[str, List[str]]:
    """主文件路径 + 附属文件路径列表。"""
    di = int(group["drawing_file_index"])
    drawing_path = str(Path(files[di]["staged_path"]).expanduser().resolve())
    model_paths: List[str] = []
    for mi in group_model_indices(group):
        model_paths.append(str(Path(files[int(mi)]["staged_path"]).expanduser().resolve()))
    return drawing_path, model_paths


def model_pool_for_batch(
    files: List[dict],
    groups: List[dict],
    *,
    excluded_indices: Optional[Sequence[int]] = None,
) -> List[dict]:
    """未绑定到任何组的 PRT（可选模型池）。

    excluded 仅阻止其作为 2D 主文件自动/单独建组；解绑后仍可入池供他组选为 3D 模型。
    """
    return [
        {"file_index": i, "filename": _entry_filename(files, i)}
        for i in unassigned_file_indices(files, groups)
    ]
