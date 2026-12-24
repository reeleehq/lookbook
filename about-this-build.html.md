# About this build

This documentation was built on **2026-12-24 06:53 UTC** from commit 3895cfc on branch main, for **lookbook 0.0.15** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.15) is behind the latest release on PyPI (0.0.16): `pip install lookbook` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 3895cfc5ff56bc0b3a5b8b257489ad7dbf6bfd40 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/reeleehq/lookbook     |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | reeleehq/lookbook                                                             |
| Run          | 51530410403                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 3895cfc5ff56bc0b3a5b8b257489ad7dbf6bfd40 (in the history of the built commit) |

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

Latest release: 0.0.16, newer than the documented version (0.0.15).

## Reproduce

```bash
git clone https://github.com/reeleehq/lookbook && cd lookbook
git checkout 3895cfc5ff56bc0b3a5b8b257489ad7dbf6bfd40
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
