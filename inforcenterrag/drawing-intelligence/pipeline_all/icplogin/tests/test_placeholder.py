"""icplogin Oracle 占位符。"""

from icplogin.db import _placeholder


def test_placeholder_by_db_kind() -> None:
    assert _placeholder("sqlserver") == "?"
    assert _placeholder("oracle") == ":1"
    assert _placeholder("mysql") == "%s"
