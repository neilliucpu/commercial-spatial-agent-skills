# Changelog

All notable changes to `commercial-spatial-agent-skills` will be documented in this file.

## [0.1.0] - 2026-12-14

### Added
- Initial distribution with 16 modular agent skills across three pillars:
  - **Core Agent Infrastructure**: `render-review-lightweight`, `task-and-visual-verification`, `dcc-session-watchdog`.
  - **Commercial CAD Construction Drawings**: `commercial-cad-plan`, `commercial-cad-review`, `commercial-cad-layout`, `commercial-cad-room-use`, `commercial-cad-options`, `commercial-cad-translation`.
  - **SketchUp + V-Ray Modeling & Rendering Workflow**: `dcc-model-preflight`, `dcc-modeling-control`, `commercial-interior-lighting`, `commercial-material-surfacing`, `commercial-shot-and-reference`, `commercial-render-output-grading`, `commercial-render-automation`.
- Core Infrastructure and Commercial CAD unit test suites under `tests/` (`tests/test_core_skills.py`, `tests/test_cad_skills.py`) and optional CAD dependency specification (`requirements-cad.txt`).
- Reproducible synthetic visual QA, model preflight, and CAD audit demonstrations under `examples/` via `scripts/generate_examples.py`.
- Cross-platform CLI installer (`scripts/install_skills.py`) supporting group selection (`core`, `cad`, `su-vray`, `all`).
- Staged updates with automatic backups and rollback, checked internal links, and Windows/Linux CI coverage.
- Repository integrity validator (`scripts/validate_repo.py`) and GitHub Actions CI workflow.
