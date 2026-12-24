"""Quota-aware selection: pick K from N with per-bin budgets.

The QuotaSelector wraps an inner selector and runs it once per bin. Bins
are derived from a manifest annotation (`bin_metric_id`); quotas are a
mapping from bin label to a count.

Typical use for character LoRAs:

    QuotaSelector(
        bin_metric_id="head_pose.yaw_bin",   # or any nested-key path
        inner_selector_id="top_k",
        inner_overrides={"metric_id": "face_quality"},
    )

    # via curate(...)
    constraints = {"quotas": {"front": 8, "three_quarter": 5, "profile": 3, "back": 1}}

When the quotas ask for more than K images, K is shared out over the bins: one for
each as far as K goes, then in proportion to what each can give (its quota, or its
survivors when there are fewer).

If a bin doesn't reach its quota (not enough survivors there), the deficit
falls back to the highest-quality survivors from any bin so the kept-set
size still hits K when possible. Set `strict=True` to disable that fallback.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

from lookbook.base import ImageRef, Manifest
from lookbook.manifest import value_of
from lookbook.registry import selectors


def _resolve_path(value: Any, path: str) -> Any:
    """Traverse a dotted path into a nested dict-like value."""
    if value is None:
        return None
    parts = path.split(".")
    cur = value
    for p in parts:
        if not isinstance(cur, Mapping) or p not in cur:
            return None
        cur = cur[p]
    return cur


def _bin_for(manifest: Manifest, image_id: str, bin_metric_id: str) -> Any:
    """Read the bin label for an image.

    `bin_metric_id` may be a plain metric_id (`"size_bin"`) or a dotted path
    into a nested-dict annotation (`"head_pose.yaw_bin"`).
    """
    if "." in bin_metric_id:
        head, _, tail = bin_metric_id.partition(".")
        ann_value = value_of(manifest, image_id, head)
        return _resolve_path(ann_value, tail)
    return value_of(manifest, image_id, bin_metric_id)


def _share_out(k: int, wanted: Mapping[Any, int]) -> dict:
    """At most ``k`` over the bins, never above ``wanted``.

    One by one: first to each bin, the most wanted first, then to the bin that is the
    furthest below its proportion (the Webster method). So no bin loses by a larger k.

    >>> _share_out(8, {"front": 8, "three_quarter": 5, "profile": 3})
    {'front': 4, 'three_quarter': 3, 'profile': 1}
    >>> _share_out(3, {"profile": 1, "front": 8})
    {'profile': 1, 'front': 2}
    >>> _share_out(20, {"front": 8, "profile": 3})
    {'front': 8, 'profile': 3}
    """
    if sum(wanted.values()) <= k:
        return dict(wanted)
    shares = dict.fromkeys(wanted, 0)

    def claim(b):
        return shares[b] == 0, wanted[b] / (2 * shares[b] + 1)

    for _ in range(k):
        shares[max((b for b in wanted if shares[b] < wanted[b]), key=claim)] += 1
    return shares


@dataclass
class QuotaSelector:
    """Per-bin quota selection wrapping an inner Selector."""

    selector_id: str = "quota"
    bin_metric_id: str = "head_pose.yaw_bin"
    inner_selector_id: str = "top_k"
    inner_overrides: dict = field(default_factory=dict)
    strict: bool = False
    embedding_space: Optional[str] = None  # forwarded if the inner needs it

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
        constraints = dict(constraints or {})
        quotas = constraints.get("quotas") or {}

        # Bin candidates.
        by_bin: dict[Any, list[ImageRef]] = {}
        for r in candidates:
            b = _bin_for(manifest, r.image_id, self.bin_metric_id)
            by_bin.setdefault(b, []).append(r)

        # Resolve the inner selector fresh so any internal state is clean.
        inner_inst = selectors.get(self.inner_selector_id)
        inner_cls = type(inner_inst)
        inner = (
            inner_cls(**self.inner_overrides) if self.inner_overrides else inner_cls()
        )

        kept: list[ImageRef] = []
        kept_ids: set = set()

        # Iterate quotas in declaration order (Python 3.7+ dicts preserve order).
        wanted = {
            b: int(min(quota, len(by_bin[b])))
            for b, quota in quotas.items()
            if quota > 0 and b in by_bin
        }
        for bin_label, share in _share_out(k, wanted).items():
            if not share:
                continue
            chosen = inner.select(
                by_bin[bin_label], manifest, k=share, constraints=constraints
            )
            for r in chosen:
                if r.image_id not in kept_ids:
                    kept.append(r)
                    kept_ids.add(r.image_id)

        # Backfill if quotas under-filled K (and not strict).
        if not self.strict and len(kept) < k:
            remaining = [r for r in candidates if r.image_id not in kept_ids]
            backfill = inner.select(
                remaining, manifest, k=(k - len(kept)), constraints=constraints
            )
            for r in backfill:
                if r.image_id not in kept_ids:
                    kept.append(r)
                    kept_ids.add(r.image_id)

        return kept[:k]


selectors.register("quota", QuotaSelector())
