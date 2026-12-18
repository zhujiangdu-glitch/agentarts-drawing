import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.standards.map_rules import _slice_reference_images
from drawing_review_service.standards.models import ReferenceImage


def test_slice_reference_images_prefers_slice_label():
    refs = [
        ReferenceImage(path="/tmp/slice_assets/table.jpg", label="table"),
        ReferenceImage(path="/tmp/slices/s_01.jpg", label="slice"),
    ]
    out = _slice_reference_images(refs)
    assert len(out) == 1
    assert out[0].label == "slice"


def test_slice_reference_images_fallback_path():
    refs = [ReferenceImage(path="/data/slices/s_x.jpg", label="")]
    out = _slice_reference_images(refs)
    assert len(out) == 1


def test_slice_reference_images_empty_when_only_assets():
    refs = [ReferenceImage(path="/tmp/slice_assets/t.jpg", label="table")]
    assert _slice_reference_images(refs) == []
