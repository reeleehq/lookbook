"""What the shipped recipes rank by, the weight of quality, and K shared over quotas."""

import numpy as np
import pytest

from lookbook import registry
from lookbook.__main__ import RECIPES
from lookbook.base import Annotation
from lookbook.manifest import put_annotation
from lookbook.selectors.quota import QuotaSelector
from lookbook.selectors.submodular import FacilityLocation


class _Ref:
    def __init__(self, image_id):
        self.image_id = image_id


def _images(metric_id, values):
    """One ref per value, and a manifest with that value under ``metric_id``."""
    manifest, refs = {}, []
    for i, value in enumerate(values):
        refs.append(_Ref(f"img{i}"))
        annotation = Annotation(image_id=f"img{i}", metric_id=metric_id, value=value)
        put_annotation(manifest, annotation)
    return refs, manifest


def _ids(refs):
    return [r.image_id for r in refs]


# Two scenes: four sharp frames of one, two softer frames of the other.
SCENES = np.array([[1, 0], [1, 0.01], [1, 0.02], [1, 0.03], [0, 1], [0.01, 1]])
BLUR = [2000, 1900, 1800, 1700, 120, 110]


def _pick(values, k, **kwargs):
    refs, manifest = _images("q", values)
    selector = FacilityLocation(quality_metric_id="q", **kwargs)
    embeddings = dict(zip(_ids(refs), SCENES))
    return _ids(selector.select(refs, manifest, k, {"embeddings": embeddings}))


def test_a_raw_metric_does_not_drown_the_variety():
    kept = _pick(BLUR, 2, weight_quality=0.05)
    assert {"img4", "img5"} & set(kept)


def test_quality_still_decides_among_near_equals():
    assert _pick(BLUR, 1, weight_quality=0.5) == ["img0"]
    assert _pick(BLUR[::-1], 2, weight_quality=0.5)[0] == "img3"


def test_the_unit_of_a_metric_does_not_matter():
    thousandths = [b / 1000 for b in BLUR]
    for k in range(1, 7):
        in_units = _pick(BLUR, k, weight_quality=0.3)
        assert _pick(thousandths, k, weight_quality=0.3) == in_units


def test_a_metric_in_0_to_1_is_used_as_it_is():
    refs, manifest = _images("q", [0.50, 0.52])
    selector = FacilityLocation(quality_metric_id="q", weight_quality=1.0)
    # the second is a little better, the first a little more central
    embeddings = {"img0": [1.0, 0.0], "img1": [1.0, 0.0]}
    assert _ids(selector.select(refs, manifest, 1, {"embeddings": embeddings})) == [
        "img1"
    ]


@pytest.mark.parametrize("values", [[None] * 6, [300] * 6, [None, 300, 5, 7, 9, 11]])
def test_missing_and_equal_values(values):
    assert len(_pick(values, 3, weight_quality=0.3)) == 3


def _bins_kept(bins, quotas, k, **kwargs):
    refs, manifest = _images("bin", bins)
    for i, ref in enumerate(refs):
        annotation = Annotation(image_id=ref.image_id, metric_id="q", value=-i)
        put_annotation(manifest, annotation)
    inner = {"metric_id": "q"}
    selector = QuotaSelector(bin_metric_id="bin", inner_overrides=inner, **kwargs)
    kept = selector.select(refs, manifest, k, {"quotas": quotas})
    of = dict(zip(_ids(refs), bins))
    return [of[i] for i in _ids(kept)]


PERSON = {
    "front": 8,
    "three_quarter": 4,
    "three_quarter_left": 4,
    "profile": 2,
    "profile_left": 2,
}


def test_a_small_k_is_shared_over_the_bins():
    pool = [label for label in PERSON for _ in range(10)]
    kept = _bins_kept(pool, PERSON, 8)
    assert {label: kept.count(label) for label in PERSON} == {
        "front": 3,
        "three_quarter": 2,
        "three_quarter_left": 1,
        "profile": 1,
        "profile_left": 1,
    }


def test_all_quotas_are_met_when_k_allows():
    pool = [label for label in PERSON for _ in range(10)]
    kept = _bins_kept(pool, PERSON, 20)
    assert {label: kept.count(label) for label in PERSON} == PERSON


@pytest.mark.parametrize("strict", [True, False])
def test_a_bin_with_few_images_leaves_its_share_to_the_others(strict):
    pool = ["front"] * 10 + ["profile"]
    kept = _bins_kept(pool, {"front": 8, "profile": 8, "back": 4}, 6, strict=strict)
    assert sorted(kept) == ["front"] * 5 + ["profile"]


def test_k_smaller_than_the_number_of_bins():
    kept = _bins_kept(["a", "b", "c", "c"], {"a": 1, "b": 1, "c": 2}, 1)
    assert kept == ["c"]


@pytest.mark.parametrize("name", sorted(RECIPES))
def test_a_recipe_computes_what_it_ranks_by(name):
    recipe = RECIPES[name]
    computed = {registry.scorers.get(s).metric_id for s in recipe["scorers"]}
    selector = recipe["selector"]
    kwargs = {} if isinstance(selector, str) else selector[1]
    chosen = registry.selectors.get(
        selector if isinstance(selector, str) else selector[0]
    )
    field = "metric_id" if chosen.selector_id == "top_k" else "quality_metric_id"
    assert kwargs.get(field, getattr(chosen, field)) in computed
