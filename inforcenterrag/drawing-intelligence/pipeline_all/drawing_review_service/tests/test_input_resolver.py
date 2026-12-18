import pytest

from drawing_review_service.parse.input_resolver import parse_pages_spec


def test_parse_pages_spec_single():
    assert parse_pages_spec("1", 5) == [0]


def test_parse_pages_spec_all():
    assert parse_pages_spec("all", 3) == [0, 1, 2]


def test_parse_pages_spec_range():
    assert parse_pages_spec("1,3-5", 6) == [0, 2, 3, 4]


def test_parse_pages_spec_out_of_range():
    with pytest.raises(ValueError):
        parse_pages_spec("10", 3)
