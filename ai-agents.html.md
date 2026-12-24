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
