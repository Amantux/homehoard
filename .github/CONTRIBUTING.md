# Contributing

Thank you for helping. For a small fix, open a pull request. For a larger change, open an issue first, so that you do
not do work that cannot be merged.

## Set up

You need Python 3.12 or newer and Node.js 22.13 or newer. CI tests the backend and the web app with the versions in the
[Dockerfile](../Dockerfile).

```bash
git clone https://github.com/Amantux/homehoard.git
cd homehoard

# API on http://localhost:7745, with demo data and without sign-in
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
pip install pytest ruff
export HBOX_DISABLE_AUTH=true HBOX_DATA_DIR="$PWD/data"
cd backend && python seed.py && python run.py
```

In a second terminal, in the folder of the repository:

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173, sends /api to port 7745
```

To test sign-in too, leave out `HBOX_DISABLE_AUTH`. Try to register once with any text as the setup code. HomeHoard then
writes the correct code to the log and to `data/.setup_code`.

## Where things are

| Folder | Content |
|---|---|
| `backend/app` | Flask API, models, services |
| `backend/mcp_server.py` | MCP server. It calls the API and has no logic of its own |
| `backend/migrations` | Alembic migrations |
| `frontend/src` | Vue 3 web app |
| `custom_components/homehoard` | Home Assistant integration |
| `homehoard` | Home Assistant add-on: options, documentation, changelog |
| `docs/wiki` | The user guide. It is also the GitHub wiki |

See [the architecture](../docs/architecture.md) and [all technical documents](../docs/README.md).

## Check your change

```bash
(cd backend && pytest -q)
ruff check backend
(cd frontend && npm run lint && npm test && npm run build)
python3 tools/gen_config_docs.py --check    # if you changed a setting
python3 tools/gen_mcp_docs.py --check       # if you changed an MCP tool
python3 tools/wiki.py check                 # if you changed documentation
```

If a generated document is out of date, run the same command without `--check`.

## Rules for a pull request

- One subject for each pull request.
- A bug fix has a test that fails without the fix.
- A change that users can see has a line under `## Unreleased` in [homehoard/CHANGELOG.md](../homehoard/CHANGELOG.md).
  CI checks this.
- A locked vault must not show that a hidden item exists: no name, no count, no different error.
- Each query is limited to the household of the user.
- New settings keep the current behavior as their default.
- Text in the app and the guide is short and simple: one instruction in each sentence.
- To change a Python dependency, edit `backend/requirements.in`, run `scripts/relock.sh` and commit both files.

Do not change the version number. Each merge to `main` makes a new release.

## Security

[Report a security problem privately](SECURITY.md), not in a pull request.

## License

Your contribution has the same license as HomeHoard: [AGPL-3.0](../LICENSE).
