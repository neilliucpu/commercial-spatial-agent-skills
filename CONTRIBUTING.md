# Contributing to Commercial Spatial Agent Skills

Thank you for contributing to `commercial-spatial-agent-skills`!

## Repository Standards

1. **English-Only Content**: All `SKILL.md` files, reference documents, comments, docstrings, CLI outputs, and test assertions must be written in English with zero non-ASCII CJK characters.
2. **No Local Paths or Private Data**: Never commit absolute user home paths, Windows drive-letter paths, personal email addresses, internal client project names, or local machine tool paths. Use relative paths, environment variables, or generic placeholders such as `./renders/current.png`.
3. **Skill Structure**: Each skill under `skills/<skill-name>/` must contain a `SKILL.md` with valid YAML frontmatter (`name` and `description`), optional `references/` markdown files, and optional executable scripts under `scripts/`.
4. **No Compiled Artifacts**: Never commit `__pycache__/` directories or `*.pyc` files.

## Local Validation

Before opening a pull request, run the repository validator and all test suites:

```bash
python -m pip install -r requirements.txt -r requirements-cad.txt
python -B scripts/validate_repo.py
python -B -m unittest discover -s tests -v
python -B skills/dcc-model-preflight/scripts/selftest.py
python -B skills/dcc-model-preflight/scripts/commercial_selftest.py
python -B skills/commercial-interior-lighting/scripts/lighting_plan_smoke.py
python -B -m unittest discover -s skills/commercial-render-output-grading/scripts -p "test_*.py"
node --test skills/dcc-modeling-control/scripts/validate-relations.test.mjs
```
