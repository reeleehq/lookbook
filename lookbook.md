> built 2026-12-24 08:17 UTC from b1dc229 (main) · lookbook 0.0.16. Details: build_info.json

# index.html.md

# lookbook

Distill raw image pools into optimized, high-diversity reference sets for training personalized models (character LoRAs, product LoRAs, style LoRAs).

## Install

```bash
pip install lookbook                  # core: Pillow, numpy, dol, config2py
pip install lookbook[funnel]          # + cv2 / ImageHash for the cheap funnel
pip install lookbook[embed]           # + torch, CLIP, DINOv2 (and ImageHash)
pip install lookbook[person]          # + InsightFace, head pose (and ImageHash)
pip install lookbook[http]            # + FastAPI / qh server
pip install lookbook[mcp]             # + fastmcp (Anthropic MCP server)
```

The base install has no ML dependencies — Phase 1 (cheap funnel) works on a plain laptop. `[embed]` and beyond pull torch.

## Quickstart

CLI:

```bash
# Phase 1: clean up a photo dump (drops blurry, dark, duplicate, tiny).
lookbook curate ./photos --k 20 --recipe funnel

# Phase 2: same funnel + DINOv2 embeddings + facility-location selection
# for "diverse but sharp" picks. Downloads ~350MB on first run; subsequent
# runs are fast and cached. Use --recipe diverse_clip for CLIP semantic
# embeddings instead.
lookbook curate ./photos --k 20 --recipe diverse

# Phase 3: full character/person LoRA curation. Detects faces, embeds
# with ArcFace, applies pose-bin quotas, and runs cluster-coverage
# diagnosis. Pulls insightface + sixdrepnet (lazy on first use).
lookbook curate ./photos --k 20 --recipe person

# Same shape with no model downloads (mock backends; useful for tests):
lookbook curate ./photos --k 8 --recipe person_mock

# Phase 4: HTTP server. Every verb is POST /<verb> with a JSON body;
# Swagger UI at /docs.
lookbook serve --port 8000 --host 127.0.0.1
# curl examples:
#   curl -X POST localhost:8000/list_recipes -H 'Content-Type: application/json' -d '{}'
#   curl -X POST localhost:8000/curate_source -H 'Content-Type: application/json' \
#        -d '{"source_path":"/abs/photos","k":20,"recipe":"funnel"}'

# Phase 5: MCP server (stdio transport — for Claude Desktop, Anthropic SDK).
# Each verb is exposed as an MCP tool an agent can call.
lookbook mcp

# See available scorers, embedders, filters, selectors, recipes / profiles:
lookbook list-plugins
lookbook list-recipes
```

Python:

```python
from lookbook import curate

result = curate(
    "./photos",
    k=20,
    scorer_ids=("resolution", "file_hash", "phash", "blur", "exposure"),
    filter_ids=(
        ("min_resolution", {"min_long_side": 800}),
        "exposure_range",
        "min_blur",
        "no_exact_duplicate",
        "no_near_duplicate",
    ),
    selector_id=("top_k", {"metric_id": "blur"}),
)
print(result.report)  # drop counts attributed to each filter
print([r.image_id for r in result.kept])
```

### One-call presets: character and environment references

Two opinionated facades over `curate` for the “pick the best reference image(s) from this pool” job:

```python
from lookbook import curate_for_character, curate_for_environment

# Known character: scores resolution / sharpness / exposure / face quality,
# ranks by the composite `face_quality`. face_detector="mock_face" runs it
# offline; the default "insightface" needs `pip install lookbook[person]`.
best = curate_for_character("./frames", k=1)

# No-face pools (environment plates, props, style boards): ranks by the
# composite `technical_quality`. No ML dependency at all.
best = curate_for_environment("./plates", k=3)
```

### Identity check: does this generation still match the reference?

```python
from lookbook import compare_to_reference

result = compare_to_reference(reference, candidate, embedder="arcface")
result.score  # [0, 1], 1 = same identity
result.passed  # score >= threshold (0.85 default) — advisory
result.per_reference  # per-view breakdown when the reference is a pool
```

`reference` is one image ref or a list of them (folded by `aggregation`, `"max"` by default). Use `"clip"` / `"dinov2"` as the embedder for scenes, props and architecture. Also exposed as `POST /compare_to_reference` and as the `compare_to_reference` MCP tool.

### Interactive curate (keep the human in the loop)

Pipeline-only top-k can rank “boring but sharp” above “stylistically perfect but slightly blurry”. `curate_interactive` invites the caller into the loop, one round at a time:

```python
from lookbook import curate_interactive, InteractiveDecision


def decide(presented, info):
    # show `presented` to the user; collect their picks
    return InteractiveDecision(keep=("img-abc",), reject=("img-xyz",))


result = curate_interactive(
    "./photos",
    on_decision=decide,
    k=20,
    present=8,
    scorer_ids=("blur", "exposure"),
)
```

Pre-recorded decisions (a list of `InteractiveDecision`) are accepted in place of the callable — handy for tests, headless replays, and agent-scripted flows.

### `local_path()` on every ImageRef

`PathImageRef`, `BytesImageRef`, and `UrlImageRef` all expose `local_path(cache_dir=None) -> str`. Path refs return their existing path; bytes/url refs materialize once into a content-addressed cache (honors `$LOOKBOOK_REFS_CACHE_DIR`). The free function `lookbook.to_local_path(ref)` dispatches across all subtypes — useful when downstream tools (ffmpeg, fal upload) need a real file.

## Why

Training a personalized image model needs ~15–30 carefully chosen reference images, where each adds new context — pose, lighting, expression, distance. “Top-K by score” collapses to near-duplicates; this is fundamentally a *set-selection* problem with diversity as a constraint, not a tiebreaker.

`lookbook` separates **per-image scoring** (is this image individually good?) from **set-level selection** (does this collection cover the concept?), and makes both extensible.

## Status

All five v1 phases are shipped. The package can: clean a photo dump (200→20 in <30s, no GPU); run the full embeddings + facility-location workflow with CLIP or DINOv2; curate a person / character LoRA with face detection, ArcFace identity diversity, and pose-bin quotas; serve every verb over HTTP (FastAPI via `qh`); and expose every verb over MCP (via `fastmcp`) so an LLM agent can drive curation directly. Since then it has also gained one-call character / environment reference picks, a human-in-the-loop `curate_interactive`, and `compare_to_reference` — “is this generation still the same subject?” as a number. See [`misc/docs/lookbook_development_plan.md`]() for the full roadmap and [`misc/docs/lookbook_design_report.md`]() for the design rationale.

## Architecture

Five layers; the heavy ML libs live only at the bottom so the upper layers stay laptop-installable.

```default
Interface       (CLI, HTTP via qh, MCP via fastmcp, Python lib)
   ↓
Recipe / facade (lookbook.curate, named recipes, profiles)
   ↓
Orchestration  (lookbook.pipeline, manifest, drop attribution, run records)
   ↓
Plugin layer   (Scorer | Filter | Embedder | Selector — Protocols)
   ↓
Backend        (CLIP, DINOv2, InsightFace, 6DRepNet — wrapped, lazy-imported)
```

The **manifest** — `MutableMapping[(image_id, metric_id), Annotation]` — is the SSOT. Persistence is pluggable via `dol`: filesystem (default), SQLite, S3, Mongo, Redis. The default location is the user’s app data folder via `config2py`: `~/.local/share/lookbook` on Linux *and* macOS (it follows the XDG convention, not `~/Library/Application Support`), `%LOCALAPPDATA%` on Windows.

New scorers/selectors/filters are *registered*, never subclassed. See the `.claude/skills/` directory for developer skills (`lookbook-dev`, `lookbook-add-scorer`, `lookbook-add-selector`, `lookbook-storage`).

## Project layout

```default
lookbook/
  base.py               Protocols + Annotation + Manifest type
  store.py              dol-backed Stores bundle, manifest codec
  _paths.py             config2py-backed default folders
  refs.py               PathImageRef, BytesImageRef, UrlImageRef
  manifest.py           Manifest helpers
  registry.py           Plugin registries
  pipeline.py           Orchestrator (topo-sorted scorers + filters + selector)
  facade.py             curate, score, curate_for_character/environment
  interactive.py        curate_interactive + InteractiveDecision
  report.py             Drop-attributing Report
  scorers/              random, resolution, file_hash, phash, blur, exposure,
                          technical_quality
                          + person.py: face detection, area, head pose, quality
                          + identity.py: cross-image identity similarity
  embedders/            mock, clip, dinov2, arcface (lazy-imported)
  filters/              min_resolution, min_blur, exposure_range, dedup
                          + person.py: has_face, single_face_only, min_face_*
  selectors/            top_k, facility_location, quota
  profiles/             person.yaml, person_mock.yaml (+ user-edited via config2py)
  diagnose.py           cluster_coverage (set-level diagnosis)
  io/                   ingest, ingest_to_store
  http.py               qh-built FastAPI surface; mk_lookbook_app, serve
  mcp.py                fastmcp-built MCP server; mk_lookbook_mcp, serve
  __main__.py           CLI (cw): curate, list-plugins, list-recipes

.claude/skills/         Claude Code skills for development & agent use
misc/docs/              Design report + development plan
tests/                  pytest, hermetic
```

## Claude Code skills

The `.claude/skills/` directory ships nine skills covering both ends of the workflow:

**Dev skills** (used while building / extending lookbook):

- `lookbook-dev` — overall architecture, cross-references between modules
- `lookbook-storage` — repository pattern, swapping storage backends
- `lookbook-add-scorer` — adding a new per-image metric
- `lookbook-add-selector` — adding a new set-selection algorithm
- `lookbook-profile` — adding a subject profile (YAML)
- `lookbook-http` — HTTP route layout + adding endpoints

**Usage skills** (for agents driving lookbook to curate):

- `lookbook-curate` — the headline workflow
- `lookbook-diagnose` — interpreting reports, querying the manifest
- `lookbook-recipe` — customizing recipes per-call or via user YAML


# api.html.md

# API reference

| [`lookbook`](_autosummary/lookbook.html.md#module-lookbook)   | lookbook — distill image pools into reference sets for personalized model training.   |
|-----------------------------------------------------------------------------|---------------------------------------------------------------------------------------|


# _autosummary/lookbook.html.md

# lookbook

lookbook — distill image pools into reference sets for personalized model training.

Public facade. The package is split across:

- `lookbook.base`      — Protocols and core types (Annotation, Manifest)
- `lookbook.store`     — Repository pattern (Stores) over `dol`
- `lookbook.refs`      — ImageRef implementations
- `lookbook.manifest`  — Manifest helpers
- `lookbook.registry`  — Plugin registries (scorers, filters, embedders, selectors)
- `lookbook.pipeline`  — Pipeline orchestrator
- `lookbook.facade`    — curate / score / curate_for_\* entry points
- `lookbook.interactive` — human-in-the-loop curate loop
- `lookbook.scorers`   — Per-image scorer modules (registered on import)
- `lookbook.selectors` — Selector modules (registered on import)
- `lookbook.io`        — Ingest, export

Plugin registries are accessed as `lookbook.registry.scorers` etc. (not
`lookbook.scorers`, which is the submodule that *holds* scorers).

This module only re-exports; it defines nothing of its own — not even a
`from __future__ import annotations`, so `dir(lookbook)` stays the public API
plus the submodules.

### Functions

| [`compare_to_reference`](_autosummary/lookbook.html.md#lookbook.compare_to_reference)(reference_image, ...[, ...])   | Compare a candidate to a reference in one call → [`SimilarityResult`](_autosummary/lookbook.html.md#lookbook.SimilarityResult).   |
|------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------|
| [`curate`](_autosummary/lookbook.html.md#lookbook.curate)(source, \*[, k, scorer_ids, ...])            | High-level facade: ingest a source, run a pipeline, return the result.                                                |
| [`curate_for_character`](_autosummary/lookbook.html.md#lookbook.curate_for_character)(source, \*[, k, ...])          | Curate the best reference image(s) of a *known* character from a pool.                                                |
| [`curate_for_environment`](_autosummary/lookbook.html.md#lookbook.curate_for_environment)(source, \*[, k, ...])        | Curate the best reference image(s) for a non-person subject.                                                          |
| [`curate_interactive`](_autosummary/lookbook.html.md#lookbook.curate_interactive)(source, \*, on_decision[, ...])  | Run the pipeline in rounds, taking keep/reject decisions per round.                                                   |
| [`get_stores`](_autosummary/lookbook.html.md#lookbook.get_stores)(\*[, root, images_store, ...])           | Build the lookbook Stores bundle.                                                                                     |
| [`ingest`](_autosummary/lookbook.html.md#lookbook.ingest)(source)                                      | Materialize a source into a list of ImageRefs.                                                                        |
| [`to_local_path`](_autosummary/lookbook.html.md#lookbook.to_local_path)(ref, \*[, cache_dir])                 | Return a filesystem path where the bytes of `ref` can be read.                                                        |
| [`score`](_autosummary/lookbook.html.md#lookbook.score)(ref, \*, metric_id[, stores])                 | Score one image against one metric.                                                                                   |
| [`value_of`](_autosummary/lookbook.html.md#lookbook.value_of)(manifest, image_id, metric_id[, ...])      | Return the bare value of an annotation (not the wrapper), or default.                                                 |

### Classes

| [`Annotation`](_autosummary/lookbook.html.md#lookbook.Annotation)(image_id, metric_id, value[, ...])     | A single annotation produced by a Scorer or Embedder for one image.     |
|----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------|
| [`BytesImageRef`](_autosummary/lookbook.html.md#lookbook.BytesImageRef)(payload[, image_id, metadata])      | An image stored as raw bytes in memory.                                 |
| [`Embedder`](_autosummary/lookbook.html.md#lookbook.Embedder)(\*args, \*\*kwargs)                      | Computes a vector representation in some named embedding space.         |
| [`Filter`](_autosummary/lookbook.html.md#lookbook.Filter)(\*args, \*\*kwargs)                        | Predicate over annotations that decides whether to keep an image.       |
| [`IdentitySimilarity`](_autosummary/lookbook.html.md#lookbook.IdentitySimilarity)([metric_id, cost_tier, ...])   | Score a candidate image's identity-likeness to a locked reference.      |
| [`ImageRef`](_autosummary/lookbook.html.md#lookbook.ImageRef)(\*args, \*\*kwargs)                      | Anything that knows its identity and how to be opened lazily.           |
| [`PathImageRef`](_autosummary/lookbook.html.md#lookbook.PathImageRef)(path[, image_id, metadata])          | An image referenced by filesystem path.                                 |
| [`Pipeline`](_autosummary/lookbook.html.md#lookbook.Pipeline)([scorers, embedders, filters, ...])      | An ordered set of scorers + embedders + filters + a final selector.     |
| [`RunResult`](_autosummary/lookbook.html.md#lookbook.RunResult)(run_id, kept, candidates, ...[, ...])   | The result of running a pipeline.                                       |
| [`Scorer`](_autosummary/lookbook.html.md#lookbook.Scorer)(\*args, \*\*kwargs)                        | Computes one annotation per image.                                      |
| [`Selector`](_autosummary/lookbook.html.md#lookbook.Selector)(\*args, \*\*kwargs)                      | Chooses a subset of size up-to-K from candidates given the manifest.    |
| [`SimilarityResult`](_autosummary/lookbook.html.md#lookbook.SimilarityResult)(identity_cosine, score, ...)     | Outcome of comparing a candidate against a (possibly pooled) reference. |
| [`Stores`](_autosummary/lookbook.html.md#lookbook.Stores)(images, manifest, runs, embeddings[, ...]) | Bundle of all stores lookbook uses for persistence.                     |
| [`UrlImageRef`](_autosummary/lookbook.html.md#lookbook.UrlImageRef)(url[, image_id, metadata, \_cached])  | An image referenced by URL.                                             |
| [`InteractiveDecision`](_autosummary/lookbook.html.md#lookbook.InteractiveDecision)(\*[, keep, reject, stop])     | One round's verdict from the caller.                                    |

### *class* lookbook.Annotation(image_id, metric_id, value, config_hash='', cost_tier=0, timestamp=\_utcnow(), backend='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A single annotation produced by a Scorer or Embedder for one image.

The (image_id, metric_id) pair is the manifest key. `config_hash` is the
cache key — re-running with the same config yields a cache hit; changing
a threshold or model invalidates.

#### *property* key *: [Tuple](https://docs.python.org/3/library/typing.html#typing.Tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [str](https://docs.python.org/3/builtins/stdtypes.html#str)]*

The image’s manifest key.

### *class* lookbook.BytesImageRef(payload, image_id='', metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An image stored as raw bytes in memory.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.html.md#lookbook.BytesImageRef.bytes)

#### local_path(`*`, cache_dir=None)

Materialize the bytes into a file (cached by image_id).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### open()

Open the image (a PIL image).

### *class* lookbook.Embedder(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Computes a vector representation in some named embedding space.

#### embed(ref)

Embed `ref` into this embedder’s vector space.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### *class* lookbook.Filter(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Predicate over annotations that decides whether to keep an image.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.IdentitySimilarity(metric_id='identity_similarity', cost_tier=2, requires=(), backend='lookbook:identity_similarity', reference_embedding=None, reference_image=None, reference_images=None, embedder='arcface', threshold=0.85, aggregation='max', normalization='rescale')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Score a candidate image’s identity-likeness to a locked reference.

Unlike the single-image scorers, this one is **stateful by reference**:
it holds the reference embedding(s) and compares each candidate against
them. Construct one per locked subject, then `score` every generation.

Construction (provide exactly one of the reference inputs):

- `reference_embedding` — a precomputed vector (1-D) or pool (2-D /
  sequence of vectors). Cheapest; the reference is never re-embedded.
- `reference_image` — a single [`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef) (or
  anything the injected embedder accepts), embedded **once** at
  construction and cached.
- `reference_images` — a pool of refs, each embedded once.

Parameters (keyword-only past the embedder seam):

- `embedder` — registry name (`"arcface"` default), an `Embedder`
  object, or a bare `embed_fn(ref) -> vector` callable. Injectable so
  tests pass a fake embedder and non-face subjects pass `"clip"` /
  `"dinov2"`.
- `threshold` — advisory pass/fail cutoff on the `[0, 1]` scale.
- `aggregation` — `"max"` (default) | `"mean"` | `"min"` over the
  reference pool.
- `normalization` — cosine → `[0, 1]` map; see `DFLT_NORMALIZATION`.

The `score(ref, manifest)` method returns a JSON-able dict (see
[`SimilarityResult.as_dict()`](_autosummary/lookbook.html.md#lookbook.SimilarityResult.as_dict)) so it persists through the manifest’s
default codec. Use [`compare_to_reference()`](_autosummary/lookbook.html.md#lookbook.compare_to_reference) for a one-call facade that
returns the typed [`SimilarityResult`](_autosummary/lookbook.html.md#lookbook.SimilarityResult).

#### compare(ref)

Compare one candidate ref against the reference; typed result.

* **Return type:**
  [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult)

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Scorer-protocol entry point — returns the JSON-able result dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### *class* lookbook.ImageRef(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Anything that knows its identity and how to be opened lazily.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.html.md#lookbook.ImageRef.bytes)

#### open()

Open the image (a PIL image).

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### *class* lookbook.InteractiveDecision(`*`, keep=(), reject=(), stop=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One round’s verdict from the caller.

#### keep

```
``
```

image_id\`\`s the caller wants to lock into the final
selection. They’re added immediately, removed from the
candidate pool, and not shown again.

* **Type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

#### reject

```
``
```

image_id\`\`s the caller never wants to see again in
this run.

* **Type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

#### stop

When True, the loop terminates after applying this
round’s keep/reject and returns whatever is in the
confirmed-kept set so far (clipped to `k`).

* **Type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.PathImageRef(path, image_id='', metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An image referenced by filesystem path.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.html.md#lookbook.PathImageRef.bytes)

#### local_path(`*`, cache_dir=None)

Return the existing on-disk path. `cache_dir` is ignored.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### open()

Open the image (a PIL image).

### *class* lookbook.Pipeline(scorers=list(), embedders=list(), filters=list(), selector=None, diagnose_clusters=0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An ordered set of scorers + embedders + filters + a final selector.

#### run(candidates, `*`, k, stores=None, constraints=None, run_id=None)

Score, embed, filter, and select.

`stores` defaults to in-memory. Pass `get_stores()` for the user’s
app data folder defaults.

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### *class* lookbook.RunResult(run_id, kept, candidates, selector_id, scorer_ids, started_at, finished_at, report=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The result of running a pipeline.

#### to_record()

Return the run as a JSON-serialisable dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### *class* lookbook.Scorer(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Computes one annotation per image. Idempotent w.r.t. config_hash.

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### *class* lookbook.Selector(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Chooses a subset of size up-to-K from candidates given the manifest.

#### select(candidates, manifest, k, constraints=None)

Choose the images to keep from the scored candidates.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)]

### *class* lookbook.SimilarityResult(identity_cosine, score, passed, threshold, per_reference=tuple(), aggregation='max', n_references=0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Outcome of comparing a candidate against a (possibly pooled) reference.

#### identity_cosine

The aggregated **raw cosine** in `[-1, 1]` (pre-normalization). The
`identity_cosine` name is kept for the supervisor’s vocabulary even
when the embedder is CLIP/DINOv2 — it is the cosine in whatever space
the embedder defines.

* **Type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

#### score

The aggregated similarity normalized to `[0, 1]` (1 = same identity).
This is what the gate compares against `threshold`.

* **Type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

#### passed

`score >= threshold`. **Advisory only** — the consumer decides
whether to act on it.

* **Type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### threshold

The threshold used for `passed` (on the `[0, 1]` scale).

* **Type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

#### per_reference

The per-reference normalized similarities before aggregation. Length
is the size of the reference pool. Lets callers see *which* locked view
matched (e.g. `argmax` for `aggregation="max"`).

* **Type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

#### aggregation

The aggregation applied over `per_reference`.

* **Type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### n_references

Size of the reference pool.

* **Type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

#### as_dict()

JSON-able view (what the scorer writes to the manifest).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### *class* lookbook.Stores(images, manifest, runs, embeddings, root=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Bundle of all stores lookbook uses for persistence.

### *class* lookbook.UrlImageRef(url, image_id='', metadata=dict(), \_cached=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An image referenced by URL.

The bytes are fetched on first access and cached on the instance.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.html.md#lookbook.UrlImageRef.bytes)

#### local_path(`*`, cache_dir=None)

Download (once) and return the local path.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### open()

Open the image (a PIL image).

### lookbook.compare_to_reference(reference_image, candidate_image, `*`, embedder='arcface', threshold=0.85, aggregation='max', normalization='rescale')

Compare a candidate to a reference in one call → [`SimilarityResult`](_autosummary/lookbook.html.md#lookbook.SimilarityResult).

The supervisor’s headline verb. `reference_image` may be a single image
ref or a **pool** (any sequence of refs) — the pool is embedded once and
folded by `aggregation`. `candidate_image` is a single ref.

All inputs are whatever the injected `embedder` accepts — typically an
[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef), but with a fake/callable embedder they
can be anything (tests pass plain ids).

* **Parameters:**
  * **embedder** ([`Union`](https://docs.python.org/3/library/typing.html#typing.Union)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), Embedder, [`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)[[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)], [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]) – Registry name (`"arcface"` default for faces; `"clip"` / `"dinov2"`
    for scenes/architecture), an `Embedder` object, or a bare
    `embed_fn(x) -> vector` callable.
  * **threshold** ([`float`](https://docs.python.org/3/builtins/functions.html#float)) – Advisory pass/fail cutoff on the `[0, 1]` scale (1 = same identity).
  * **aggregation** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – How to fold a reference pool — `"max"` (default), `"mean"`, `"min"`.
  * **normalization::** – Cosine → `[0, 1]` map — `"rescale"` (default) or `"clamp"`.
* **Returns:**
  `.score` (∈ `[0, 1]`), `.passed` (advisory), `.identity_cosine`
  (raw cosine), and the per-reference breakdown.
* **Return type:**
  [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult)

### lookbook.curate(source, `*`, k=20, scorer_ids=('random_score',), embedder_ids=(), filter_ids=(), selector_id='top_k', diagnose_clusters=0, stores=None, constraints=None)

High-level facade: ingest a source, run a pipeline, return the result.

Each plugin id may be either a string (“blur”) or a (name, kwargs)
tuple ((“blur”, {“max_side”: 256})) to override the default config.

`diagnose_clusters > 0` runs cluster-coverage diagnosis after selection
and writes the result into the report’s `notes`.

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### lookbook.curate_for_character(source, `*`, k=1, face_detector='insightface', stores=None, constraints=None)

Curate the best reference image(s) of a *known* character from a pool.

Opinionated facade over [`curate()`](_autosummary/lookbook.html.md#lookbook.curate), tuned for the “pick the
reference image of this one character” job (IP-adapter conditioning,
model-sheet seeding): every image is scored for resolution, sharpness,
exposure and face quality, then the top `k` are taken by the
composite `face_quality` metric.

Identity is *not* scored — the pool is assumed to already be one
character, so what matters is which frame shows them most usably: in
focus, well exposed, face clearly visible and well sized. To check
whether a *generation* still matches a locked reference, use
[`lookbook.compare_to_reference()`](_autosummary/lookbook.html.md#lookbook.compare_to_reference) instead.

`face_detector` names the registered face-box scorer:

- `"insightface"` — real RetinaFace detection; needs
  `pip install lookbook[person]`. The default.
- `"mock_face"` — the deterministic centred-box detector, for tests
  and demos without the ML dependency.

Images with no detected face score `0` and sort last; the pool is
never filtered down to empty, so a small or awkward pool still yields
a best-effort pick.

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### lookbook.curate_for_environment(source, `*`, k=1, stores=None, constraints=None)

Curate the best reference image(s) for a non-person subject.

Opinionated facade over [`curate()`](_autosummary/lookbook.html.md#lookbook.curate) for pools where face detection
is moot — environment plates, prop references, style boards. Each
image is scored for resolution, sharpness and exposure, folded into
the composite `technical_quality` metric, and the top `k` are
taken.

Unlike [`curate_for_character()`](_autosummary/lookbook.html.md#lookbook.curate_for_character) this needs no ML dependency — the
scorers run on Pillow + numpy (cv2 is used for sharpness when present,
with a numpy fallback otherwise).

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### lookbook.curate_interactive(source, `*`, on_decision, k=20, present=8, max_rounds=20, scorer_ids=('random_score',), embedder_ids=(), filter_ids=(), selector_id='top_k', stores=None, constraints=None)

Run the pipeline in rounds, taking keep/reject decisions per round.

Args mirror [`lookbook.curate()`](_autosummary/lookbook.html.md#lookbook.curate) plus:

* **Parameters:**
  * **on_decision** ([`Union`](https://docs.python.org/3/library/typing.html#typing.Union)[[`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)[[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]], [`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision)], [`Sequence`](https://docs.python.org/3/library/typing.html#typing.Sequence)[[`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision)]]) – A callable or a pre-recorded sequence of
    [`InteractiveDecision`](_autosummary/lookbook.html.md#lookbook.InteractiveDecision). The callable receives the
    round’s top candidates and an info dict
    `{round, n_kept_so_far, n_pool_remaining}`.
  * **present** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – How many candidates to surface per round.
  * **max_rounds** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – Hard cap on iterations; a defensive guard against
    broken decision callables that never stop.
* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)
* **Returns:**
  A [`RunResult`](_autosummary/lookbook.html.md#lookbook.RunResult) whose `kept` list is the confirmed
  set (in the order they were kept). `candidates` carries the
  same as the final round’s pre-selection candidate pool.

### lookbook.get_stores(`*`, root=None, images_store=None, manifest_store=None, runs_store=None, embeddings=None)

Build the lookbook Stores bundle.

All arguments are optional. When `root` is None and no stores are
supplied, the user’s app data folder is used. Pass `dict()` for any
slot to keep that store in memory (useful for tests).

```pycon
>>> stores = get_stores(
...     images_store={}, manifest_store={}, runs_store={}, embeddings={}
... )
>>> stores.manifest is not None
True
```

* **Return type:**
  [`Stores`](_autosummary/lookbook.store.html.md#lookbook.store.Stores)

### lookbook.ingest(source)

Materialize a source into a list of ImageRefs.

```pycon
>>> import tempfile, os
>>> with tempfile.TemporaryDirectory() as d:
...     for name in ['a.jpg', 'b.png', 'note.txt']:
...         open(os.path.join(d, name), 'wb').close()
...     refs = ingest(d)
>>> sorted(os.path.basename(r.path) for r in refs)
['a.jpg', 'b.png']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)]

### lookbook.score(ref, `*`, metric_id, stores=None)

Score one image against one metric. Returns the bare value.

A derived metric (such as `face_quality`) has the metrics it reads scored first.
Caches into the manifest so repeated calls are free.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### lookbook.to_local_path(ref, `*`, cache_dir=None)

Return a filesystem path where the bytes of `ref` can be read.

Works on any object that exposes `.local_path(cache_dir)` — i.e.
every concrete `ImageRef` shipped with lookbook. Provided as a
free function so downstream code doesn’t need to know which subtype
it has.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### lookbook.value_of(manifest, image_id, metric_id, default=None)

Return the bare value of an annotation (not the wrapper), or default.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### Modules

| [`registry`](_autosummary/lookbook.registry.html.md#module-lookbook.registry)       | Plugin registry for scorers, filters, embedders, selectors.        |
|------------------------------------------------------------------------------------------|--------------------------------------------------------------------|
| [`base`](_autosummary/lookbook.base.html.md#module-lookbook.base)               | Core protocols and types for lookbook.                             |
| [`diagnose`](_autosummary/lookbook.diagnose.html.md#module-lookbook.diagnose)       | Set-level diagnosis: what does the kept set cover, what's missing. |
| [`embedders`](_autosummary/lookbook.embedders.html.md#module-lookbook.embedders)     | Embedders: vector representations per image.                       |
| [`facade`](_autosummary/lookbook.facade.html.md#module-lookbook.facade)           | High-level facades — the one-call entry points into the pipeline.  |
| [`filters`](_autosummary/lookbook.filters.html.md#module-lookbook.filters)         | Filters: per-image keep/drop decisions.                            |
| [`http`](_autosummary/lookbook.http.html.md#module-lookbook.http)               | HTTP surface for lookbook, built with `qh` over FastAPI.           |
| [`interactive`](_autosummary/lookbook.interactive.html.md#module-lookbook.interactive) | Interactive curate loop — keep the human in the loop.              |
| [`io`](_autosummary/lookbook.io.html.md#module-lookbook.io)                   | IO: ingest sources into ImageRefs, export results to disk.         |
| [`manifest`](_autosummary/lookbook.manifest.html.md#module-lookbook.manifest)       | Helpers for reading and writing the manifest.                      |
| [`mcp`](_autosummary/lookbook.mcp.html.md#module-lookbook.mcp)                 | MCP surface for lookbook, built with `fastmcp`.                    |
| [`pipeline`](_autosummary/lookbook.pipeline.html.md#module-lookbook.pipeline)       | Pipeline orchestrator.                                             |
| [`profiles`](_autosummary/lookbook.profiles.html.md#module-lookbook.profiles)       | Subject profiles — declarative recipes loaded from YAML.           |
| [`refs`](_autosummary/lookbook.refs.html.md#module-lookbook.refs)               | Concrete `ImageRef` implementations.                               |
| [`report`](_autosummary/lookbook.report.html.md#module-lookbook.report)           | Run report — what happened during a curation pass.                 |
| [`scorers`](_autosummary/lookbook.scorers.html.md#module-lookbook.scorers)         | Scorers: per-image annotation producers.                           |
| [`selectors`](_autosummary/lookbook.selectors.html.md#module-lookbook.selectors)     | Selectors: choose K from N given the manifest.                     |
| [`store`](_autosummary/lookbook.store.html.md#module-lookbook.store)             | Repository pattern for lookbook persistence.                       |


# _autosummary/lookbook.registry.html.md

# lookbook.registry

Plugin registry for scorers, filters, embedders, selectors.

Anything that implements one of the protocols in `lookbook.base` can be
registered here under a string id and looked up by the orchestrator. This
is the open-closed boundary in concrete form: new metrics are *registered*,
never *subclassed*.

### Functions

| [`register_embedder`](_autosummary/lookbook.registry.html.md#lookbook.registry.register_embedder)(name, \*\*kwargs)   | Decorator: register an embedder under `name`.   |
|----------------------------------------------------------------------------------------|-------------------------------------------------|
| [`register_filter`](_autosummary/lookbook.registry.html.md#lookbook.registry.register_filter)(name, \*\*kwargs)     | Decorator: register a filter under `name`.      |
| [`register_scorer`](_autosummary/lookbook.registry.html.md#lookbook.registry.register_scorer)(name, \*\*kwargs)     | Decorator form: `@register_scorer("blur")`.     |
| [`register_selector`](_autosummary/lookbook.registry.html.md#lookbook.registry.register_selector)(name, \*\*kwargs)   | Decorator: register a selector under `name`.    |

### lookbook.registry.register_embedder(name, \*\*kwargs)

Decorator: register an embedder under `name`.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)

### lookbook.registry.register_filter(name, \*\*kwargs)

Decorator: register a filter under `name`.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)

### lookbook.registry.register_scorer(name, \*\*kwargs)

Decorator form: `@register_scorer("blur")`.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)

### lookbook.registry.register_selector(name, \*\*kwargs)

Decorator: register a selector under `name`.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)


# _autosummary/lookbook.base.html.md

# lookbook.base

Core protocols and types for lookbook.

This module is the open-closed boundary of the package. Every extension point
is a `typing.Protocol` here. Heavy ML dependencies must NOT be imported in
this module — keep it pure-Python so the laptop tier of the package stays
import-light.

### Classes

| [`Annotation`](_autosummary/lookbook.base.html.md#lookbook.base.Annotation)(image_id, metric_id, value[, ...])   | A single annotation produced by a Scorer or Embedder for one image.   |
|--------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|
| [`Embedder`](_autosummary/lookbook.base.html.md#lookbook.base.Embedder)(\*args, \*\*kwargs)                    | Computes a vector representation in some named embedding space.       |
| [`Filter`](_autosummary/lookbook.base.html.md#lookbook.base.Filter)(\*args, \*\*kwargs)                      | Predicate over annotations that decides whether to keep an image.     |
| [`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)(\*args, \*\*kwargs)                    | Anything that knows its identity and how to be opened lazily.         |
| [`Scorer`](_autosummary/lookbook.base.html.md#lookbook.base.Scorer)(\*args, \*\*kwargs)                      | Computes one annotation per image.                                    |
| [`Selector`](_autosummary/lookbook.base.html.md#lookbook.base.Selector)(\*args, \*\*kwargs)                    | Chooses a subset of size up-to-K from candidates given the manifest.  |

### *class* lookbook.base.Annotation(image_id, metric_id, value, config_hash='', cost_tier=0, timestamp=\_utcnow(), backend='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A single annotation produced by a Scorer or Embedder for one image.

The (image_id, metric_id) pair is the manifest key. `config_hash` is the
cache key — re-running with the same config yields a cache hit; changing
a threshold or model invalidates.

#### *property* key *: [Tuple](https://docs.python.org/3/library/typing.html#typing.Tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [str](https://docs.python.org/3/builtins/stdtypes.html#str)]*

The image’s manifest key.

### *class* lookbook.base.Embedder(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Computes a vector representation in some named embedding space.

#### embed(ref)

Embed `ref` into this embedder’s vector space.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### *class* lookbook.base.Filter(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Predicate over annotations that decides whether to keep an image.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.base.ImageRef(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Anything that knows its identity and how to be opened lazily.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef.bytes)

#### open()

Open the image (a PIL image).

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### *class* lookbook.base.Scorer(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Computes one annotation per image. Idempotent w.r.t. config_hash.

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### *class* lookbook.base.Selector(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Chooses a subset of size up-to-K from candidates given the manifest.

#### select(candidates, manifest, k, constraints=None)

Choose the images to keep from the scored candidates.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)]


# _autosummary/lookbook.diagnose.html.md

# lookbook.diagnose

Set-level diagnosis: what does the kept set cover, what’s missing.

Phase 2 ships cluster-coverage. The function takes the candidate pool and
the kept subset, clusters the candidates by their embeddings, and reports
how many clusters the kept set populates plus which clusters are
empty / underfilled.

This is the read-only counterpart to the selector — same data, different
question. Selectors *choose*; diagnosers *describe*.

### Functions

| [`cluster_coverage`](_autosummary/lookbook.diagnose.html.md#lookbook.diagnose.cluster_coverage)(candidates, kept, embeddings, \*)   | Cluster the candidate embeddings into `n_clusters` and report coverage.   |
|-------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|

### lookbook.diagnose.cluster_coverage(candidates, kept, embeddings, `*`, n_clusters=12, random_state=0)

Cluster the candidate embeddings into `n_clusters` and report coverage.

Returns a dict with:

> - `n_clusters`: actual number of clusters used (capped at len(candidates))
> - `n_clusters_filled`: clusters with at least one kept image
> - `cluster_sizes_candidates`: list of int, candidate count per cluster
> - `cluster_sizes_kept`: list of int, kept count per cluster
> - `empty_clusters`: list of int (indexes of clusters with zero kept)
> - `underrepresented_clusters`: clusters with kept_count == 0 and
>   candidate_count >= 2 (the meaningful gaps)
* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)


# _autosummary/lookbook.embedders.html.md

# lookbook.embedders

Embedders: vector representations per image.

Each submodule registers its embedders into `lookbook.registry.embedders`
on import. Heavy ML deps must be lazy-imported inside `embed()`, never at
module top.

We pre-set `USE_TF=0` and `USE_FLAX=0` so that `transformers` does not try
to load TensorFlow or Flax — both can blow up if the user’s environment
has an incompatible numpy ABI. `setdefault` means we never override a user
who explicitly wants those backends.

### Modules

| [`arcface`](_autosummary/lookbook.embedders.arcface.html.md#module-lookbook.embedders.arcface)   | ArcFace identity embedder.                                          |
|----------------------------------------------------------------------------------------------|---------------------------------------------------------------------|
| [`clip`](_autosummary/lookbook.embedders.clip.html.md#module-lookbook.embedders.clip)         | CLIP embedder via `transformers`.                                   |
| [`dinov2`](_autosummary/lookbook.embedders.dinov2.html.md#module-lookbook.embedders.dinov2)     | DINOv2 embedder via `transformers`.                                 |
| [`mock`](_autosummary/lookbook.embedders.mock.html.md#module-lookbook.embedders.mock)         | Deterministic mock embedder for tests and end-to-end orchestration. |


# _autosummary/lookbook.embedders.arcface.html.md

# lookbook.embedders.arcface

ArcFace identity embedder.

ArcFace embeddings are the standard for face *identity* verification —
neither CLIP nor DINOv2 reliably tells you “this is the same person.”
For character-LoRA curation that’s the load-bearing question.

`InsightFaceArcFace` shares the underlying model weights with
`InsightFaceDetect` (both go through the `FaceAnalysis` app). The
embedder reads the `face_box` annotation from the manifest to know where
to crop, then runs ArcFace on that crop.

### Classes

| [`InsightFaceArcFace`](_autosummary/lookbook.embedders.arcface.html.md#lookbook.embedders.arcface.InsightFaceArcFace)([space_id, cost_tier, ...])   | Real ArcFace embeddings via insightface.       |
|---------------------------------------------------------------------------------------------------|------------------------------------------------|
| [`MockArcFaceEmbedder`](_autosummary/lookbook.embedders.arcface.html.md#lookbook.embedders.arcface.MockArcFaceEmbedder)([space_id, cost_tier, ...])  | Deterministic mock identity embedder, no deps. |

### *class* lookbook.embedders.arcface.InsightFaceArcFace(space_id='arcface', cost_tier=2, model_name='buffalo_l', det_size=640, backend='insightface:arcface')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Real ArcFace embeddings via insightface.

The implementation is intentionally a thin wrapper. `insightface`’s
`FaceAnalysis.get(img)` returns Face objects with `.embedding` already
L2-normalized; we just pick the largest face’s embedding.

The “right” face is the one whose `bbox` overlaps the manifest’s
`face_box` if available; otherwise the largest by area.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### embed(ref)

Embed `ref` into this embedder’s vector space.

* **Return type:**
  `ndarray`

### *class* lookbook.embedders.arcface.MockArcFaceEmbedder(space_id='arcface_mock', cost_tier=1, dim=512, seed=0, backend='lookbook:mock_arcface')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Deterministic mock identity embedder, no deps.

The vector is keyed by `image_id`, so:

- Same image always yields the same vector.
- Different images yield different vectors.
- There is no “same person” signal — different images of one person
  get unrelated vectors. Useful only for orchestration tests.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### embed(ref)

Embed `ref` into this embedder’s vector space.

* **Return type:**
  `ndarray`


# _autosummary/lookbook.embedders.clip.html.md

# lookbook.embedders.clip

CLIP embedder via `transformers`.

CLIP is the right embedding for *semantic* similarity (same concept, different
style). It’s also what LAION-Aesthetic-V2 and CLIP-IQA both consume, so when
those scorers land they can share the cached features computed here.

### Classes

| [`CLIPEmbedder`](_autosummary/lookbook.embedders.clip.html.md#lookbook.embedders.clip.CLIPEmbedder)([space_id, cost_tier, ...])   | OpenAI CLIP image embeddings via HuggingFace transformers.   |
|---------------------------------------------------------------------------------------------|--------------------------------------------------------------|

### *class* lookbook.embedders.clip.CLIPEmbedder(space_id='clip_vit_b32', cost_tier=2, model_name='openai/clip-vit-base-patch32', device=None, backend='transformers:clip')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

OpenAI CLIP image embeddings via HuggingFace transformers.

Defaults to ViT-B/32 (~150 MB, fast enough for CPU). Use ViT-L/14 by
setting `model_name="openai/clip-vit-large-patch14"` for higher-quality
semantic embeddings (slower, ~600 MB).

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### embed(ref)

Embed `ref` into this embedder’s vector space.

* **Return type:**
  `ndarray`


# _autosummary/lookbook.embedders.dinov2.html.md

# lookbook.embedders.dinov2

DINOv2 embedder via `transformers`.

DINOv2 is the right embedding for *visual* similarity (same scene/object,
robust to style). Voxel51’s benchmarks show it outperforming CLIP on image
classification by 5-28 points on natural-image datasets. For curation, that
makes it the better default for “find redundant shots.”

### Classes

| [`DINOv2Embedder`](_autosummary/lookbook.embedders.dinov2.html.md#lookbook.embedders.dinov2.DINOv2Embedder)([space_id, cost_tier, ...])   | Facebook DINOv2 image embeddings via HuggingFace transformers.   |
|-----------------------------------------------------------------------------------------------|------------------------------------------------------------------|

### *class* lookbook.embedders.dinov2.DINOv2Embedder(space_id='dinov2_base', cost_tier=2, model_name='facebook/dinov2-base', device=None, backend='transformers:dinov2')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Facebook DINOv2 image embeddings via HuggingFace transformers.

Defaults to ViT-B/14 (~350 MB). Use `facebook/dinov2-small` for
smaller-but-weaker (~85 MB), `facebook/dinov2-large` for stronger
(~1.2 GB).

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### embed(ref)

Embed `ref` into this embedder’s vector space.

* **Return type:**
  `ndarray`


# _autosummary/lookbook.embedders.mock.html.md

# lookbook.embedders.mock

Deterministic mock embedder for tests and end-to-end orchestration.

`MockEmbedder` returns a vector seeded by `image_id`, so the same image
always yields the same vector and similar 

```
`
```

image_id\`s yield similar
vectors (a tiny bit). It does not require any ML dependency.

### Classes

| [`MockEmbedder`](_autosummary/lookbook.embedders.mock.html.md#lookbook.embedders.mock.MockEmbedder)([space_id, cost_tier, dim, ...])   | Deterministic, dependency-free embedder for tests.   |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------|

### *class* lookbook.embedders.mock.MockEmbedder(space_id='mock', cost_tier=0, dim=64, seed=0, backend='lookbook:mock')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Deterministic, dependency-free embedder for tests.

The vector is derived from a SHA1 of `image_id` (mixed with `seed`),
expanded to `dim` dimensions, and L2-normalized.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### embed(ref)

Embed `ref` into this embedder’s vector space.

* **Return type:**
  `ndarray`


# _autosummary/lookbook.facade.html.md

# lookbook.facade

High-level facades — the one-call entry points into the pipeline.

`curate` is the general one: ingest a source, run scorers/embedders/filters,
select K. `curate_for_character` and `curate_for_environment` are opinionated
presets over it, and `score` is the single-image, single-metric shortcut.

Everything here is re-exported from `lookbook`, which is where callers should
import it from. Plugins are named, never subclassed: each `*_ids` argument
takes registry names, optionally paired with config overrides as a
`(name, kwargs)` tuple.

### Functions

| [`curate`](_autosummary/lookbook.facade.html.md#lookbook.facade.curate)(source, \*[, k, scorer_ids, ...])     | High-level facade: ingest a source, run a pipeline, return the result.   |
|-----------------------------------------------------------------------------------------------|--------------------------------------------------------------------------|
| [`curate_for_character`](_autosummary/lookbook.facade.html.md#lookbook.facade.curate_for_character)(source, \*[, k, ...])   | Curate the best reference image(s) of a *known* character from a pool.   |
| [`curate_for_environment`](_autosummary/lookbook.facade.html.md#lookbook.facade.curate_for_environment)(source, \*[, k, ...]) | Curate the best reference image(s) for a non-person subject.             |
| [`resolve_plugin`](_autosummary/lookbook.facade.html.md#lookbook.facade.resolve_plugin)(reg, spec, \*[, fresh])       | Look up a plugin from a registry, optionally with config overrides.      |
| [`score`](_autosummary/lookbook.facade.html.md#lookbook.facade.score)(ref, \*, metric_id[, stores])          | Score one image against one metric.                                      |

### lookbook.facade.curate(source, `*`, k=20, scorer_ids=('random_score',), embedder_ids=(), filter_ids=(), selector_id='top_k', diagnose_clusters=0, stores=None, constraints=None)

High-level facade: ingest a source, run a pipeline, return the result.

Each plugin id may be either a string (“blur”) or a (name, kwargs)
tuple ((“blur”, {“max_side”: 256})) to override the default config.

`diagnose_clusters > 0` runs cluster-coverage diagnosis after selection
and writes the result into the report’s `notes`.

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### lookbook.facade.curate_for_character(source, `*`, k=1, face_detector='insightface', stores=None, constraints=None)

Curate the best reference image(s) of a *known* character from a pool.

Opinionated facade over [`curate()`](_autosummary/lookbook.facade.html.md#lookbook.facade.curate), tuned for the “pick the
reference image of this one character” job (IP-adapter conditioning,
model-sheet seeding): every image is scored for resolution, sharpness,
exposure and face quality, then the top `k` are taken by the
composite `face_quality` metric.

Identity is *not* scored — the pool is assumed to already be one
character, so what matters is which frame shows them most usably: in
focus, well exposed, face clearly visible and well sized. To check
whether a *generation* still matches a locked reference, use
[`lookbook.compare_to_reference()`](_autosummary/lookbook.html.md#lookbook.compare_to_reference) instead.

`face_detector` names the registered face-box scorer:

- `"insightface"` — real RetinaFace detection; needs
  `pip install lookbook[person]`. The default.
- `"mock_face"` — the deterministic centred-box detector, for tests
  and demos without the ML dependency.

Images with no detected face score `0` and sort last; the pool is
never filtered down to empty, so a small or awkward pool still yields
a best-effort pick.

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### lookbook.facade.curate_for_environment(source, `*`, k=1, stores=None, constraints=None)

Curate the best reference image(s) for a non-person subject.

Opinionated facade over [`curate()`](_autosummary/lookbook.facade.html.md#lookbook.facade.curate) for pools where face detection
is moot — environment plates, prop references, style boards. Each
image is scored for resolution, sharpness and exposure, folded into
the composite `technical_quality` metric, and the top `k` are
taken.

Unlike [`curate_for_character()`](_autosummary/lookbook.facade.html.md#lookbook.facade.curate_for_character) this needs no ML dependency — the
scorers run on Pillow + numpy (cv2 is used for sharpness when present,
with a numpy fallback otherwise).

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### lookbook.facade.resolve_plugin(reg, spec, `*`, fresh=False)

Look up a plugin from a registry, optionally with config overrides.

`spec` is either a registered name or a `(name, kwargs)` tuple. With
`fresh=True` (used for filters with internal state), returns a brand
new instance even when no overrides are given.

### lookbook.facade.score(ref, `*`, metric_id, stores=None)

Score one image against one metric. Returns the bare value.

A derived metric (such as `face_quality`) has the metrics it reads scored first.
Caches into the manifest so repeated calls are free.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)


# _autosummary/lookbook.filters.html.md

# lookbook.filters

Filters: per-image keep/drop decisions. Registered into `registry.filters`.

### Modules

| [`person`](_autosummary/lookbook.filters.person.html.md#module-lookbook.filters.person)       | Person-LoRA filters — Phase 3.   |
|----------------------------------------------------------------------------------------------|----------------------------------|
| [`technical`](_autosummary/lookbook.filters.technical.html.md#module-lookbook.filters.technical) | Phase 1 filters — cheap funnel.  |


# _autosummary/lookbook.filters.person.html.md

# lookbook.filters.person

Person-LoRA filters — Phase 3.

These read `face_box`, `face_area`, and (optionally) `head_pose` from the
manifest. Like all filters in lookbook, they keep an image when the
relevant evidence is missing — the design principle is that filters never
drop on absent annotations.

### Classes

| [`HasFace`](_autosummary/lookbook.filters.person.html.md#lookbook.filters.person.HasFace)([name])                      | Drop images with no detected face.                                     |
|---------------------------------------------------------------------------------------|------------------------------------------------------------------------|
| [`MinFaceArea`](_autosummary/lookbook.filters.person.html.md#lookbook.filters.person.MinFaceArea)([min_fraction, name])    | Drop images whose face occupies less than `min_fraction` of the frame. |
| [`MinFaceConfidence`](_autosummary/lookbook.filters.person.html.md#lookbook.filters.person.MinFaceConfidence)([threshold, name]) | Drop images whose face-detection confidence is below `threshold`.      |
| [`SingleFaceOnly`](_autosummary/lookbook.filters.person.html.md#lookbook.filters.person.SingleFaceOnly)([name])               | Drop images with more than one detected face.                          |

### *class* lookbook.filters.person.HasFace(name='has_face')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Drop images with no detected face.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.filters.person.MinFaceArea(min_fraction=0.05, name='min_face_area')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Drop images whose face occupies less than `min_fraction` of the frame.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.filters.person.MinFaceConfidence(threshold=0.5, name='min_face_confidence')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Drop images whose face-detection confidence is below `threshold`.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.filters.person.SingleFaceOnly(name='single_face_only')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Drop images with more than one detected face.

Reads `face_box.n_faces`. Useful for character LoRAs where you want
isolated subject images.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)


# _autosummary/lookbook.filters.technical.html.md

# lookbook.filters.technical

Phase 1 filters — cheap funnel.

Filters consume the manifest and return True/False per image. Two of them
(`NoExactDuplicate`, `NoNearDuplicate`) carry per-pipeline state and must
be re-instantiated for each new run; the rest are stateless.

Each filter exposes a `name` attribute (the filter id) so the run report
can attribute drops back to the rule that fired.

### Functions

| [`fresh_filter`](_autosummary/lookbook.filters.technical.html.md#lookbook.filters.technical.fresh_filter)(filter_id, \*\*overrides)   | Return a fresh instance of a registered filter.   |
|-------------------------------------------------------------------------------------------|---------------------------------------------------|

### Classes

| [`ExposureRange`](_autosummary/lookbook.filters.technical.html.md#lookbook.filters.technical.ExposureRange)([max_underexposed_frac, ...])   | Drop images that are mostly black or mostly white.                  |
|------------------------------------------------------------------------------------------------|---------------------------------------------------------------------|
| [`MinBlur`](_autosummary/lookbook.filters.technical.html.md#lookbook.filters.technical.MinBlur)([threshold, name])                    | Drop images whose Laplacian variance is below `threshold` (blurry). |
| [`MinResolution`](_autosummary/lookbook.filters.technical.html.md#lookbook.filters.technical.MinResolution)([min_long_side, name])          | Drop images whose long side is below `min_long_side` pixels.        |
| [`NoExactDuplicate`](_autosummary/lookbook.filters.technical.html.md#lookbook.filters.technical.NoExactDuplicate)([name, \_seen])              | Keep at most one image per `file_hash`.                             |
| [`NoNearDuplicate`](_autosummary/lookbook.filters.technical.html.md#lookbook.filters.technical.NoNearDuplicate)([max_distance, name, ...])    | Keep at most one image per near-duplicate cluster.                  |

### *class* lookbook.filters.technical.ExposureRange(max_underexposed_frac=0.5, max_overexposed_frac=0.5, name='exposure_range')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Drop images that are mostly black or mostly white.

Defaults: drop if more than 50% of pixels are below 16 or above 240.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.filters.technical.MinBlur(threshold=100.0, name='min_blur')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Drop images whose Laplacian variance is below `threshold` (blurry).

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.filters.technical.MinResolution(min_long_side=1024, name='min_resolution')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Drop images whose long side is below `min_long_side` pixels.

Reads the `resolution` annotation. If absent, the filter keeps the image
(under the principle that filters never drop on missing evidence).

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.filters.technical.NoExactDuplicate(name='no_exact_duplicate', \_seen=set())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Keep at most one image per `file_hash`.

The first image in iteration order to claim a hash wins; later images
with the same hash are dropped.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *class* lookbook.filters.technical.NoNearDuplicate(max_distance=5, name='no_near_duplicate', \_seen_hashes=list())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Keep at most one image per near-duplicate cluster.

Clusters are formed greedily: the first image to be visited is the
cluster representative, and any later image whose `phash` is within
`max_distance` Hamming bits is dropped.

#### keep(ref, manifest)

Return whether `ref` passes this filter.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### lookbook.filters.technical.fresh_filter(filter_id, \*\*overrides)

Return a fresh instance of a registered filter.

Stateful filters (dedup) must be re-instantiated per pipeline; the
registry holds a singleton, so call this when building a fresh pipeline.


# _autosummary/lookbook.http.html.md

# lookbook.http

HTTP surface for lookbook, built with `qh` over FastAPI.

Each HTTP route is a thin function that takes JSON-able args and returns
a JSON-able dict. The route functions are the *only* thing this module
adds — all real work is delegated to the existing facade.

Build the app with `mk_lookbook_app()` and run it with `serve()` (or use
the `lookbook serve` CLI command).

### Functions

| [`compare_to_reference`](_autosummary/lookbook.http.html.md#lookbook.http.compare_to_reference)(\*, reference_paths, ...)   | Identity/likeness of a candidate vs a locked reference (or pool).   |
|---------------------------------------------------------------------------------------------------|---------------------------------------------------------------------|
| [`curate_source`](_autosummary/lookbook.http.html.md#lookbook.http.curate_source)(source_path, \*[, k, recipe])      | Run a recipe on a directory of images.                              |
| [`get_annotations`](_autosummary/lookbook.http.html.md#lookbook.http.get_annotations)(image_id)                        | All annotations for one image (drawn from the manifest).            |
| [`get_image`](_autosummary/lookbook.http.html.md#lookbook.http.get_image)(image_id)                              | Return the raw bytes of an image by id.                             |
| [`get_run`](_autosummary/lookbook.http.html.md#lookbook.http.get_run)(run_id)                                  | One run record by id.                                               |
| [`ingest_source`](_autosummary/lookbook.http.html.md#lookbook.http.ingest_source)(source_path)                       | Ingest a directory or file.                                         |
| [`list_plugins`](_autosummary/lookbook.http.html.md#lookbook.http.list_plugins)()                                   | All registered scorers / embedders / filters / selectors.           |
| [`list_recipes`](_autosummary/lookbook.http.html.md#lookbook.http.list_recipes)()                                   | All available recipes / profiles, with their specs.                 |
| [`list_runs`](_autosummary/lookbook.http.html.md#lookbook.http.list_runs)()                                      | All run ids stored on the server.                                   |
| [`mk_lookbook_app`](_autosummary/lookbook.http.html.md#lookbook.http.mk_lookbook_app)(\*[, app])                       | Build a FastAPI app exposing the lookbook HTTP surface.             |
| [`reset_stores`](_autosummary/lookbook.http.html.md#lookbook.http.reset_stores)([stores])                           | Replace the server-wide stores.                                     |
| [`score_image`](_autosummary/lookbook.http.html.md#lookbook.http.score_image)(\*[, source_path, image_id])         | Score a single image by metric id.                                  |
| [`serve`](_autosummary/lookbook.http.html.md#lookbook.http.serve)(\*[, host, port])                          | Run the lookbook HTTP server (uvicorn under the hood).              |

### lookbook.http.compare_to_reference(`*`, reference_paths, candidate_path, embedder='arcface', threshold=0.85, aggregation='max', normalization='rescale')

Identity/likeness of a candidate vs a locked reference (or pool).

The reference-supervisor verb: returns a normalized similarity in
`[0, 1]` (1 = same identity) plus an advisory `passed` flag. Pass one
or more `reference_paths` (server-local image paths) and a single
`candidate_path`. `embedder` selects the space — `"arcface"` for
faces (default), `"clip"` / `"dinov2"` for scenes/architecture.

The pass/fail is **advisory** — the caller decides whether to act on it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.curate_source(source_path, `*`, k=20, recipe='funnel')

Run a recipe on a directory of images. Returns the run record.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.get_annotations(image_id)

All annotations for one image (drawn from the manifest).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.get_image(image_id)

Return the raw bytes of an image by id.

The server reads from `stores.images[image_id]["path"]`. If the entry
is missing, returns a 404-style error dict (FastAPI surfaces this as a
JSON response; a future iteration may switch to a streaming binary
response via FastAPI’s `Response`).

### lookbook.http.get_run(run_id)

One run record by id.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.ingest_source(source_path)

Ingest a directory or file. Records id->path in `stores.images`.

Returns the list of resolved image ids.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.list_plugins()

All registered scorers / embedders / filters / selectors.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.list_recipes()

All available recipes / profiles, with their specs.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.list_runs()

All run ids stored on the server.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.mk_lookbook_app(`*`, app=None, \*\*kwargs)

Build a FastAPI app exposing the lookbook HTTP surface.

Each function becomes a POST endpoint with a JSON body matching its
keyword arguments. Use the auto-generated `/docs` (Swagger) or
`/redoc` for interactive exploration. Disabling qh’s convention-based
routing keeps the path scheme uniform — every route is `POST /<verb>`
and takes a JSON body — which is the pattern most agent clients
(and our future MCP layer) expect.

### lookbook.http.reset_stores(stores=None)

Replace the server-wide stores. Used by tests; rare otherwise.

### lookbook.http.score_image(`*`, source_path='', image_id='', metric_id)

Score a single image by metric id.

Pass either `source_path` (file path on the server) or `image_id`
(must already have a path recorded via ingest).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.http.serve(`*`, host='127.0.0.1', port=8000, \*\*kwargs)

Run the lookbook HTTP server (uvicorn under the hood).


# _autosummary/lookbook.interactive.html.md

# lookbook.interactive

Interactive curate loop — keep the human in the loop.

The non-interactive [`lookbook.curate()`](_autosummary/lookbook.html.md#lookbook.curate) runs the pipeline once
and returns its top-k. That works for fully-automated workflows but
loses the human’s taste signal: a ranking that ranks “boring but
high-quality” images above “stylistically perfect but slightly
blurry” ones.

[`curate_interactive()`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.curate_interactive) invites the caller into the loop. Each
round:

1. The pipeline picks the top `present` undecided candidates. The duplicate
   filters also compare them with the images decided on in earlier rounds.
2. The caller’s `on_decision(refs, info)` returns an
   [`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision) saying which to keep, which to
   > reject, and whether to stop.
3. Kept refs lock into the final selection. Rejected refs leave the
   candidate pool and won’t be shown again. Everything else is
   eligible to come back next round (handy when the caller wants to
   defer a decision).
4. The loop terminates when the caller says `stop`, when the
   confirmed-kept set reaches `k`, when the candidate pool is
   exhausted (or the filters let none of it through), or when
   `max_rounds` is reached.

Two `on_decision` shapes are supported:

- A function: `on_decision(refs, info) -> InteractiveDecision`.
- A list of pre-recorded [`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision) items, applied
  one per round. Useful for tests and headless replays.

### Functions

| [`curate_interactive`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.curate_interactive)(source, \*, on_decision[, ...])   | Run the pipeline in rounds, taking keep/reject decisions per round.   |
|-------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|

### Classes

| [`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision)(\*[, keep, reject, stop])   | One round's verdict from the caller.   |
|--------------------------------------------------------------------------------------------------|----------------------------------------|

### *class* lookbook.interactive.InteractiveDecision(`*`, keep=(), reject=(), stop=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One round’s verdict from the caller.

#### keep

```
``
```

image_id\`\`s the caller wants to lock into the final
selection. They’re added immediately, removed from the
candidate pool, and not shown again.

* **Type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

#### reject

```
``
```

image_id\`\`s the caller never wants to see again in
this run.

* **Type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

#### stop

When True, the loop terminates after applying this
round’s keep/reject and returns whatever is in the
confirmed-kept set so far (clipped to `k`).

* **Type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### lookbook.interactive.curate_interactive(source, `*`, on_decision, k=20, present=8, max_rounds=20, scorer_ids=('random_score',), embedder_ids=(), filter_ids=(), selector_id='top_k', stores=None, constraints=None)

Run the pipeline in rounds, taking keep/reject decisions per round.

Args mirror [`lookbook.curate()`](_autosummary/lookbook.html.md#lookbook.curate) plus:

* **Parameters:**
  * **on_decision** ([`Union`](https://docs.python.org/3/library/typing.html#typing.Union)[[`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)[[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]], [`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision)], [`Sequence`](https://docs.python.org/3/library/typing.html#typing.Sequence)[[`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision)]]) – A callable or a pre-recorded sequence of
    [`InteractiveDecision`](_autosummary/lookbook.interactive.html.md#lookbook.interactive.InteractiveDecision). The callable receives the
    round’s top candidates and an info dict
    `{round, n_kept_so_far, n_pool_remaining}`.
  * **present** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – How many candidates to surface per round.
  * **max_rounds** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – Hard cap on iterations; a defensive guard against
    broken decision callables that never stop.
* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)
* **Returns:**
  A `RunResult` whose `kept` list is the confirmed
  set (in the order they were kept). `candidates` carries the
  same as the final round’s pre-selection candidate pool.


# _autosummary/lookbook.io.html.md

# lookbook.io

IO: ingest sources into ImageRefs, export results to disk.

### Modules

| [`ingest`](_autosummary/lookbook.io.ingest.html.md#lookbook.io.ingest)(source)   | Materialize a source into a list of ImageRefs.   |
|--------------------------------------------------------------------------------------|--------------------------------------------------|


# _autosummary/lookbook.io.ingest.html.md

# lookbook.io.ingest

### lookbook.io.ingest(source)

Materialize a source into a list of ImageRefs.

```pycon
>>> import tempfile, os
>>> with tempfile.TemporaryDirectory() as d:
...     for name in ['a.jpg', 'b.png', 'note.txt']:
...         open(os.path.join(d, name), 'wb').close()
...     refs = ingest(d)
>>> sorted(os.path.basename(r.path) for r in refs)
['a.jpg', 'b.png']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)]


# _autosummary/lookbook.manifest.html.md

# lookbook.manifest

Helpers for reading and writing the manifest.

The manifest *is* a `MutableMapping[(image_id, metric_id), Annotation]`.
This module is a tiny ergonomics layer on top — nothing here is essential
to the abstraction; it exists so callers don’t have to spell out tuple keys.

### Functions

| [`get_annotation`](_autosummary/lookbook.manifest.html.md#lookbook.manifest.get_annotation)(manifest, image_id, metric_id)   | Return the annotation if present, else None.                                 |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------|
| [`has_annotation`](_autosummary/lookbook.manifest.html.md#lookbook.manifest.has_annotation)(manifest, image_id, metric_id)   | Return whether the manifest holds an annotation for `(image_id, metric_id)`. |
| [`image_ids`](_autosummary/lookbook.manifest.html.md#lookbook.manifest.image_ids)(manifest)                             | The set of distinct image_ids that appear in the manifest.                   |
| [`iter_annotations_for`](_autosummary/lookbook.manifest.html.md#lookbook.manifest.iter_annotations_for)(manifest, image_id)        | Yield every annotation for a given image.                                    |
| [`put_annotation`](_autosummary/lookbook.manifest.html.md#lookbook.manifest.put_annotation)(manifest, annotation)            | Write an annotation to the manifest, keyed by (image_id, metric_id).         |
| [`value_of`](_autosummary/lookbook.manifest.html.md#lookbook.manifest.value_of)(manifest, image_id, metric_id[, ...])  | Return the bare value of an annotation (not the wrapper), or default.        |

### lookbook.manifest.get_annotation(manifest, image_id, metric_id)

Return the annotation if present, else None.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`Annotation`](_autosummary/lookbook.base.html.md#lookbook.base.Annotation)]

### lookbook.manifest.has_annotation(manifest, image_id, metric_id)

Return whether the manifest holds an annotation for `(image_id, metric_id)`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### lookbook.manifest.image_ids(manifest)

The set of distinct image_ids that appear in the manifest.

* **Return type:**
  [`Iterable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterable)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### lookbook.manifest.iter_annotations_for(manifest, image_id)

Yield every annotation for a given image.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`Annotation`](_autosummary/lookbook.base.html.md#lookbook.base.Annotation)]

### lookbook.manifest.put_annotation(manifest, annotation)

Write an annotation to the manifest, keyed by (image_id, metric_id).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### lookbook.manifest.value_of(manifest, image_id, metric_id, default=None)

Return the bare value of an annotation (not the wrapper), or default.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)


# _autosummary/lookbook.mcp.html.md

# lookbook.mcp

MCP surface for lookbook, built with `fastmcp`.

Each verb from `lookbook.http` is exposed as an MCP tool that an LLM
agent can call. The tool functions are intentionally the same callables
used by the HTTP layer — JSON-able args, JSON-able returns. This means
swapping between an HTTP frontend and an MCP frontend is “wire it once,
expose it twice.”

Run the server over stdio with `lookbook mcp` (the default transport
that Claude Desktop and the Anthropic SDK expect).

### Functions

| [`mcp_compare_to_reference`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_compare_to_reference)(reference_paths, ...)   | Check whether a generated image still matches a locked reference.    |
|---------------------------------------------------------------------------------------------------|----------------------------------------------------------------------|
| [`mcp_curate_source`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_curate_source)(source_path[, k, recipe])      | Run a full curation pipeline on a directory and return the K best.   |
| [`mcp_get_annotations`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_get_annotations)(image_id)                    | All annotations stored for one image.                                |
| [`mcp_get_image`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_get_image)(image_id)                          | Look up an image's path and metadata by id.                          |
| [`mcp_get_run`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_get_run)(run_id)                              | Fetch a stored run record by id.                                     |
| [`mcp_ingest_source`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_ingest_source)(source_path)                   | Scan a directory or file for images and register them on the server. |
| [`mcp_list_plugins`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_list_plugins)()                               | List every registered scorer / embedder / filter / selector.         |
| [`mcp_list_recipes`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_list_recipes)()                               | List every available curation recipe / profile.                      |
| [`mcp_list_runs`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_list_runs)()                                  | All curation runs stored on this server.                             |
| [`mcp_score_image`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mcp_score_image)(metric_id[, source_path, ...])   | Score one image against one metric and cache the result.             |
| [`mk_lookbook_mcp`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.mk_lookbook_mcp)(\*[, name])                      | Build a FastMCP server exposing the lookbook curation verbs.         |
| [`serve`](_autosummary/lookbook.mcp.html.md#lookbook.mcp.serve)(\*[, transport])                           | Run the lookbook MCP server.                                         |

### lookbook.mcp.mcp_compare_to_reference(reference_paths, candidate_path, embedder='arcface', threshold=0.85, aggregation='max', normalization='rescale')

Check whether a generated image still matches a locked reference.

The reference-supervisor verb. Embeds the candidate and the reference(s)
in the chosen space and returns a normalized identity similarity in
`[0, 1]` (1 = same identity) plus an advisory `passed` flag against the
threshold. The pass/fail is advisory — you decide whether to act on it.

* **Parameters:**
  * **reference_paths** ([`list`](https://docs.python.org/3/builtins/stdtypes.html#list)) – one or more server-local paths of the locked
    reference image(s). A pool is folded by `aggregation`.
  * **candidate_path** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – server-local path of the candidate generation.
  * **embedder** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – `"arcface"` for face identity (default), `"clip"` or
    `"dinov2"` for scenes / architecture / props.
  * **threshold** ([`float`](https://docs.python.org/3/builtins/functions.html#float)) – advisory pass/fail cutoff on the [0, 1] scale.
  * **aggregation** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – how to fold a reference pool — `"max"` (matches any
    locked view; default), `"mean"`, or `"min"`.
  * **normalization** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – cosine→[0,1] map — `"rescale"` (default) or `"clamp"`.
* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
* **Returns:**
  ```
  `
  ```

  {identity_cosine, score, passed, threshold, per_reference,
  : aggregation, n_references}\`.

### lookbook.mcp.mcp_curate_source(source_path, k=20, recipe='funnel')

Run a full curation pipeline on a directory and return the K best.

The high-level entry point. Picks K reference images from the
directory using the named recipe (cheap funnel, embeddings + facility
location, person profile, etc.). Returns a run record containing the
chosen image_ids, drop attributions per filter, optional cluster
coverage, scorer ids that ran, and run timing.

* **Parameters:**
  * **source_path** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – absolute path to the directory of candidate images.
  * **k** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – target subset size (the number of images to keep).
  * **recipe** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – a recipe / profile name. Use `list_recipes` to see options.
* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

Common recipes:

> - `random`        : placeholder, deterministic, no real scoring.
> - `funnel`        : Phase 1 cheap filter — fast, no GPU.
> - `funnel_relaxed`: same but lower thresholds for typical phone shots.
> - `diverse`       : DINOv2 embeddings + facility-location.
> - `diverse_clip`  : same with CLIP semantic embeddings.
> - `person`
>   ```rst
>   full character LoRA recipe (face detection +
>   ```

>   : ArcFace identity + pose-bin quotas).
> - `person_mock`   : person without model downloads (testing).

### lookbook.mcp.mcp_get_annotations(image_id)

All annotations stored for one image.

Includes the metric_id, value, config_hash, cost_tier, backend, and
timestamp for each annotation. Use this to understand *why* an image
was kept or rejected — the manifest holds the full provenance.

* **Parameters:**
  **image_id** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – as returned from `ingest_source` or `curate_source`.
* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mcp_get_image(image_id)

Look up an image’s path and metadata by id.

Returns `{image_id, path, n_bytes}` when found. Phase 5 returns
metadata only — agents that want the raw bytes should read the file
directly when running on the same host as the server.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mcp_get_run(run_id)

Fetch a stored run record by id.

The run record contains: kept and candidate image_ids, scorer_ids,
selector_id, started_at / finished_at timestamps, and a `report`
block with drop attributions and (when applicable) cluster coverage.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mcp_ingest_source(source_path)

Scan a directory or file for images and register them on the server.

Records `image_id -> path` in the server’s image store so later calls
(`score_image`, `get_image`, `curate_source`) can refer to images by
id. Returns the list of image_ids and the count.

* **Parameters:**
  **source_path** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – absolute path on the server’s filesystem.
* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mcp_list_plugins()

List every registered scorer / embedder / filter / selector.

Use this to discover available metric_ids for `score_image` and to
understand what capabilities each recipe is wiring together.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mcp_list_recipes()

List every available curation recipe / profile.

Returns a dict where each value is a recipe spec describing the
scorers, embedders, filters, selector, and default constraints. Use
this first to see what `curate_source` will accept for the `recipe`
argument.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mcp_list_runs()

All curation runs stored on this server.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mcp_score_image(metric_id, source_path='', image_id='')

Score one image against one metric and cache the result.

Pass either `source_path` (a path on the server) or `image_id` (must
already be registered via `ingest_source`). Returns the metric value;
re-running with the same metric_id and config is free.

* **Parameters:**
  * **metric_id** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – a registered scorer name (see `list_plugins`).
  * **source_path** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – optional, the path to the image.
  * **image_id** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – optional, an id from a previous `ingest_source`.
* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.mcp.mk_lookbook_mcp(`*`, name='lookbook')

Build a FastMCP server exposing the lookbook curation verbs.

Each verb becomes an MCP tool. The agent’s typical sequence is:

> list_recipes() -> pick a recipe
> curate_source(path, k, recipe) -> get back a run record
> get_annotations(image_id) -> understand why each kept image won
> get_run(run_id) -> review the full report

The server uses the same Stores singleton as `lookbook.http`, so an
HTTP server and an MCP server backed by the same data folder share
the manifest and the runs index.

### lookbook.mcp.serve(`*`, transport='stdio', \*\*kwargs)

Run the lookbook MCP server.

The default transport is stdio — the protocol Claude Desktop and the
Anthropic SDK expect when launching an MCP server as a subprocess.
Pass `transport="http"` (and a port via kwargs) for HTTP-streamable
transport.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)


# _autosummary/lookbook.pipeline.html.md

# lookbook.pipeline

Pipeline orchestrator.

A `Pipeline` is a list of scorers (and, later, filters/embedders) plus a
final selector. Running it:

1. Topologically orders the scorers by their `requires` declarations.
2. Walks them in cost-tier order, writing results to the manifest.
3. Hands the surviving candidates plus the read-only manifest to the
   selector.

The orchestration is a hand-rolled topo walk. Swapping in `meshed.DAG` for
richer dependency graphs and caching was planned but never taken up; nothing
in the package imports `meshed`. Whoever does make that switch: the
`Scorer.requires` field is already the dependency graph.

### Classes

| [`Pipeline`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.Pipeline)([scorers, embedders, filters, ...])    | An ordered set of scorers + embedders + filters + a final selector.   |
|--------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|
| [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)(run_id, kept, candidates, ...[, ...]) | The result of running a pipeline.                                     |

### *class* lookbook.pipeline.Pipeline(scorers=list(), embedders=list(), filters=list(), selector=None, diagnose_clusters=0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An ordered set of scorers + embedders + filters + a final selector.

#### run(candidates, `*`, k, stores=None, constraints=None, run_id=None)

Score, embed, filter, and select.

`stores` defaults to in-memory. Pass `get_stores()` for the user’s
app data folder defaults.

* **Return type:**
  [`RunResult`](_autosummary/lookbook.pipeline.html.md#lookbook.pipeline.RunResult)

### *class* lookbook.pipeline.RunResult(run_id, kept, candidates, selector_id, scorer_ids, started_at, finished_at, report=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The result of running a pipeline.

#### to_record()

Return the run as a JSON-serialisable dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)


# _autosummary/lookbook.profiles.html.md

# lookbook.profiles

Subject profiles — declarative recipes loaded from YAML.

A profile is just a recipe with a name and a YAML file. The schema mirrors
the in-code `RECIPES` dict in `lookbook/__main__.py`:

> name: person
> description: short description shown in `lookbook list-recipes`
> scorers: [scorer_id, …]
> embedders: [embedder_id, …]   # optional
> filters: [filter_id, …]       # may include [name, kwargs] entries
> selector: selector_id           # may be [name, kwargs]
> diagnose_clusters: 12           # optional
> constraints: { … }            # default constraints (e.g. quotas)

Profiles ship in `lookbook/profiles/*.yaml`. Users can override or add
profiles by dropping YAML files into `<config_root>/profiles/` (resolved
via `config2py`).

### Functions

| [`list_profiles`](_autosummary/lookbook.profiles.html.md#lookbook.profiles.list_profiles)()   | All profile names available, shipped + user-defined.    |
|--------------------------------------------------------------------|---------------------------------------------------------|
| [`load`](_autosummary/lookbook.profiles.html.md#lookbook.profiles.load)(name)        | Load a profile by name, returning a recipe-shaped dict. |

### lookbook.profiles.list_profiles()

All profile names available, shipped + user-defined.

User profiles override shipped ones with the same name.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### lookbook.profiles.load(name)

Load a profile by name, returning a recipe-shaped dict.

Raises `KeyError` if the profile is unknown.

```pycon
>>> spec = load("person")
>>> "scorers" in spec
True
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)


# _autosummary/lookbook.refs.html.md

# lookbook.refs

Concrete `ImageRef` implementations.

Refs are the unit of identity in lookbook. The orchestrator passes refs
around; scorers open them lazily; the manifest is keyed by `image_id`.

Three impls are provided here. None of them require Pillow at import time;
`open()` defers the import.

All three expose `local_path(cache_dir=None) -> str` — a path on the
local filesystem that the bytes are reachable through. Path refs return
their existing path; bytes/url refs materialize once into a content-
addressed cache and reuse the result. This is the ergonomic surface for
downstream tools that want a file (e.g. ffmpeg, lookbook → fal upload).

### Functions

| [`to_local_path`](_autosummary/lookbook.refs.html.md#lookbook.refs.to_local_path)(ref, \*[, cache_dir])   | Return a filesystem path where the bytes of `ref` can be read.   |
|----------------------------------------------------------------------------------------|------------------------------------------------------------------|

### Classes

| [`BytesImageRef`](_autosummary/lookbook.refs.html.md#lookbook.refs.BytesImageRef)(payload[, image_id, metadata])     | An image stored as raw bytes in memory.   |
|---------------------------------------------------------------------------------------------------|-------------------------------------------|
| [`PathImageRef`](_autosummary/lookbook.refs.html.md#lookbook.refs.PathImageRef)(path[, image_id, metadata])         | An image referenced by filesystem path.   |
| [`UrlImageRef`](_autosummary/lookbook.refs.html.md#lookbook.refs.UrlImageRef)(url[, image_id, metadata, \_cached]) | An image referenced by URL.               |

### *class* lookbook.refs.BytesImageRef(payload, image_id='', metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An image stored as raw bytes in memory.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.refs.html.md#lookbook.refs.BytesImageRef.bytes)

#### local_path(`*`, cache_dir=None)

Materialize the bytes into a file (cached by image_id).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### open()

Open the image (a PIL image).

### *class* lookbook.refs.PathImageRef(path, image_id='', metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An image referenced by filesystem path.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.refs.html.md#lookbook.refs.PathImageRef.bytes)

#### local_path(`*`, cache_dir=None)

Return the existing on-disk path. `cache_dir` is ignored.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### open()

Open the image (a PIL image).

### *class* lookbook.refs.UrlImageRef(url, image_id='', metadata=dict(), \_cached=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An image referenced by URL.

The bytes are fetched on first access and cached on the instance.

#### bytes()

Return the raw image bytes.

* **Return type:**
  [`bytes`](_autosummary/lookbook.refs.html.md#lookbook.refs.UrlImageRef.bytes)

#### local_path(`*`, cache_dir=None)

Download (once) and return the local path.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### open()

Open the image (a PIL image).

### lookbook.refs.to_local_path(ref, `*`, cache_dir=None)

Return a filesystem path where the bytes of `ref` can be read.

Works on any object that exposes `.local_path(cache_dir)` — i.e.
every concrete `ImageRef` shipped with lookbook. Provided as a
free function so downstream code doesn’t need to know which subtype
it has.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)


# _autosummary/lookbook.report.html.md

# lookbook.report

Run report — what happened during a curation pass.

The report is the user-facing artifact alongside the kept set. It explains
*why* images were dropped and what the kept set looks like, in terms a
human (or an LLM agent) can act on.

Phase 1 ships the drop-attribution part. Coverage / set-level diagnosis
lands in Phase 2 alongside embeddings.

### Functions

| [`attribute_drops`](_autosummary/lookbook.report.html.md#lookbook.report.attribute_drops)(candidates, filters, manifest)   | Apply filters in order, attributing each drop to the first filter that rejected it.   |
|---------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------|

### Classes

| [`Report`](_autosummary/lookbook.report.html.md#lookbook.report.Report)([n_candidates, n_survivors, n_kept, ...])   | Summary of a pipeline run.   |
|-----------------------------------------------------------------------------------------------------|------------------------------|

### *class* lookbook.report.Report(n_candidates=0, n_survivors=0, n_kept=0, dropped_by_filter=dict(), scorer_ids=list(), selector_id='', notes=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Summary of a pipeline run.

#### human()

Render a short human-readable summary.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### to_dict()

Return the report as a plain dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.report.attribute_drops(candidates, filters, manifest)

Apply filters in order, attributing each drop to the first filter
that rejected it.

Returns (survivors, drop_counts_by_filter_name).

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]]


# _autosummary/lookbook.scorers.html.md

# lookbook.scorers

Scorers: per-image annotation producers.

Each submodule registers its scorers into `lookbook.registry.scorers` on
import. Heavy ML deps must be lazy-imported inside scorer methods, never at
module top.

### Modules

| [`identity`](_autosummary/lookbook.scorers.identity.html.md#module-lookbook.scorers.identity)   | Cross-image identity / likeness scorer — compare a candidate to a reference.   |
|----------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`person`](_autosummary/lookbook.scorers.person.html.md#module-lookbook.scorers.person)       | Person-LoRA scorers — Phase 3.                                                 |
| [`technical`](_autosummary/lookbook.scorers.technical.html.md#module-lookbook.scorers.technical) | Technical scorers — Phase 0/1.                                                 |


# _autosummary/lookbook.scorers.identity.html.md

# lookbook.scorers.identity

Cross-image identity / likeness scorer — compare a candidate to a reference.

Every scorer in [`lookbook.scorers`](_autosummary/lookbook.scorers.html.md#module-lookbook.scorers) rates a *single* image’s technical or
face quality. This module adds the missing primitive: a scorer that **compares**
a candidate image against a locked **reference** (or a pool of references) and
returns an identity-similarity number in `[0, 1]` (1 = same identity).

This is the measurement substrate for a “reference supervisor” — answering
 *“does this generation still match the locked reference?”* with a number a
caller can gate on. It reuses lookbook’s existing embedders unchanged:

- `arcface` (InsightFace `buffalo_l`) for **face identity** — the default;
  neither CLIP nor DINOv2 reliably says “same person”.
- `clip` / `dinov2` for **non-face subjects** (locations, architecture,
  props) — injected via the same `embedder=` seam.

## Design notes

- **The embedder is injected, never hard-wired.** [`IdentitySimilarity`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.IdentitySimilarity)
  accepts an [`Embedder`](_autosummary/lookbook.base.html.md#lookbook.base.Embedder), a registry name (resolved
  lazily), or a bare `embed_fn(ref) -> vector` callable. This keeps the heavy
  ML deps (torch / insightface) behind lookbook’s usual lazy boundary —
  importing this module pulls in nothing heavy — and makes the cosine math
  unit-testable with a fake embedder returning known vectors.
- **The reference is embedded once.** Pass a precomputed `reference_embedding`
  (a single vector or a stacked array of vectors for a pool), or a reference
  image / list of images that the scorer embeds **once at construction** and
  caches. Candidates are never made to pay for re-embedding the reference.
- **Set aggregation** is explicit: when the reference is a pool, the per-view
  similarities are aggregated by `aggregation` (default `"max"` — “matches
  *any* locked view”, the right default for a supervisor; `"mean"` is the
  stricter “matches the *average* view”).
- The result carries a `passed` flag against an injectable `threshold`.
  This is **advisory** — the consumer (e.g. reelee’s reference supervisor)
  decides whether to hard-block. Nothing here raises on a low score.

### Module Attributes

| [`DFLT_THRESHOLD`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.DFLT_THRESHOLD)     | Default normalized-similarity threshold for the advisory pass/fail gate.   |
|---------------------------------------------------------------------|----------------------------------------------------------------------------|
| [`DFLT_EMBEDDER`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.DFLT_EMBEDDER)      | Default embedder used when none is injected.                               |
| [`DFLT_AGGREGATION`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.DFLT_AGGREGATION)   | How to fold a pool of per-reference similarities into one number.          |
| [`DFLT_NORMALIZATION`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.DFLT_NORMALIZATION) | How to map a cosine in `[-1, 1]` onto `[0, 1]`.                            |
| [`METRIC_ID`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.METRIC_ID)          | The metric_id this scorer writes to the manifest.                          |

### Functions

| [`compare_to_reference`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.compare_to_reference)(reference_image, ...[, ...])   | Compare a candidate to a reference in one call → [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult).   |
|------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------|
| [`cosine_similarity`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.cosine_similarity)(u, v)                             | Cosine similarity in `[-1, 1]` between two vectors.                                                                   |
| [`normalize_cosine`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.normalize_cosine)(cosine, \*[, normalization])       | Map a cosine in `[-1, 1]` onto `[0, 1]` (1 = identical direction).                                                    |

### Classes

| [`IdentitySimilarity`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.IdentitySimilarity)([metric_id, cost_tier, ...])   | Score a candidate image's identity-likeness to a locked reference.      |
|----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------|
| [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult)(identity_cosine, score, ...)     | Outcome of comparing a candidate against a (possibly pooled) reference. |

### lookbook.scorers.identity.DFLT_AGGREGATION *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'max'*

How to fold a pool of per-reference similarities into one number.

### lookbook.scorers.identity.DFLT_EMBEDDER *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'arcface'*

Default embedder used when none is injected. `"arcface"` is the identity
space; swap for `"clip"` / `"dinov2"` for non-face subjects.

### lookbook.scorers.identity.DFLT_NORMALIZATION *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'rescale'*

How to map a cosine in `[-1, 1]` onto `[0, 1]`.

- `"rescale"`: `(cos + 1) / 2` — order-preserving over the full range;
  the safe default for any embedder (CLIP/DINOv2 cosines can go negative).
- `"clamp"`: `max(0, cos)` — for L2-normalized identity spaces where a
  negative cosine just means “unrelated” and should floor at 0.

### lookbook.scorers.identity.DFLT_THRESHOLD *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 0.85*

Default normalized-similarity threshold for the advisory pass/fail gate.
On the `[0, 1]` scale (1 = same identity). 0.85 mirrors the common
ArcFace “same person” operating point; owner-tunable per call.

### *class* lookbook.scorers.identity.IdentitySimilarity(metric_id='identity_similarity', cost_tier=2, requires=(), backend='lookbook:identity_similarity', reference_embedding=None, reference_image=None, reference_images=None, embedder='arcface', threshold=0.85, aggregation='max', normalization='rescale')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Score a candidate image’s identity-likeness to a locked reference.

Unlike the single-image scorers, this one is **stateful by reference**:
it holds the reference embedding(s) and compares each candidate against
them. Construct one per locked subject, then `score` every generation.

Construction (provide exactly one of the reference inputs):

- `reference_embedding` — a precomputed vector (1-D) or pool (2-D /
  sequence of vectors). Cheapest; the reference is never re-embedded.
- `reference_image` — a single [`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef) (or
  anything the injected embedder accepts), embedded **once** at
  construction and cached.
- `reference_images` — a pool of refs, each embedded once.

Parameters (keyword-only past the embedder seam):

- `embedder` — registry name (`"arcface"` default), an `Embedder`
  object, or a bare `embed_fn(ref) -> vector` callable. Injectable so
  tests pass a fake embedder and non-face subjects pass `"clip"` /
  `"dinov2"`.
- `threshold` — advisory pass/fail cutoff on the `[0, 1]` scale.
- `aggregation` — `"max"` (default) | `"mean"` | `"min"` over the
  reference pool.
- `normalization` — cosine → `[0, 1]` map; see `DFLT_NORMALIZATION`.

The `score(ref, manifest)` method returns a JSON-able dict (see
[`SimilarityResult.as_dict()`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult.as_dict)) so it persists through the manifest’s
default codec. Use [`compare_to_reference()`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.compare_to_reference) for a one-call facade that
returns the typed [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult).

#### compare(ref)

Compare one candidate ref against the reference; typed result.

* **Return type:**
  [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult)

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Scorer-protocol entry point — returns the JSON-able result dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.scorers.identity.METRIC_ID *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'identity_similarity'*

The metric_id this scorer writes to the manifest.

### *class* lookbook.scorers.identity.SimilarityResult(identity_cosine, score, passed, threshold, per_reference=tuple(), aggregation='max', n_references=0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Outcome of comparing a candidate against a (possibly pooled) reference.

#### identity_cosine

The aggregated **raw cosine** in `[-1, 1]` (pre-normalization). The
`identity_cosine` name is kept for the supervisor’s vocabulary even
when the embedder is CLIP/DINOv2 — it is the cosine in whatever space
the embedder defines.

* **Type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

#### score

The aggregated similarity normalized to `[0, 1]` (1 = same identity).
This is what the gate compares against `threshold`.

* **Type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

#### passed

`score >= threshold`. **Advisory only** — the consumer decides
whether to act on it.

* **Type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### threshold

The threshold used for `passed` (on the `[0, 1]` scale).

* **Type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

#### per_reference

The per-reference normalized similarities before aggregation. Length
is the size of the reference pool. Lets callers see *which* locked view
matched (e.g. `argmax` for `aggregation="max"`).

* **Type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

#### aggregation

The aggregation applied over `per_reference`.

* **Type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### n_references

Size of the reference pool.

* **Type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

#### as_dict()

JSON-able view (what the scorer writes to the manifest).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### lookbook.scorers.identity.compare_to_reference(reference_image, candidate_image, `*`, embedder='arcface', threshold=0.85, aggregation='max', normalization='rescale')

Compare a candidate to a reference in one call → [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult).

The supervisor’s headline verb. `reference_image` may be a single image
ref or a **pool** (any sequence of refs) — the pool is embedded once and
folded by `aggregation`. `candidate_image` is a single ref.

All inputs are whatever the injected `embedder` accepts — typically an
[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef), but with a fake/callable embedder they
can be anything (tests pass plain ids).

* **Parameters:**
  * **embedder** ([`Union`](https://docs.python.org/3/library/typing.html#typing.Union)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), Embedder, [`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)[[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)], [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]) – Registry name (`"arcface"` default for faces; `"clip"` / `"dinov2"`
    for scenes/architecture), an `Embedder` object, or a bare
    `embed_fn(x) -> vector` callable.
  * **threshold** ([`float`](https://docs.python.org/3/builtins/functions.html#float)) – Advisory pass/fail cutoff on the `[0, 1]` scale (1 = same identity).
  * **aggregation** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – How to fold a reference pool — `"max"` (default), `"mean"`, `"min"`.
  * **normalization::** – Cosine → `[0, 1]` map — `"rescale"` (default) or `"clamp"`.
* **Returns:**
  `.score` (∈ `[0, 1]`), `.passed` (advisory), `.identity_cosine`
  (raw cosine), and the per-reference breakdown.
* **Return type:**
  [`SimilarityResult`](_autosummary/lookbook.scorers.identity.html.md#lookbook.scorers.identity.SimilarityResult)

### lookbook.scorers.identity.cosine_similarity(u, v)

Cosine similarity in `[-1, 1]` between two vectors.

Safe against unnormalized inputs and zero vectors (returns 0.0 when either
has zero magnitude, which is what a no-face ArcFace embedding yields).

```pycon
>>> cosine_similarity(np.array([1.0, 0.0]), np.array([1.0, 0.0]))
1.0
>>> cosine_similarity(np.array([1.0, 0.0]), np.array([-1.0, 0.0]))
-1.0
>>> cosine_similarity(np.array([1.0, 0.0]), np.array([0.0, 1.0]))
0.0
>>> cosine_similarity(np.array([0.0, 0.0]), np.array([1.0, 0.0]))
0.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### lookbook.scorers.identity.normalize_cosine(cosine, `*`, normalization='rescale')

Map a cosine in `[-1, 1]` onto `[0, 1]` (1 = identical direction).

```pycon
>>> normalize_cosine(1.0)
1.0
>>> normalize_cosine(-1.0)
0.0
>>> normalize_cosine(0.0)
0.5
>>> normalize_cosine(-0.3, normalization="clamp")
0.0
>>> normalize_cosine(0.6, normalization="clamp")
0.6
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)


# _autosummary/lookbook.scorers.person.html.md

# lookbook.scorers.person

Person-LoRA scorers — Phase 3.

Two backends ship for face detection:

- `MockFaceDetect`: synthesizes a centered face box, deterministic, no deps.
  Used by tests and by users who already have face boxes from another tool.
- `InsightFaceDetect`: real RetinaFace + landmarks + (optionally) gender/age,
  lazy-imported. Use for production.

Both write to the same `face_box` metric_id. They are distinguished by
`config_hash` so the cache invalidates if the user swaps backends.

Downstream scorers (`FaceArea`, `HeadPose`, `FaceQualityProxy`) read
`face_box` from the manifest via the `requires` mechanism. They never touch
the detector directly — the orchestrator runs the detector first.

The value shape of `face_box` (when a face is detected):

> {
> : “x1”: int, “y1”: int, “x2”: int, “y2”: int,
>   “confidence”: float,         # detector score
>   “n_faces”: int,              # total faces detected before keeping the largest
>   “landmarks”: list | None,    # 5 (x, y) pairs if available, else None

> }

When no face is detected, the value is `None`.

### Classes

| [`FaceArea`](_autosummary/lookbook.scorers.person.html.md#lookbook.scorers.person.FaceArea)([metric_id, cost_tier, requires, ...])   | Face area as a fraction of total image area, plus a size bin.                           |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------|
| [`FaceQualityProxy`](_autosummary/lookbook.scorers.person.html.md#lookbook.scorers.person.FaceQualityProxy)([metric_id, cost_tier, ...])     | Combine detector confidence, face area, and (optionally) blur into a single 0..1 score. |
| [`InsightFaceDetect`](_autosummary/lookbook.scorers.person.html.md#lookbook.scorers.person.InsightFaceDetect)([metric_id, cost_tier, ...])    | RetinaFace face detection via insightface.                                              |
| [`MockFaceDetect`](_autosummary/lookbook.scorers.person.html.md#lookbook.scorers.person.MockFaceDetect)([metric_id, cost_tier, ...])       | Deterministic face detector — synthesizes one centered box per image.                   |
| [`MockHeadPose`](_autosummary/lookbook.scorers.person.html.md#lookbook.scorers.person.MockHeadPose)([metric_id, cost_tier, ...])         | Synthetic head pose — deterministic from image_id.                                      |
| [`SixDRepNetHeadPose`](_autosummary/lookbook.scorers.person.html.md#lookbook.scorers.person.SixDRepNetHeadPose)([metric_id, cost_tier, ...])   | Head-pose estimation via 6DRepNet (lazy-imported).                                      |

### *class* lookbook.scorers.person.FaceArea(metric_id='face_area', cost_tier=1, requires=('face_box', 'resolution'), backend='derived')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Face area as a fraction of total image area, plus a size bin.

Reads `face_box` and `resolution`. Both must be present upstream — the
orchestrator’s topo-sort handles this via the `requires` field.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### *class* lookbook.scorers.person.FaceQualityProxy(metric_id='face_quality', cost_tier=1, requires=('face_box', 'face_area'), backend='derived', blur_normalization=500.0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Combine detector confidence, face area, and (optionally) blur into a
single 0..1 score.

This is a stand-in for true face image quality assessment (FIQA — see
SDD-FIQA, CR-FIQA, CLIB-FIQA in the design report). Real FIQA needs a
purpose-trained model; the proxy here is a reasonable default for
Phase 3 that uses only signals already in the manifest.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### *class* lookbook.scorers.person.InsightFaceDetect(metric_id='face_box', cost_tier=1, requires=(), backend='insightface:retinaface', model_name='buffalo_l', det_size=640)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

RetinaFace face detection via insightface.

Returns the largest face if multiple are present. `n_faces` records the
pre-filter count so a downstream filter can drop multi-face images.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

### *class* lookbook.scorers.person.MockFaceDetect(metric_id='face_box', cost_tier=1, requires=(), backend='lookbook:mock_face', simulate_no_face=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Deterministic face detector — synthesizes one centered box per image.

Useful for tests and for end-to-end demos without a real detector. The
box covers the central 60% of the image (or 0% if `simulate_no_face`
is set, in which case the face_box value is None).

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

### *class* lookbook.scorers.person.MockHeadPose(metric_id='head_pose', cost_tier=1, requires=('face_box',), backend='lookbook:mock_pose')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Synthetic head pose — deterministic from image_id.

Yaw distributed roughly uniformly in [-90, 90]; pitch/roll narrower.
Useful for testing the QuotaSelector without a real head-pose model.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

### *class* lookbook.scorers.person.SixDRepNetHeadPose(metric_id='head_pose', cost_tier=2, requires=('face_box',), backend='sixdrepnet', config_version='v1')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Head-pose estimation via 6DRepNet (lazy-imported).

See [https://github.com/thohemp/6DRepNet](https://github.com/thohemp/6DRepNet) for the reference implementation.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.


# _autosummary/lookbook.scorers.technical.html.md

# lookbook.scorers.technical

Technical scorers — Phase 0/1.

Phase 0 ships `RandomScore` (placeholder for end-to-end orchestration).

Phase 1 adds the cheap-funnel scorers — these run on CPU with Pillow + numpy
as the base path, falling back to richer backends (cv2, imagehash) when
they’re available. None of them require torch or any GPU dep.

metric_id     | tier | requires    | needs                |
<br/>

```
|---------------|
```

——

```
|-------------|
```

———————-|
| resolution    | T0   | —           | Pillow               |
| file_hash     | T0   | —           | stdlib               |
| phash         | T1   | —           | imagehash (optional) |
| blur          | T1   | —           | numpy (cv2 optional) |
| exposure      | T1   | —           | numpy + Pillow       |

### Functions

| [`phash_distance`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.phash_distance)(a, b)   | Hamming distance between two hex-encoded perceptual hashes.   |
|-------------------------------------------------------------------------|---------------------------------------------------------------|

### Classes

| [`Blur`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.Blur)([metric_id, cost_tier, requires, ...])       | Variance of Laplacian — higher means sharper.                  |
|----------------------------------------------------------------------------------------------------|----------------------------------------------------------------|
| [`Exposure`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.Exposure)([metric_id, cost_tier, requires, ...])   | Exposure characterization from the grayscale histogram.        |
| [`FileHash`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.FileHash)([metric_id, cost_tier, requires, ...])   | SHA1 of the raw image bytes — exact-duplicate detection.       |
| [`PerceptualHash`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.PerceptualHash)([metric_id, cost_tier, ...])       | Perceptual hash for near-duplicate detection.                  |
| [`RandomScore`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.RandomScore)([metric_id, cost_tier, ...])          | Deterministic pseudo-random score in [0, 1) keyed by image_id. |
| [`Resolution`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.Resolution)([metric_id, cost_tier, requires, ...]) | Image dimensions and long-side.                                |
| [`TechnicalQuality`](_autosummary/lookbook.scorers.technical.html.md#lookbook.scorers.technical.TechnicalQuality)([metric_id, cost_tier, ...])     | Composite 0..1 technical-quality score.                        |

### *class* lookbook.scorers.technical.Blur(metric_id='blur', cost_tier=1, requires=(), backend='cv2-or-numpy', max_side=512)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Variance of Laplacian — higher means sharper. T1.

Uses cv2 when available (the canonical implementation); otherwise falls
back to a small numpy 3x3 kernel convolution. Numbers are comparable to
the cv2 path within a few percent on natural images.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### *class* lookbook.scorers.technical.Exposure(metric_id='exposure', cost_tier=1, requires=(), backend='numpy', max_side=512)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Exposure characterization from the grayscale histogram. T1.

Returns mean, std, and key percentiles. Together they let a downstream
filter say “drop images that are mostly black or mostly white.”

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### *class* lookbook.scorers.technical.FileHash(metric_id='file_hash', cost_tier=0, requires=(), backend='stdlib:sha1')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

SHA1 of the raw image bytes — exact-duplicate detection. T0.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### *class* lookbook.scorers.technical.PerceptualHash(metric_id='phash', cost_tier=1, requires=(), backend='imagehash', algorithm='phash')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Perceptual hash for near-duplicate detection. T1.

Uses `imagehash` (MIT) when available; result is the hex string of the
hash. The default algorithm is `phash` (DCT-based). Hamming distance
between hex strings (over hash bits) is the standard near-dup metric;
`lookbook.scorers.technical.phash_distance` provides it.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

### *class* lookbook.scorers.technical.RandomScore(metric_id='random_score', cost_tier=0, requires=(), seed=0, backend='lookbook:random')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Deterministic pseudo-random score in [0, 1) keyed by image_id.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### *class* lookbook.scorers.technical.Resolution(metric_id='resolution', cost_tier=0, requires=(), backend='Pillow')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Image dimensions and long-side. T0 — header read, no decode.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### *class* lookbook.scorers.technical.TechnicalQuality(metric_id='technical_quality', cost_tier=1, requires=('blur', 'exposure', 'resolution'), backend='derived', blur_normalization=500.0, target_long_side=1024, clipping_penalty=2.0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Composite 0..1 technical-quality score. T1, derived.

Reads `blur`, `exposure`, and `resolution` from the manifest (the
orchestrator’s topo-sort runs them first via `requires`) and folds
them into one rankable number. This is the non-face counterpart of
`face_quality`: it gives `top_k` a single metric for curating image
pools where no face is involved — environment plates, prop refs,
style boards.

The blend is sharpness-dominant (a soft or blown reference is the
worst failure mode), with exposure clipping and resolution as
secondary terms. `blur` missing yields a neutral 0.5 sharpness so a
pool scored without the blur scorer still ranks by exposure + size.

#### *property* config_hash *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

changes whenever a setting that affects its output changes.

* **Type:**
  Cache key for this component

#### score(ref, manifest)

Score `ref`; the result is stored in the manifest under this scorer’s id.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### lookbook.scorers.technical.phash_distance(a, b)

Hamming distance between two hex-encoded perceptual hashes.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)


# _autosummary/lookbook.selectors.html.md

# lookbook.selectors

Selectors: choose K from N given the manifest.

Each submodule registers its selectors into `lookbook.registry.selectors`.

### Modules

| [`quota`](_autosummary/lookbook.selectors.quota.html.md#module-lookbook.selectors.quota)           | Quota-aware selection: pick K from N with per-bin budgets.            |
|--------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|
| [`submodular`](_autosummary/lookbook.selectors.submodular.html.md#module-lookbook.selectors.submodular) | Submodular selectors over embedding spaces.                           |
| [`topk`](_autosummary/lookbook.selectors.topk.html.md#module-lookbook.selectors.topk)             | Top-K selector: pick the K highest-scoring images by a single metric. |


# _autosummary/lookbook.selectors.quota.html.md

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

| [`QuotaSelector`](_autosummary/lookbook.selectors.quota.html.md#lookbook.selectors.quota.QuotaSelector)([selector_id, bin_metric_id, ...])   | Per-bin quota selection wrapping an inner Selector.   |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------|

### *class* lookbook.selectors.quota.QuotaSelector(selector_id='quota', bin_metric_id='head_pose.yaw_bin', inner_selector_id='top_k', inner_overrides=dict(), strict=False, embedding_space=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Per-bin quota selection wrapping an inner Selector.

#### select(candidates, manifest, k, constraints=None)

Choose the images to keep from the scored candidates.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)]


# _autosummary/lookbook.selectors.submodular.html.md

# lookbook.selectors.submodular

Submodular selectors over embedding spaces.

Phase 2 ships a greedy facility-location selector implemented in pure
numpy. It’s the right default for “best K from N” when diversity matters:

> f(S) = sum over y in V of max over x in S of similarity(x, y)

> > + alpha \* sum over x in S of quality(x)     # quality on a 0..1 scale

The greedy algorithm gives a (1 - 1/e) ≈ 0.63 approximation guarantee.
For typical curation sizes (N ≤ 1000, K ≤ 50), pure numpy is fast enough
and avoids the `apricot` dependency. For larger pools, swap in `apricot`’s
optimized lazy-greedy via the same Selector protocol.

Embeddings are not read from the manifest directly. The pipeline pre-fetches
them from `stores.embeddings[space_id]` and passes them via
`constraints["embeddings"]` as a `dict[image_id, np.ndarray]`.

### Classes

| [`FacilityLocation`](_autosummary/lookbook.selectors.submodular.html.md#lookbook.selectors.submodular.FacilityLocation)([selector_id, ...])   | Greedy facility-location subset selection.   |
|-----------------------------------------------------------------------------------------|----------------------------------------------|

### *class* lookbook.selectors.submodular.FacilityLocation(selector_id='facility_location', embedding_space='dinov2_base', quality_metric_id='', weight_quality=0.0, weight_diversity=1.0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Greedy facility-location subset selection.

The objective is:

```default
f(S) = sum_y max_{x in S} sim(x, y)  +  weight_quality * sum_{x in S} q(x)
```

where `sim` is cosine similarity (assumes embeddings are L2-normalized;
if they are not, the selector normalizes them first) and `q(x)` is the
annotation `quality_metric_id` for `x`, defaulting to 0 when absent. A metric that
goes outside 0..1 is spread over 0..1 among the candidates, so that its unit does
not matter. The first term adds up over all candidates, and quality over the chosen
ones: a `weight_quality` of 1 weighs the best quality like representing one more
candidate.

`weight_quality=0` gives a pure-diversity selection. `weight_quality`
around 1 typically works well for “diverse but high-quality.”

#### select(candidates, manifest, k, constraints=None)

Choose the images to keep from the scored candidates.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)]


# _autosummary/lookbook.selectors.topk.html.md

# lookbook.selectors.topk

Top-K selector: pick the K highest-scoring images by a single metric.

### Classes

| [`TopK`](_autosummary/lookbook.selectors.topk.html.md#lookbook.selectors.topk.TopK)([metric_id, selector_id, descending])   | Sort candidates by `metric_id` (descending) and take the first K.   |
|-----------------------------------------------------------------------------------------------|---------------------------------------------------------------------|

### *class* lookbook.selectors.topk.TopK(metric_id='random_score', selector_id='top_k', descending=True)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Sort candidates by `metric_id` (descending) and take the first K.

#### select(candidates, manifest, k, constraints=None)

Choose the images to keep from the scored candidates.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ImageRef`](_autosummary/lookbook.base.html.md#lookbook.base.ImageRef)]


# _autosummary/lookbook.store.html.md

# lookbook.store

Repository pattern for lookbook persistence.

Three stores hold the package’s state. All three are MutableMappings so the
backend (filesystem, SQLite, S3, Mongo, in-memory) is swappable:

- `images`: image_id -> record about the image, e.g. `{"path": ...}`
- `manifest`: “image_id–metric_id” -> Annotation (as dict via codec)
- `runs`: run_id -> run record (recipe, kept set, report)

The default factory wires everything to JSON-on-disk under the user’s app
data folder (via config2py). Tests pass `dict()` everywhere to skip I/O.

### Functions

| [`get_stores`](_autosummary/lookbook.store.html.md#lookbook.store.get_stores)(\*[, root, images_store, ...])   | Build the lookbook Stores bundle.                             |
|----------------------------------------------------------------------------------------------|---------------------------------------------------------------|
| [`manifest_codec`](_autosummary/lookbook.store.html.md#lookbook.store.manifest_codec)(store)                       | Wrap a string-keyed JSON-dict store so it speaks Annotations. |

### Classes

| [`Stores`](_autosummary/lookbook.store.html.md#lookbook.store.Stores)(images, manifest, runs, embeddings[, ...])   | Bundle of all stores lookbook uses for persistence.   |
|------------------------------------------------------------------------------------------------------|-------------------------------------------------------|

### *class* lookbook.store.Stores(images, manifest, runs, embeddings, root=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Bundle of all stores lookbook uses for persistence.

### lookbook.store.get_stores(`*`, root=None, images_store=None, manifest_store=None, runs_store=None, embeddings=None)

Build the lookbook Stores bundle.

All arguments are optional. When `root` is None and no stores are
supplied, the user’s app data folder is used. Pass `dict()` for any
slot to keep that store in memory (useful for tests).

```pycon
>>> stores = get_stores(
...     images_store={}, manifest_store={}, runs_store={}, embeddings={}
... )
>>> stores.manifest is not None
True
```

* **Return type:**
  [`Stores`](_autosummary/lookbook.store.html.md#lookbook.store.Stores)

### lookbook.store.manifest_codec(store)

Wrap a string-keyed JSON-dict store so it speaks Annotations.

Keys flow as `(image_id, metric_id) <-> "image_id--metric_id.json"`.
Values flow as `Annotation <-> dict`.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)


# ai-agents.html.md

# For AI agents

`lookbook` ships artifacts for coding agents alongside its code. This page lists
them, says where each lives in the repository, and points at the
machine-readable copies of this documentation.

## Skills

Skills are folders holding a `SKILL.md` (the [Agent Skills](https://agentskills.io) format): a description that tells an agent when to use it and a body with the procedure. Install one into your agent with `gh skill` (any host: `--agent claude-code`, `copilot`, `cursor`, `codex`, `gemini`), or use the copy bundled in the wheel.

### `lookbook-add-scorer`

Use when adding a new per-image metric (scorer) to lookbook — wrapping a model from pyiqa/insightface/CLIP, adding technical metrics like noise or compression detection, or any “score one image” annotation producer. Triggers on “add a scorer”, “wrap pyiqa model X”, “add a metric for Y”, “score images by Z”.

Source: [`.claude/skills/lookbook-add-scorer`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-add-scorer).

### `lookbook-add-selector`

Use when adding a new selector to lookbook — wrapping an apricot submodular function, building a quota/constraint selector, integrating DPPy, or implementing a custom set-selection algorithm. Triggers on “add a selector”, “wrap a submodular function”, “quota-aware selection”, “DPP selector”, “custom set selection”.

Source: [`.claude/skills/lookbook-add-selector`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-add-selector).

### `lookbook-curate`

Use when the user wants to curate a folder of images into a smaller training set — for character LoRAs, product LoRAs, style LoRAs, or any “pick K best from N candidates” image-selection task. Triggers on “curate these images”, “pick K for LoRA training”, “choose images for character LoRA”, “filter my photo dump”, “select diverse training images”, “build a training set”. Also use to drive lookbook over MCP/HTTP from an agent.

Source: [`.claude/skills/lookbook-curate`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-curate).

### `lookbook-dev`

Use when developing or modifying the lookbook package — extending the curation pipeline, adding scorers/selectors/embedders, working with the manifest, swapping storage backends. Triggers on lookbook architecture questions, “how do I add a scorer”, “where does the manifest live”, “what’s the registry pattern”, or any work inside the lookbook repo.

Source: [`.claude/skills/lookbook-dev`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-dev).

### `lookbook-diagnose`

Use after a lookbook curation run to interpret the result, explain why specific images were dropped or kept, query the manifest for provenance, or read cluster-coverage diagnoses. Triggers on “why was this image rejected”, “what’s missing from my training set”, “explain the curation report”, “this image was dropped — why”, “what coverage gaps does my set have”.

Source: [`.claude/skills/lookbook-diagnose`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-diagnose).

### `lookbook-http`

Use when working on lookbook’s HTTP surface — adding a new endpoint, debugging a route, configuring the server (host/port/data-root), or wiring a frontend/agent client. Triggers on lookbook.http questions, “add an endpoint”, “new HTTP route”, “lookbook serve”, “FastAPI app”, or work in lookbook/http.py.

Source: [`.claude/skills/lookbook-http`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-http).

### `lookbook-profile`

Use when adding a new subject profile to lookbook (product, scene, style, brand, font, …). A profile is a YAML file that bundles scorers, embedders, filters, a selector, and constraints into a named recipe. Triggers on “add a profile for X”, “support product LoRAs”, “scene profile”, “style LoRA recipe”, “new subject type”, or work in lookbook/profiles/.

Source: [`.claude/skills/lookbook-profile`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-profile).

### `lookbook-recipe`

Use when the user wants to customize a lookbook curation pipeline beyond what the built-in recipes / profiles provide — overriding filter thresholds, swapping selectors, adjusting quotas, building a one-off recipe inline. Triggers on “different defaults”, “custom scorer weights”, “skip aesthetic scoring”, “build my own pipeline”, “tweak the funnel”, “override the threshold”, “what-if reweighting”.

Source: [`.claude/skills/lookbook-recipe`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-recipe).

### `lookbook-storage`

Use when working on lookbook persistence — swapping storage backends (filesystem, SQLite, S3, Mongo, Redis), debugging the manifest, designing a new store codec, or wiring stores for tests. Triggers on questions about lookbook.store, get_stores(), the repository pattern, manifest persistence, or “where does lookbook save its data”.

Source: [`.claude/skills/lookbook-storage`](https://github.com/reeleehq/lookbook/tree/HEAD/.claude/skills/lookbook-storage).

## Instruction files

Files agents read before working in this repository.

- [`CLAUDE.md`](https://github.com/reeleehq/lookbook/tree/HEAD/CLAUDE.md): read by Claude Code

## Machine-readable documentation

This site publishes the same documentation in forms that fit an agent’s context window:

- [`llms.txt`](https://reeleehq.github.io/lookbook/llms.txt): an index of every page with a one-line description ([llms.txt](https://llmstxt.org) format)
- [`lookbook.md`](https://reeleehq.github.io/lookbook/lookbook.md): the whole documentation as one Markdown file
- `<page>.html.md`: a rendered Markdown twin of every page, advertised from each page’s `<head>` with `<link rel="alternate" type="text/markdown">`
- [`objects.inv`](https://reeleehq.github.io/lookbook/objects.inv): the Sphinx inventory: a symbol-to-URL index (`sphobjinv convert plain objects.inv -`)


# about-this-build.html.md

# About this build

This documentation was built on **2026-12-24 08:17 UTC** from commit b1dc229 on branch main, for **lookbook 0.0.16** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.16) is behind the latest release on PyPI (0.0.17): `pip install lookbook` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | b1dc2290b2b9c8c8d4fd33bb8a55c3102262d5ce |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/reeleehq/lookbook     |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | reeleehq/lookbook                                                             |
| Run          | 51543661202                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | b1dc2290b2b9c8c8d4fd33bb8a55c3102262d5ce (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                                         |
|---------------|-----------------------------------------|
| theme         | auto (Sphinx theme sphinxawesome_theme) |
| accent        | #00658b                                 |
| api_generator | autosummary                             |
| ignore        | tests/, scrap/, examples/               |
| agent_outputs | true                                    |
| aggregates    | md                                      |
| ai_artifacts  | true                                    |

## Package on PyPI

Latest release: 0.0.17, newer than the documented version (0.0.16).

## Reproduce

```bash
git clone https://github.com/reeleehq/lookbook && cd lookbook
git checkout b1dc2290b2b9c8c8d4fd33bb8a55c3102262d5ce
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).


