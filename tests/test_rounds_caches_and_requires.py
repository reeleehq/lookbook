"""Interactive rounds, what is kept on disk between runs, and derived scores."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from PIL import Image

from lookbook.base import Annotation
from lookbook import (
    InteractiveDecision,
    PathImageRef,
    curate,
    curate_interactive,
    get_stores,
    http,
    registry,
    score,
)


@pytest.fixture
def photos(tmp_path):
    """Four different pictures, and a copy of the first under another name."""
    folder = tmp_path / "photos"
    folder.mkdir()
    rng = np.random.default_rng(0)
    refs = []
    for i in range(4):
        pixels = rng.integers(0, 255, (64, 96, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / f"{i}.png")
        refs.append(PathImageRef(path=str(folder / f"{i}.png")))
    return refs


class _Named:
    """A picture under an id of its own, as two files with the same bytes have."""

    def __init__(self, ref, image_id):
        self._ref, self.image_id = ref, image_id

    def open(self):
        return self._ref.open()

    def bytes(self):
        return self._ref.bytes()


def _in_memory(**stores):
    empty = {"images_store": {}, "manifest_store": {}, "runs_store": {}}
    return get_stores(**{**empty, "embeddings": {}, **stores})


def _ids(refs):
    return [r.image_id for r in refs]


DEDUP = {
    "scorer_ids": ("random_score", "file_hash"),
    "filter_ids": ("no_exact_duplicate",),
}


def test_the_rounds_go_on_with_a_duplicate_filter(photos):
    shown = []

    def keep_the_first(refs, info):
        shown.append(_ids(refs))
        return InteractiveDecision(keep=(refs[0].image_id,))

    result = curate_interactive(
        photos, on_decision=keep_the_first, k=4, present=2, **DEDUP
    )
    assert sorted(_ids(result.kept)) == sorted(_ids(photos))
    assert result.report["rounds"] == len(shown) == 4


@pytest.mark.parametrize("verdict", ["keep", "reject"])
def test_the_duplicate_of_a_decided_image_is_not_shown(photos, verdict):
    twin = _Named(photos[0], "twin")
    shown = []

    def decide(refs, info):
        shown.extend(_ids(refs))
        return InteractiveDecision(**{verdict: tuple(_ids(refs))})

    pool = [*photos, twin]
    result = curate_interactive(pool, on_decision=decide, k=9, present=1, **DEDUP)
    assert sorted(shown) == sorted(_ids(photos))
    assert result.report["rounds"] == 4


def test_nothing_is_scored_twice_over_the_rounds(photos, monkeypatch):
    scored = []
    scorer = type(registry.scorers.get("random_score"))
    original = scorer.score

    def counting(self, ref, manifest):
        scored.append(ref.image_id)
        return original(self, ref, manifest)

    monkeypatch.setattr(scorer, "score", counting)
    decisions = [
        InteractiveDecision(),
        InteractiveDecision(),
        InteractiveDecision(stop=True),
    ]
    curate_interactive(photos, on_decision=decisions, k=2, present=2)
    assert sorted(scored) == sorted(_ids(photos))


def test_it_ends_when_the_filters_let_nothing_through(photos):
    calls = []
    result = curate_interactive(
        photos,
        on_decision=lambda refs, info: calls.append(refs) or InteractiveDecision(),
        k=2,
        scorer_ids=("random_score", "resolution"),
        filter_ids=(("min_resolution", {"min_long_side": 5000}),),
    )
    assert (calls, result.kept, result.report["rounds"]) == ([], [], 0)


def test_embeddings_are_there_for_the_next_run(photos, tmp_path, monkeypatch):
    root = str(tmp_path / "data")
    embedder = type(registry.embedders.get("mock"))
    embedded, original = [], embedder.embed

    def counting(self, ref):
        embedded.append(ref.image_id)
        return original(self, ref)

    monkeypatch.setattr(embedder, "embed", counting)
    kept = []
    for _ in range(2):  # new stores each time, as in a new process
        result = curate(
            photos,
            k=2,
            embedder_ids=("mock",),
            selector_id=("facility_location", {"embedding_space": "mock"}),
            stores=get_stores(root=root),
        )
        kept.append(_ids(result.kept))
    assert sorted(embedded) == sorted(_ids(photos))
    assert kept[0] == kept[1]


def test_a_derived_score_has_its_inputs(photos):
    ref = photos[0]
    everything = ("blur", "exposure", "resolution", "technical_quality")
    stores = _in_memory()
    curate([ref], k=1, scorer_ids=everything, stores=stores)
    expected = stores.manifest[(ref.image_id, "technical_quality")].value
    assert score(ref, metric_id="technical_quality") == expected


def test_a_scorer_is_read_under_the_metric_it_writes(photos):
    assert score(photos[0], metric_id="mock_face")["n_faces"] == 1


def test_an_input_that_is_there_is_used_and_no_mock_is_made_up(photos, monkeypatch):
    real = registry.scorers.get("insightface")
    called = []
    monkeypatch.setattr(type(real), "score", lambda self, ref, m: called.append(1))
    stores = _in_memory()
    score(photos[0], metric_id="mock_face", stores=stores)
    assert score(photos[0], metric_id="face_area", stores=stores)["fraction"] > 0.3
    assert not called
    assert score(photos[0], metric_id="face_area")["size_bin"] == "no_face"
    assert called == [1]


def test_a_derived_score_follows_its_inputs(photos):
    stores = _in_memory()
    ref = photos[0]
    key = (ref.image_id, "face_area")

    def run(detector):
        scorers = ("resolution", detector, "face_area", "face_quality")
        curate([ref], k=1, scorer_ids=scorers, stores=stores)
        return stores.manifest[key]

    first = run("mock_face")
    assert run("mock_face") is first  # nothing changed: not computed again
    assert first.value["size_bin"] != "no_face"
    assert run(("mock_face", {"simulate_no_face": True})).value["size_bin"] == "no_face"
    assert stores.manifest[(ref.image_id, "face_quality")].value == 0.0


def test_a_derived_score_of_an_older_manifest_is_kept(photos):
    ref = photos[0]
    stores = _in_memory()
    faces = ("resolution", "mock_face", "face_area")
    curate([ref], k=1, scorer_ids=faces, stores=stores)
    key = (ref.image_id, "face_area")
    bare = registry.scorers.get("face_area").config_hash
    old = stores.manifest[key] = replace(stores.manifest[key], config_hash=bare)
    curate([ref], k=1, scorer_ids=faces, stores=stores)
    assert stores.manifest[key] is old
    box = (ref.image_id, "face_box")  # detected again since
    later = old.timestamp + timedelta(minutes=1)
    stores.manifest[box] = replace(stores.manifest[box], timestamp=later)
    curate([ref], k=1, scorer_ids=faces, stores=stores)
    assert stores.manifest[key] is not old


def test_an_input_put_by_hand_or_made_otherwise_is_used(photos):
    ref = photos[0]
    stores = _in_memory()
    curate(
        [ref], k=1, scorer_ids=(("blur", {"max_side": 16}), "exposure"), stores=stores
    )
    key = (ref.image_id, "blur")
    by_hand = stores.manifest[key] = replace(stores.manifest[key], value=0.0)
    blurred = score(ref, metric_id="technical_quality", stores=stores)
    assert stores.manifest[key] is by_hand
    assert blurred < score(ref, metric_id="technical_quality")


def test_the_inputs_of_the_inputs_are_made_too(photos, monkeypatch):
    box = registry.scorers.get("mock_face").score(photos[0], {})
    real = type(registry.scorers.get("insightface"))
    monkeypatch.setattr(real, "score", lambda self, ref, manifest: box)
    stores = _in_memory()
    assert score(photos[0], metric_id="face_quality", stores=stores) > 0
    made = {metric_id for _, metric_id in stores.manifest}
    assert {"face_area", "resolution"} <= made  # `resolution` is read by `face_area`


def test_a_derived_input_made_otherwise_is_used(photos):
    ref = photos[0]
    stores = _in_memory()
    faces = ("resolution", "mock_face", "face_area")
    curate([ref], k=1, scorer_ids=faces, stores=stores)
    key = (ref.image_id, "face_area")
    small = {**stores.manifest[key].value, "fraction": 0.01}
    by_hand = replace(stores.manifest[key], value=small, config_hash="by-hand")
    stores.manifest[key] = by_hand
    score(ref, metric_id="face_quality", stores=stores)
    assert stores.manifest[key] is by_hand


def test_a_derived_input_is_made_again_when_its_own_input_changed(photos):
    ref = photos[0]
    stores = _in_memory()
    faces = ("resolution", "mock_face", "face_area")
    curate([ref], k=1, scorer_ids=faces, stores=stores)
    assert score(ref, metric_id="face_quality", stores=stores) > 0
    no_face = ("mock_face", {"simulate_no_face": True})
    curate([ref], k=1, scorer_ids=(no_face,), stores=stores)
    assert score(ref, metric_id="face_quality", stores=stores) == 0
    assert stores.manifest[(ref.image_id, "face_area")].value["size_bin"] == "no_face"


def test_a_derived_score_without_its_inputs_is_not_kept(photos):
    """An older version could store one: a quality of 0 for want of a face."""
    ref = photos[0]
    stores = _in_memory()
    curate([ref], k=1, scorer_ids=("resolution", "mock_face"), stores=stores)
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    for key, annotation in list(stores.manifest.items()):
        stores.manifest[key] = replace(annotation, timestamp=hour_ago)
    stores.manifest[(ref.image_id, "face_quality")] = Annotation(
        ref.image_id,
        "face_quality",
        0.0,
        config_hash=registry.scorers.get("face_quality").config_hash,
        timestamp=hour_ago + timedelta(minutes=1),
    )
    assert score(ref, metric_id="face_quality", stores=stores) > 0


@pytest.mark.parametrize("zone", [None, timezone.utc])
def test_an_input_as_old_as_the_older_value(photos, zone):
    ref = photos[0]
    stores = _in_memory()
    faces = ("resolution", "mock_face", "face_area")
    curate([ref], k=1, scorer_ids=faces, stores=stores)
    now = datetime.now(zone)
    bare = registry.scorers.get("face_area").config_hash
    for metric_id in ("resolution", "face_box", "face_area"):
        key = (ref.image_id, metric_id)
        stores.manifest[key] = replace(stores.manifest[key], timestamp=now)
    old = stores.manifest[key] = replace(stores.manifest[key], config_hash=bare)
    curate([ref], k=1, scorer_ids=faces, stores=stores)
    assert stores.manifest[key] is old


def test_the_detector_registered_last_is_used(photos, monkeypatch):
    class MyDetector:
        metric_id, cost_tier, requires, config_hash = "face_box", 0, (), "mine"

        def score(self, ref, manifest):
            return registry.scorers.get("mock_face").score(ref, manifest)

    monkeypatch.setitem(registry.scorers._items, "my_detector", MyDetector())
    assert score(photos[0], metric_id="face_area")["fraction"] > 0.3


def test_a_mock_is_given_mocks(photos):
    assert score(photos[0], metric_id="mock_head_pose") is not None


def test_spaces_that_keep_a_copy(photos):
    class Copying(dict):
        def __setitem__(self, space_id, space):
            super().__setitem__(space_id, dict(space))

    stores = _in_memory(embeddings=Copying())
    result = curate(
        photos,
        k=2,
        embedder_ids=("mock",),
        selector_id=("facility_location", {"embedding_space": "mock"}),
        stores=stores,
    )
    assert len(result.kept) == 2 and len(stores.embeddings["mock"]) == len(photos)


def test_each_space_has_a_folder_and_ids_may_be_paths(photos, tmp_path, monkeypatch):
    stores = get_stores(root=str(tmp_path), manifest_store={})
    mock = type(registry.embedders.get("mock"))
    monkeypatch.setattr(mock, "embed", lambda self, ref: [np.float32(1), np.float32(2)])
    curate([_Named(photos[0], "shots/0")], k=1, embedder_ids=("mock",), stores=stores)
    assert len(list((tmp_path / "embeddings" / "mock").iterdir())) == 1
    again = get_stores(root=str(tmp_path)).embeddings["mock"]
    assert dict(again.items()) == {"shots/0": [1.0, 2.0]}
    long = "\u56fe" * 60
    again[long] = again[".."] = [1.0]
    again[".hidden"] = [1.0]
    assert set(again) == {"shots/0", long, "..", ".hidden"}
    assert again[".hidden"] == [1.0]


def test_embeddings_on_disk_are_found_without_the_embedder(photos, tmp_path):
    root = str(tmp_path)
    curate(photos, k=2, embedder_ids=("mock",), stores=get_stores(root=root))
    by_variety = ("facility_location", {"embedding_space": "mock"})
    result = curate(photos, k=2, selector_id=by_variety, stores=get_stores(root=root))
    assert len(result.kept) == 2


def test_http_gives_and_keeps_the_same_score(photos, tmp_path):
    stores = get_stores(root=str(tmp_path / "data"))
    http.reset_stores(stores)
    try:
        path = photos[0].path
        answer = http.score_image(source_path=path, metric_id="technical_quality")
        assert answer["value"] == score(photos[0], metric_id="technical_quality")
        face = http.score_image(source_path=path, metric_id="mock_face")
        assert (face["metric_id"], face["value"]["n_faces"]) == ("mock_face", 1)
        kept = stores.manifest[(photos[0].image_id, "technical_quality")]
        assert kept.value == answer["value"]
    finally:
        http.reset_stores(None)


@pytest.mark.parametrize("left_before", [False, True])
@pytest.mark.parametrize("on_disk", [False, True])
def test_the_vectors_of_the_caller_win(photos, tmp_path, left_before, on_disk):
    stores = get_stores(root=str(tmp_path)) if on_disk else _in_memory()
    if left_before:
        if not on_disk:
            stores.embeddings["mine"] = {}
        for ref in photos:
            stores.embeddings["mine"][ref.image_id] = [1.0, 0.0]
    # the first two are alike, and so are the last two
    vectors = {
        ref.image_id: np.eye(2)[i // 2] + [0, 0.01 * i] for i, ref in enumerate(photos)
    }
    given = {"embeddings": vectors}
    by_variety = ("facility_location", {"embedding_space": "mine"})
    kept = curate(
        photos, k=2, selector_id=by_variety, constraints=given, stores=stores
    ).kept
    first, second = (_ids(photos).index(image_id) // 2 for image_id in _ids(kept))
    assert first != second
