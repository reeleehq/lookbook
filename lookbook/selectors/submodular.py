"""Submodular selectors over embedding spaces.

Phase 2 ships a greedy facility-location selector implemented in pure
numpy. It's the right default for "best K from N" when diversity matters:

  f(S) = sum over y in V of max over x in S of similarity(x, y)
       + alpha * sum over x in S of quality(x)     # quality on a 0..1 scale

The greedy algorithm gives a (1 - 1/e) ≈ 0.63 approximation guarantee.
For typical curation sizes (N ≤ 1000, K ≤ 50), pure numpy is fast enough
and avoids the `apricot` dependency. For larger pools, swap in `apricot`'s
optimized lazy-greedy via the same Selector protocol.

Embeddings are not read from the manifest directly. The pipeline pre-fetches
them from `stores.embeddings[space_id]` and passes them via
`constraints["embeddings"]` as a `dict[image_id, np.ndarray]`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from lookbook.base import ImageRef, Manifest
from lookbook.manifest import value_of
from lookbook.registry import selectors


def _on_unit_scale(values: list) -> np.ndarray:
    """``values`` on a 0..1 scale; a missing one counts as 0.

    Values that are all in 0..1 are kept. Otherwise (a raw ``blur`` has no upper bound)
    all are spread over 0..1, the lowest at 0 and the highest at 1.

    >>> _on_unit_scale([0.25, None, 0.75]).tolist()
    [0.25, 0.0, 0.75]
    >>> _on_unit_scale([100, 300, 500, None]).tolist()
    [0.0, 0.5, 1.0, 0.0]
    """
    q = np.array(
        [np.nan if v is None else float(v or 0) for v in values], dtype=np.float64
    )
    known = q[np.isfinite(q)]
    rounding = 1e-6  # what a sum of parts may be off by
    if known.size and (known.min() < -rounding or known.max() > 1 + rounding):
        low, spread = known.min(), known.max() - known.min()
        q = (q - low) / spread if spread else np.where(np.isfinite(q), 1.0, q)
    return np.nan_to_num(q, nan=0.0, posinf=1.0, neginf=0.0).astype(np.float32)


@dataclass
class FacilityLocation:
    """Greedy facility-location subset selection.

    The objective is:
        f(S) = sum_y max_{x in S} sim(x, y)  +  weight_quality * sum_{x in S} q(x)

    where `sim` is cosine similarity (assumes embeddings are L2-normalized;
    if they are not, the selector normalizes them first) and `q(x)` is the
    annotation `quality_metric_id` for `x`, defaulting to 0 when absent. A metric that
    goes outside 0..1 is spread over 0..1 among the candidates, so that its unit does
    not matter. The first term adds up over all candidates, and quality over the chosen
    ones: a `weight_quality` of 1 weighs the best quality like representing one more
    candidate.

    `weight_quality=0` gives a pure-diversity selection. `weight_quality`
    around 1 typically works well for "diverse but high-quality."
    """

    selector_id: str = "facility_location"
    embedding_space: str = "dinov2_base"  # which embeddings to read
    quality_metric_id: str = ""  # optional per-image quality score
    weight_quality: float = 0.0
    weight_diversity: float = 1.0

    def select(
        self,
        candidates: Iterable[ImageRef],
        manifest: Manifest,
        k: int,
        constraints: Mapping[str, Any] = None,  # type: ignore[assignment]
    ) -> list[ImageRef]:
        """Choose the images to keep from the scored candidates."""
        candidates = list(candidates)
        if k <= 0 or not candidates:
            return []
        k = min(k, len(candidates))

        constraints = constraints or {}
        embeddings_map = constraints.get("embeddings") or {}
        missing = [r.image_id for r in candidates if r.image_id not in embeddings_map]
        if missing:
            raise ValueError(
                f"FacilityLocation: missing embeddings for {len(missing)} candidates "
                f"in space {self.embedding_space!r}. Run the embedder first. "
                f"First missing id: {missing[0]!r}"
            )

        X = np.stack(
            [
                np.asarray(embeddings_map[r.image_id], dtype=np.float32)
                for r in candidates
            ]
        )
        # Normalize defensively so dot product is cosine.
        norms = np.linalg.norm(X, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        X = X / norms

        # NxN similarity matrix, clipped to [0, 1] so anti-correlations
        # don't contribute to the facility-location objective and the empty
        # set has f({}) = 0.
        sim = np.clip(X @ X.T, 0.0, 1.0)

        # Per-image quality (zero by default).
        if self.quality_metric_id:
            q = _on_unit_scale(
                [
                    value_of(manifest, r.image_id, self.quality_metric_id)
                    for r in candidates
                ]
            )
        else:
            q = np.zeros(len(candidates), dtype=np.float32)

        # Greedy selection: at each step, pick the candidate maximizing the
        # marginal gain in the facility-location + quality objective.
        N = len(candidates)
        chosen: list[int] = []
        # `best_so_far[y]` holds max_{x in S} sim(x, y) for the current S.
        # Start at 0 so the first round's gain is `sum_y sim[i, y]` — i.e.
        # the most "central" candidate wins ties from quality.
        best_so_far = np.zeros(N, dtype=np.float32)

        for _ in range(k):
            # Marginal facility-location gain for each candidate i:
            # sum_y max(best_so_far[y], sim[i, y]) - sum_y best_so_far[y]
            # which equals sum_y max(0, sim[i, y] - best_so_far[y]).
            gains = np.maximum(0.0, sim - best_so_far[None, :]).sum(axis=1)
            gains = self.weight_diversity * gains + self.weight_quality * q
            # Block already-chosen indices.
            for i in chosen:
                gains[i] = -np.inf
            i_star = int(np.argmax(gains))
            chosen.append(i_star)
            best_so_far = np.maximum(best_so_far, sim[i_star])

        return [candidates[i] for i in chosen]


selectors.register("facility_location", FacilityLocation())
