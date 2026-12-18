"""PRT 分组规则单元测试。"""

from drawing_review_service.parse.prt_grouping import (
    auto_group_prt_files,
    ensure_orphan_groups,
    find_all_prefix_models,
    group_model_indices,
    is_proper_prefix,
    model_pool_for_batch,
    normalize_prt_groups,
    resolve_group_paths,
)


def _f(name: str) -> dict:
    return {
        "filename": name,
        "staged_path": f"/tmp/{name}",
        "media_type": "prt" if name.lower().endswith(".prt") else "pdf",
        "page_count": 1,
    }


def test_proper_prefix():
    assert is_proper_prefix("XXX", "XXX-dwg1")
    assert not is_proper_prefix("XXX-dwg1", "XXX")
    assert not is_proper_prefix("XXX", "XXX")


def test_all_prefix_models():
    cands = [(0, "XXX"), (1, "XXX_s_XXX"), (2, "XX")]
    assert find_all_prefix_models("XXX-dwg1", cands) == [0, 2]
    assert find_all_prefix_models("XXX_s_XXX-004-dwg1", cands) == [1, 0, 2]


def test_auto_group_dwg1_dwg2_share_model():
    files = [_f("XXX.prt"), _f("XXX-dwg1.prt"), _f("XXX-dwg2.prt")]
    meta = auto_group_prt_files(files)
    assert len(meta["prt_groups"]) == 2
    assert group_model_indices(meta["prt_groups"][0]) == [0]
    assert group_model_indices(meta["prt_groups"][1]) == [0]
    assert meta["model_pool"] == []
    assert "XXX.prt" not in [g["drawing_filename"] for g in meta["prt_groups"]]


def test_auto_group_multiple_models_no_limit():
    files = [_f("A.prt"), _f("AB.prt"), _f("AB-dwg1.prt")]
    meta = auto_group_prt_files(files)
    g = next(x for x in meta["prt_groups"] if x["drawing_filename"] == "AB-dwg1.prt")
    assert set(group_model_indices(g)) == {0, 1}


def test_auto_group_single_drawing_no_model():
    files = [_f("210300551_s_210300551-002-dwg1.prt")]
    meta = auto_group_prt_files(files)
    assert meta["has_prt"] is True
    assert len(meta["prt_groups"]) == 1
    assert group_model_indices(meta["prt_groups"][0]) == []
    assert meta["model_pool"] == []


def test_orphan_prt_becomes_standalone_row():
    files = [_f("Q215B0616TFDE_s_Q215B0616TFDE_001.prt")]
    meta = auto_group_prt_files(files)
    assert len(meta["prt_groups"]) == 1
    g = meta["prt_groups"][0]
    assert g["drawing_file_index"] == 0
    assert group_model_indices(g) == []
    primary, models = resolve_group_paths(files, g)
    assert primary.endswith("_001.prt")
    assert models == []


def test_no_prefix_relation_two_rows():
    files = [
        _f("Q215B0616TFDE_s_Q215B0616TFDE_001.prt"),
        _f("Q215B0616TFDE_s_Q215B0616TFDE-002-dwg1.prt"),
    ]
    meta = auto_group_prt_files(files)
    assert len(meta["prt_groups"]) == 2
    assert meta["model_pool"] == []


def test_mixed_non_prt():
    files = [
        {"filename": "a.png", "staged_path": "/tmp/a.png", "media_type": "image", "page_count": 1},
        _f("XXX.prt"),
        _f("XXX-dwg1.prt"),
    ]
    meta = auto_group_prt_files(files)
    assert meta["non_prt_file_indices"] == [0]
    assert len(meta["prt_groups"]) == 1
    assert meta["prt_groups"][0]["drawing_filename"] == "XXX-dwg1.prt"


def test_model_pool_for_batch():
    files = [_f("XXX.prt"), _f("XXX-dwg1.prt")]
    groups = auto_group_prt_files(files)["prt_groups"]
    pool = model_pool_for_batch(files, groups)
    assert pool == []


def test_ensure_orphan_groups_after_remove():
    files = [_f("XXX.prt"), _f("XXX-dwg1.prt")]
    groups = auto_group_prt_files(files)["prt_groups"]
    groups[0]["model_file_indices"] = []
    groups[0]["model_file_index"] = None
    out = ensure_orphan_groups(files, groups)
    orphan = next(g for g in out if g["drawing_filename"] == "XXX.prt")
    assert orphan["drawing_file_index"] == 0


def test_normalize_legacy_single_model():
    files = [_f("A.prt"), _f("A-dwg1.prt")]
    raw = [{"drawing_file_index": 1, "model_file_index": 0}]
    out = normalize_prt_groups(files, raw)
    assert group_model_indices(out[0]) == [0]


def test_delete_group_excludes_drawing_only():
    files = [_f("XXX.prt"), _f("XXX-dwg1.prt")]
    # 用户删除 dwg1 组：2D(1) 排除单独建组；解绑文件（含原 2D）仍可入模型池
    out = normalize_prt_groups(files, [], excluded_indices=[1])
    assert out == []
    pool = model_pool_for_batch(files, out, excluded_indices=[1])
    assert pool == [
        {"file_index": 0, "filename": "XXX.prt"},
        {"file_index": 1, "filename": "XXX-dwg1.prt"},
    ]


def test_excluded_drawing_can_attach_as_model():
    files = [_f("M.prt"), _f("A-dwg1.prt"), _f("B-dwg1.prt")]
    raw = [{"drawing_file_index": 1, "model_file_indices": [2]}]
    out = normalize_prt_groups(files, raw, excluded_indices=[2])
    assert len(out) == 1
    assert out[0]["drawing_file_index"] == 1
    assert group_model_indices(out[0]) == [2]


def test_ensure_orphan_respects_excluded():
    files = [_f("XXX.prt"), _f("XXX-dwg1.prt")]
    groups = [{"drawing_file_index": 1, "model_file_indices": [], "drawing_filename": "XXX-dwg1.prt"}]
    groups[0]["model_file_index"] = None
    out = ensure_orphan_groups(files, groups, excluded_indices=[0])
    assert len(out) == 1
    assert out[0]["drawing_file_index"] == 1
