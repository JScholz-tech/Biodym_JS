# BioDYM Documentation

This folder is the canonical home for BioDYM documentation.

## Start here

| Resource | What it covers |
|----------|----------------|
| [../GETTING_STARTED_FROM_ZERO.md](../GETTING_STARTED_FROM_ZERO.md) | Step-by-step setup for a computer without Python, Git or VS Code |
| [../README.md](../README.md) | Install, quick start, project structure, citation |
| Tutorials and Glossary in the SystemDefiner | Tutorials T01–T34 step by step; every term and process logic explained (a rewritten user manual follows after v1.6.0) |
| [../00_BioDYM_Workflow.ipynb](../00_BioDYM_Workflow.ipynb) | Main, runnable end-to-end analysis workflow (also the integration test) |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) | How to contribute, dev setup, project layout |
| [../CHANGELOG.md](../CHANGELOG.md) | Release history |
| [260211_Biodym_Data_Structure.drawio](260211_Biodym_Data_Structure.drawio) | Diagram of the bioDYM data structure (open with draw.io / diagrams.net) |

## Using the bioDYM SystemDefiner

The SystemDefiner web app (`uv run biodym` starts it together with the dashboard;
alone: `uv run python -m systemdefiner`, http://localhost:8001) is where a model is
defined. Each study is saved as one `config.yaml`, which the dashboard and the
workflow notebook read. The tutorial studies T01–T34 open in it directly. See the
README's Quick Start for the end-to-end path.

## A note on archived material

Older design notes and superseded planning documents may exist locally under
`development/_archive/` but are **not part of the shipped documentation** (they are
not tracked in git). Treat anything under an `_archive/` path as historical, not
current guidance.
