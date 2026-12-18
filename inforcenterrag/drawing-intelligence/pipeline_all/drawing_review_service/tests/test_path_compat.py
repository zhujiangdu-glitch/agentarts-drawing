from pathlib import Path

from drawing_review_service.path_compat import (
    extract_examples_relpath,
    migrate_rule_example_paths,
    normalize_api_paths,
    remap_stored_path,
    resolve_example_img_path,
    resolve_serve_path,
    to_stored_example_path,
)


def test_remap_stored_path_across_prefix(tmp_path: Path) -> None:
    data_dir = tmp_path / "drawing_review_service" / "data"
    staging = data_dir / "staging" / "page.png"
    staging.parent.mkdir(parents=True)
    staging.write_bytes(b"png")

    legacy = f"/home/user/old/Langchain/pipeline_all/drawing_review_service/data/staging/page.png"
    pipeline_root = tmp_path / "pipeline_all"
    got = remap_stored_path(legacy, data_dir=data_dir, pipeline_root=pipeline_root)
    assert got == str(staging.resolve())


def test_resolve_serve_path_allowed_root(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    f = data_dir / "jobs" / "a.png"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x")
    pipeline_root = tmp_path / "pipeline_all"

    legacy = f"/old/pipeline_all/drawing_review_service/data/jobs/a.png"
    p = resolve_serve_path(
        legacy,
        data_dir=data_dir,
        pipeline_root=pipeline_root,
        allowed_roots=[data_dir.resolve()],
    )
    assert p == f.resolve()


def test_normalize_api_paths_nested() -> None:
    data_dir = Path("/app/pipeline_all/drawing_review_service/data")
    pipeline_root = Path("/app/pipeline_all")
    payload = {
        "image_path": "/home/ht/lmz/code/Langchain/pipeline_all/drawing_review_service/data/x.png",
        "few_shot_examples": {"positive": [{"img_path": "/home/ht/x.png", "description": "d"}]},
        "meta": {"version": 1},
    }
    out = normalize_api_paths(payload, data_dir=data_dir, pipeline_root=pipeline_root)
    assert out["image_path"].endswith("drawing_review_service/data/x.png")
    assert out["few_shot_examples"]["positive"][0]["img_path"].endswith("x.png")
    assert out["meta"]["version"] == 1


def test_extract_and_resolve_legacy_absolute_without_permission(tmp_path: Path) -> None:
    rules_dir = tmp_path / "rules"
    local = rules_dir / "_examples" / "rid" / "positive" / "a.png"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"img")

    legacy = (
        "/home/ht/lmz/code/Langchain/pipeline_all/drawing_review_service/data/"
        "rules/_examples/rid/positive/a.png"
    )
    assert extract_examples_relpath(legacy) == "_examples/rid/positive/a.png"
    assert to_stored_example_path(legacy, rules_dir=rules_dir) == "_examples/rid/positive/a.png"
    got = resolve_example_img_path(legacy, rules_dir=rules_dir)
    assert got == str(local.resolve())


def test_resolve_relative_examples_path(tmp_path: Path) -> None:
    rules_dir = tmp_path / "rules"
    local = rules_dir / "_examples" / "rid" / "negative" / "b.png"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"img")
    got = resolve_example_img_path("_examples/rid/negative/b.png", rules_dir=rules_dir)
    assert got == str(local.resolve())


def test_migrate_rule_example_paths(tmp_path: Path) -> None:
    import json

    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    local = rules_dir / "_examples" / "r1" / "positive" / "x.png"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"x")
    rule_path = rules_dir / "r1.json"
    rule_path.write_text(
        json.dumps(
            {
                "rule_id": "r1",
                "few_shot_examples": {
                    "positive": [
                        {
                            "img_path": (
                                "/home/ht/lmz/x/drawing_review_service/data/rules/"
                                "_examples/r1/positive/x.png"
                            ),
                            "description": "d",
                        }
                    ],
                    "negative": [],
                    "reference": [],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    stats = migrate_rule_example_paths(rules_dir)
    assert stats["updated_rules"] == 1
    assert stats["updated_paths"] == 1
    data = json.loads(rule_path.read_text(encoding="utf-8"))
    assert data["few_shot_examples"]["positive"][0]["img_path"] == "_examples/r1/positive/x.png"
