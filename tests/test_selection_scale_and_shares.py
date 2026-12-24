"""What the shipped recipes rank by, the weight of quality, and K shared over quotas."""

import numpy as np
import pytest

from lookbook import registry
from lookbook.__main__ import RECIPES
from lookbook.base import Annotation
from lookbook.manifest import put_annotation
from lookbook.selectors.quota import QuotaSelector, _share_out
from lookbook.selectors.submodular import FacilityLocation, _on_unit_scale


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


def test_the_unit_scale_of_odd_values():
    inf, nan = float("inf"), float("nan")
    scaled = _on_unit_scale([10, 20, inf, -inf, nan, None, "", {}]).tolist()
    assert scaled == [0.5, 1, 1, 0, 0, 0, 0, 0]
    assert _on_unit_scale([0.5, 1.0000001]).tolist() == pytest.approx([0.5, 1])
    assert _on_unit_scale([300, None]).tolist() == [1, 0]


@pytest.mark.parametrize("recipe", ["diverse", "diverse_clip"])
def test_the_diverse_recipes_take_the_sharper_frame_of_each_scene(recipe):
    """Of the last scene too, whose frames are all softer than the others."""
    kwargs = RECIPES[recipe]["selector"][1]
    rng = np.random.default_rng(0)
    scenes = np.eye(5)
    refs, manifest = _images(kwargs["quality_metric_id"], [])
    embeddings = {}
    for frame in range(8):
        for scene in range(5):
            ref = _Ref(f"{scene}-{frame}")
            refs.append(ref)
            vector = scenes[scene] + rng.normal(0, 0.01, 5)
            embeddings[ref.image_id] = vector
            quality = (0.9 if frame == 6 else 0.6) - (0.4 if scene == 4 else 0)
            annotation = Annotation(
                image_id=ref.image_id,
                metric_id=kwargs["quality_metric_id"],
                value=quality,
            )
            put_annotation(manifest, annotation)
    kept = FacilityLocation(**kwargs).select(
        refs, manifest, 5, {"embeddings": embeddings}
    )
    assert sorted(_ids(kept)) == [f"{scene}-6" for scene in range(5)]


def test_a_metric_in_0_to_1_is_used_as_it_is():
    """The more central image wins by 0.5; quality would by 1 if it were spread."""
    refs, manifest = _images("q", [0.3, 0.5, 0.3])
    selector = FacilityLocation(quality_metric_id="q", weight_quality=1.0)
    vectors = [[1, 0, 0], [0, 1, 0], [0.5, 0, 0.75**0.5]]
    embeddings = dict(zip(_ids(refs), vectors))
    kept = selector.select(refs, manifest, 1, {"embeddings": embeddings})
    assert _ids(kept) != ["img1"]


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


def test_no_bin_loses_by_a_larger_k():
    before = dict.fromkeys(PERSON, 0)
    for k in range(1, 23):
        shares = _share_out(k, PERSON)
        assert sum(shares.values()) == min(k, 20)
        assert all(before[b] <= shares[b] <= PERSON[b] for b in PERSON)
        assert k < len(PERSON) or min(shares.values()) >= 1
        before = shares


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
    assert _bins_kept(["c"] + ["a"] * 9, {"c": 1, "a": 8}, 3) == ["c", "a", "a"]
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
