"""API Key 轮询测试。"""

from drawing_review_service.config.token_pool import (
    ApiTokenEntry,
    merge_api_token_entries,
    merge_api_tokens,
    normalize_bearer_token,
    parse_api_token_yaml_item,
    pick_token_for_attempt,
    select_api_token_by_time,
    select_api_token_entry_by_time,
    token_id_for_attempt,
)


def test_normalize_bearer_token():
    assert normalize_bearer_token("sk-abc") == "Bearer sk-abc"
    assert normalize_bearer_token("Bearer sk-abc") == "Bearer sk-abc"


def test_parse_api_token_yaml_item_with_id():
    entry = parse_api_token_yaml_item({"id": "prod-a", "token": "sk-x"}, default_id="key-1")
    assert entry == ApiTokenEntry(token_id="prod-a", token="Bearer sk-x")


def test_merge_api_tokens_dedup():
    tokens = merge_api_tokens(
        env_keys=(),
        yaml_tokens=["sk-a", "Bearer sk-b", "sk-a"],
        single_yaml="",
    )
    assert tokens == ["Bearer sk-a", "Bearer sk-b"]


def test_merge_api_token_entries_preserves_ids():
    entries = merge_api_token_entries(
        env_keys=(),
        yaml_tokens=[
            {"id": "a", "token": "sk-1"},
            {"id": "b", "token": "sk-2"},
            {"id": "dup", "token": "sk-1"},
        ],
        single_yaml="",
    )
    assert [(e.token_id, e.token) for e in entries] == [
        ("a", "Bearer sk-1"),
        ("b", "Bearer sk-2"),
    ]


def test_select_api_token_by_time_cycles(monkeypatch):
    entries = [ApiTokenEntry(f"key-{i}", f"Bearer k{i}") for i in range(6)]
    tokens = [e.token for e in entries]
    monkeypatch.setattr("drawing_review_service.config.token_pool.time.time", lambda: 1000)
    assert select_api_token_by_time(tokens) == "Bearer k4"
    assert select_api_token_entry_by_time(entries).token_id == "key-4"
    monkeypatch.setattr("drawing_review_service.config.token_pool.time.time", lambda: 1001)
    assert select_api_token_by_time(tokens) == "Bearer k5"


def test_token_id_for_attempt_rotate():
    entries = [ApiTokenEntry(f"key-{i + 1}", f"Bearer k{i}") for i in range(6)]
    base_idx = 5
    assert token_id_for_attempt(entries, 0, rotate_on_retry=True, base_idx=base_idx) == "key-6"
    assert token_id_for_attempt(entries, 1, rotate_on_retry=True, base_idx=base_idx) == "key-1"
    assert token_id_for_attempt(entries, 2, rotate_on_retry=True, base_idx=base_idx) == "key-2"


def test_retry_rotation_stable_across_sleep_interval():
    """interval_sec=5 且 6 把 key 时，旧算法会因 time 前进抵消 attempt；base_idx 应稳定轮换。"""
    entries = [ApiTokenEntry(f"key-{i + 1}", f"Bearer k{i}") for i in range(6)]
    base_idx = 5
    ids = [
        pick_token_for_attempt(entries, i, rotate_on_retry=True, base_idx=base_idx).token_id
        for i in range(4)
    ]
    assert ids == ["key-6", "key-1", "key-2", "key-3"]
