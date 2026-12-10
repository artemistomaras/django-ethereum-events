# Contributing

Contributions are welcome. This guide covers local development setup, required checks, and the pull request workflow.

## Development Setup

Prerequisites:

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)

Clone the repository and install development dependencies from the committed `uv.lock` lockfile:

```bash
git clone https://github.com/artemistomaras/django-ethereum-events.git
cd django-ethereum-events
uv sync --locked --group dev
```

If you change dependencies in `pyproject.toml`, update `uv.lock` with `uv lock` and commit the updated lockfile.

## Running Checks

Before opening or updating a pull request, run the same checks enforced by GitHub Actions CI:

1. **Lockfile check (`uv.lock`):**

   ```bash
   uv lock --check
   ```

2. **Linting (Ruff):**

   ```bash
   uv run --locked --group dev ruff check .
   ```

3. **Formatting (Ruff):**

   ```bash
   uv run --locked --group dev ruff format --check .
   ```

   To auto-format code:

   ```bash
   uv run --locked --group dev ruff format .
   ```

4. **Test suite (pytest):**

   ```bash
   uv run --locked --group dev pytest
   ```

   With coverage reporting:

   ```bash
   uv run --locked --group dev pytest --cov=django_ethereum_events
   ```

5. **Django migrations check:**

   ```bash
   DJANGO_SETTINGS_MODULE=django_ethereum_events.settings.test uv run --locked --group dev python -m django makemigrations --check --dry-run
   ```

## Pull Requests

- Create a feature or fix branch off `master` and open your pull request against `master`.
- Include tests for any new behavior or bug fix.
- If you modify dependencies in `pyproject.toml`, run `uv lock` and include the updated `uv.lock`.
- Update `README.md` or `CHANGELOG.md` when adding settings, changing behavior, or fixing user-visible issues.
- Ensure all GitHub Actions CI checks (`lint` — `uv lock --check` and Ruff — the Python 3.11–3.14 / Django 5.2–6.1 / `web3.py` v7–v8 and locked Python 3.12 `test` matrix, and the migration check) pass.
