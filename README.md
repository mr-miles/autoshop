# Autoshop

Suggests what a household needs from Sainsbury's, Riverford and BuyWholeFoodsOnline and records
what was ordered. Start with `CLAUDE.md` and `docs/`. This repo is stage 1, the order cycle.

```
uv sync --extra connector          # install
uv run pytest                      # tests
uv run ruff check . && uv run ruff format --check .
AUTOSHOP_DB=./autoshop.db AUTOSHOP_CLAUDE_KEY=<32+ chars> uv run python -m autoshop
```

- `addon/autoshop/` the service: `schema.sql`, `predictor.py` (pure rules), `suggestions.py`,
  `sessions.py`, `purchases.py`, `catalog.py`, `importer.py`, `api.py`.
- `addon/` the Home Assistant add-on (config.yaml, Dockerfile); `connector/server.py` Claude's MCP connector. Set `AUTOSHOP_URL` and `AUTOSHOP_KEY`.
- The household workbook lives in `data/` (gitignored). Load it with the `import_history` tool or
  `uv run python -m autoshop.importer data/grocery-usuals-and-orders.xlsx autoshop.db`.

## Deploying to Home Assistant

1. In Home Assistant: Settings, Add-ons, Add-on store, menu, Repositories, add
   `https://github.com/mr-miles/autoshop`.
2. Install **Autoshop**, set `claude_key` (32+ characters) in Configuration, start it.
3. Point the connector at `http://<the Green's address>:8100` with the same key.

To release: bump `version` in `pyproject.toml`, `addon/config.yaml`, `api.VERSION` and add a
`addon/CHANGELOG.md` entry (a test checks they agree), then `git tag vX.Y.Z && git push --tags`.
The release workflow builds the `aarch64` image, pushes it to `ghcr.io`, and creates the release.
After the first release, make the package public (GitHub, Packages, autoshop-aarch64, settings),
or the Green cannot pull it.
`addon/requirements.txt` is generated from `uv.lock` by the release workflow and is not committed.
To build the add-on image by hand, run `uv export --no-dev --no-emit-project --no-hashes -o addon/requirements.txt` first.
