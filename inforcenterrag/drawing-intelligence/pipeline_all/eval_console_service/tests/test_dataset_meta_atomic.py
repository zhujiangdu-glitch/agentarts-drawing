"""dataset.json 原子写 + Extra data 自愈。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from eval_console_service.datasets import DatasetStore


def test_write_meta_atomic_and_concurrent(tmp_path: Path) -> None:
    store = DatasetStore(tmp_path)
    root = tmp_path / "ds1"
    root.mkdir()
    store._write_meta(
        root,
        {
            "dataset_id": "ds1",
            "drawings": [{"drawing_id": "a", "rule_ids": []}],
            "updated_at": "t0",
        },
    )

    errors: list[BaseException] = []

    def worker(i: int) -> None:
        try:
            for n in range(40):

                def mut(meta: dict, _i=i, _n=n) -> bool:
                    drawings = list(meta.get("drawings") or [])
                    if not drawings:
                        drawings = [{"drawing_id": "a", "rule_ids": []}]
                    rids = list(drawings[0].get("rule_ids") or [])
                    rid = f"r{_i}_{_n}"
                    if rid not in rids:
                        rids.append(rid)
                        drawings[0]["rule_ids"] = rids
                    meta["drawings"] = drawings
                    meta["updated_at"] = f"t{_i}_{_n}"
                    return True

                store._update_meta(root, mut)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    meta = json.loads((root / "dataset.json").read_text(encoding="utf-8"))
    assert isinstance(meta, dict)
    rids = (meta["drawings"][0].get("rule_ids") or [])
    assert len(rids) == len(set(rids)) == 6 * 40


def test_read_meta_heals_extra_data(tmp_path: Path) -> None:
    store = DatasetStore(tmp_path)
    root = tmp_path / "ds2"
    root.mkdir()
    good = {"dataset_id": "ds2", "drawings": [], "updated_at": "t0"}
    text = json.dumps(good, ensure_ascii=False, indent=2) + "\n"
    # 模拟并发写残留尾部
    (root / "dataset.json").write_text(text + '度头.png"\n    }\n  ]\n}\n', encoding="utf-8")

    loaded = store._read_meta(root)
    assert loaded == good

    def noop(meta: dict) -> bool:
        return False

    # Extra data 时即使 mutator 无改动也会写回干净文件
    store._update_meta(root, noop)
    raw = (root / "dataset.json").read_text(encoding="utf-8")
    json.loads(raw)
    assert "度头" not in raw
