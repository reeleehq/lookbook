"""Interactive curate loop — keep the human in the loop.

The non-interactive :func:`lookbook.curate` runs the pipeline once
and returns its top-k. That works for fully-automated workflows but
loses the human's taste signal: a ranking that ranks "boring but
high-quality" images above "stylistically perfect but slightly
blurry" ones.

:func:`curate_interactive` invites the caller into the loop. Each
round:

1. The pipeline picks the top ``present`` undecided candidates. The duplicate
   filters also compare them with the images decided on in earlier rounds.
2. The caller's ``on_decision(refs, info)`` returns an
   :class:`InteractiveDecision` saying which to keep, which to
   reject, and whether to stop.
3. Kept refs lock into the final selection. Rejected refs leave the
   candidate pool and won't be shown again. Everything else is
   eligible to come back next round (handy when the caller wants to
   defer a decision).
4. The loop terminates when the caller says ``stop``, when the
   confirmed-kept set reaches ``k``, when the candidate pool is
   exhausted (or the filters let none of it through), or when
   ``max_rounds`` is reached.

Two ``on_decision`` shapes are supported:

- A function: ``on_decision(refs, info) -> InteractiveDecision``.
- A list of pre-recorded :class:`InteractiveDecision` items, applied
  one per round. Useful for tests and headless replays.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence
from uuid import uuid4

from lookbook import registry
from lookbook.base import ImageRef
from lookbook.facade import resolve_plugin
from lookbook.io import ingest as _ingest
from lookbook.pipeline import Pipeline, RunResult
from lookbook.report import attribute_drops
from lookbook.store import Stores, get_stores


@dataclass(frozen=True, slots=True, kw_only=True)
class InteractiveDecision:
    """One round's verdict from the caller.

    Attributes:
        keep: ``image_id``s the caller wants to lock into the final
            selection. They're added immediately, removed from the
            candidate pool, and not shown again.
        reject: ``image_id``s the caller never wants to see again in
            this run.
        stop: When True, the loop terminates after applying this
            round's keep/reject and returns whatever is in the
            confirmed-kept set so far (clipped to ``k``).
    """

    keep: tuple[str, ...] = ()
    reject: tuple[str, ...] = ()
    stop: bool = False


DecisionCallable = Callable[[list[ImageRef], dict[str, Any]], InteractiveDecision]


def _as_decision_fn(
    on_decision: DecisionCallable | Sequence[InteractiveDecision],
) -> DecisionCallable:
    """Adapt either form of ``on_decision`` to a callable."""
    if callable(on_decision):
        return on_decision
    decisions = list(on_decision)
    state = {"i": 0}

    def _replay(refs: list[ImageRef], info: dict[str, Any]) -> InteractiveDecision:
        i = state["i"]
        state["i"] = i + 1
        if i < len(decisions):
            return decisions[i]
        return InteractiveDecision(stop=True)

    return _replay


def curate_interactive(
    source,
    *,
    on_decision: DecisionCallable | Sequence[InteractiveDecision],
    k: int = 20,
    present: int = 8,
    max_rounds: int = 20,
    scorer_ids: Sequence[Any] = ("random_score",),
    embedder_ids: Sequence[Any] = (),
    filter_ids: Sequence[Any] = (),
    selector_id: Any = "top_k",
    stores: Optional[Stores] = None,
    constraints: Optional[Mapping[str, Any]] = None,
) -> RunResult:
    """Run the pipeline in rounds, taking keep/reject decisions per round.

    Args mirror :func:`lookbook.curate` plus:

    Args:
        on_decision: A callable or a pre-recorded sequence of
            :class:`InteractiveDecision`. The callable receives the
            round's top candidates and an info dict
            ``{round, n_kept_so_far, n_pool_remaining}``.
        present: How many candidates to surface per round.
        max_rounds: Hard cap on iterations; a defensive guard against
            broken decision callables that never stop.

    Returns:
        A :class:`RunResult` whose ``kept`` list is the confirmed
        set (in the order they were kept). ``candidates`` carries the
        same as the final round's pre-selection candidate pool.
    """
    decision_fn = _as_decision_fn(on_decision)

    refs = _coerce_to_refs(source)
    if k <= 0:
        raise ValueError(f"k must be positive (got {k})")
    if present <= 0:
        raise ValueError(f"present must be positive (got {present})")

    # One set of stores for all rounds, so that nothing is scored twice.
    if stores is None:
        stores = get_stores(
            images_store={}, manifest_store={}, runs_store={}, embeddings={}
        )
    pipeline = Pipeline(
        scorers=[resolve_plugin(registry.scorers, sp) for sp in scorer_ids],
        embedders=[resolve_plugin(registry.embedders, sp) for sp in embedder_ids],
        selector=resolve_plugin(registry.selectors, selector_id),
    )

    def filters_after(decided: list[ImageRef]) -> list:
        """New filters (some remember what they saw) that have seen ``decided``."""
        filters = [
            resolve_plugin(registry.filters, sp, fresh=True) for sp in filter_ids
        ]
        for one in filters:  # each sees them all, whatever the others drop
            attribute_drops(decided, [one], stores.manifest)
        return filters

    pool: list[ImageRef] = list(refs)
    by_id: dict[str, ImageRef] = {r.image_id: r for r in refs}
    confirmed: list[ImageRef] = []
    confirmed_ids: set[str] = set()
    rejected_ids: set[str] = set()

    started = datetime.now(timezone.utc)
    last_result: RunResult | None = None
    n_rounds = 0

    for round_idx in range(max_rounds):
        if len(confirmed) >= k:
            break
        decided_ids = confirmed_ids | rejected_ids
        eligible = [r for r in pool if r.image_id not in decided_ids]
        if not eligible:
            break
        # Re-run the pipeline on the eligible pool to get this round's top.
        pipeline.filters = filters_after([r for r in pool if r.image_id in decided_ids])
        last_result = pipeline.run(
            eligible,
            k=min(present, len(eligible)),
            stores=stores,
            constraints=constraints,
        )
        if not last_result.kept:
            break
        n_rounds += 1
        info = {
            "round": round_idx,
            "n_kept_so_far": len(confirmed),
            "n_pool_remaining": len(eligible),
            "k": k,
            "present": present,
        }
        decision = decision_fn(list(last_result.kept), info)

        # Apply rejects first so a single decision can both reject and keep.
        for rid in decision.reject:
            rejected_ids.add(rid)
        for kid in decision.keep:
            if kid in confirmed_ids:
                continue
            ref = by_id.get(kid)
            if ref is None:
                continue
            confirmed.append(ref)
            confirmed_ids.add(kid)
            if len(confirmed) >= k:
                break

        if decision.stop:
            break

    finished = datetime.now(timezone.utc)
    return RunResult(
        run_id=uuid4().hex[:12],
        kept=confirmed[:k],
        candidates=(last_result.candidates if last_result else list(refs)),
        selector_id=str(selector_id),
        scorer_ids=[str(sp) for sp in scorer_ids],
        started_at=started,
        finished_at=finished,
        report={
            "interactive": True,
            "rounds": n_rounds,
            "n_rejected": len(rejected_ids),
        },
    )


def _coerce_to_refs(source) -> list[ImageRef]:
    """Accept the same range of source types as :func:`lookbook.curate`,
    and additionally accept a list of ``str``/``Path`` values by wrapping
    each as a :class:`PathImageRef`.
    """
    import os as _os

    from lookbook.refs import PathImageRef

    if isinstance(source, list):
        out: list[ImageRef] = []
        for item in source:
            if isinstance(item, (str, _os.PathLike)) and not isinstance(item, ImageRef):
                out.append(PathImageRef(path=str(item)))
            else:
                out.append(item)
        return out
    return list(_ingest(source))


__all__ = [
    "InteractiveDecision",
    "curate_interactive",
]
