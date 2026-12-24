"""Interactive rounds, what is kept on disk between runs, and derived scores."""

import numpy as np
import pytest
from PIL import Image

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
from lookbook.scorers.person import MockFaceDetect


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
    stores = get_stores(
        images_store={}, manifest_store={}, runs_store={}, embeddings={}
    )
    curate([ref], k=1, scorer_ids=everything, stores=stores)
    expected = stores.manifest[(ref.image_id, "technical_quality")].value
    assert score(ref, metric_id="technical_quality") == expected


def test_a_scorer_is_read_under_the_metric_it_writes(photos):
    assert score(photos[0], metric_id="mock_face")["n_faces"] == 1


def test_an_input_that_is_there_is_used_and_no_mock_is_made_up(photos, monkeypatch):
    real = registry.scorers.get("insightface")
    called = []
    monkeypatch.setattr(type(real), "score", lambda self, ref, m: called.append(1))
    stores = get_stores(
        images_store={}, manifest_store={}, runs_store={}, embeddings={}
    )
    score(photos[0], metric_id="mock_face", stores=stores)
    assert score(photos[0], metric_id="face_area", stores=stores)["fraction"] > 0.3
    assert not called
    assert score(photos[0], metric_id="face_area")["size_bin"] == "no_face"
    assert called == [1]


def test_a_derived_score_follows_its_inputs(photos):
    stores = get_stores(
        images_store={}, manifest_store={}, runs_store={}, embeddings={}
    )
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
    assert MockFaceDetect().config_hash != first.config_hash


def test_http_gives_and_keeps_the_same_score(photos, tmp_path):
    stores = get_stores(root=str(tmp_path / "data"))
    http.reset_stores(stores)
    try:
        path = photos[0].path
        answer = http.score_image(source_path=path, metric_id="technical_quality")
        assert answer["value"] == score(photos[0], metric_id="technical_quality")
        face = http.score_image(source_path=path, metric_id="mock_face")
        assert (face["metric_id"], face["value"]["n_faces"]) == ("mock_face", 1)
    finally:
        http.reset_stores(None)
