# lookbook.selectors.quota

Quota-aware selection: pick K from N with per-bin budgets.

The QuotaSelector wraps an inner selector and runs it once per bin. Bins
are derived from a manifest annotation (`bin_metric_id`); quotas are a
mapping from bin label to a count.

Typical use for character LoRAs:

> QuotaSelector(
> : bin_metric_id=”head_pose.yaw_bin”,   # or any nested-key path
>   inner_selector_id=”top_k”,
>   inner_overrides={“metric_id”: “face_quality”},

> )

> # via curate(…)
> constraints = {“quotas”: {“front”: 8, “three_quarter”: 5, “profile”: 3, “back”: 1}}

When the quotas ask for more than K images, K is shared out over the bins: one for
each as far as K goes, then in proportion to what each can give (its quota, or its
survivors when there are fewer).

If a bin doesn’t reach its quota (not enough survivors there), the deficit
falls back to the highest-quality survivors from any bin so the kept-set
size still hits K when possible. Set `strict=True` to disable that fallback.

### Classes

| [`QuotaSelector`](#lookbook.selectors.quota.QuotaSelector)([selector_id, bin_metric_id, ...])   | Per-bin quota selection wrapping an inner Selector.   |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------|

### *class* lookbook.selectors.quota.QuotaSelector(selector_id='quota', bin_metric_id='head_pose.yaw_bin', inner_selector_id='top_k', inner_overrides=dict(), strict=False, embedding_space=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Per-bin quota selection wrapping an inner Selector.

#### select(candidates, manifest, k, constraints=None)

Choose the images to keep from the scored candidates.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](lookbook.base.html.md#lookbook.base.ImageRef)]
