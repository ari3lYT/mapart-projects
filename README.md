**English** · [Русский](README.ru.md)

# Mapart Projects

A self-hosted Mapart Hub for teams building large Minecraft map art, with private project membership and tile assignments.

[Open Mapart Hub](https://d2omg.ru/mapart/)

[![CI](https://github.com/ari3lYT/mapart-projects/actions/workflows/ci.yml/badge.svg)](https://github.com/ari3lYT/mapart-projects/actions/workflows/ci.yml) · [MIT](LICENSE)

## What it does

- Import a ZIP of structures, split oversized maps into 128×128 tiles and preview the whole mosaic.
- Keep per-tile materials and effort estimates, assign tiles to builders and review submissions.
- Use project-local accounts and store data in SQLite. An empty installation starts without any projects.

## Quick start

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
gunicorn --workers 1 --bind 127.0.0.1:8877 wsgi:application
```

Open `http://127.0.0.1:8877/mapart/` and create a project. This edition uses one worker for background imports and transient rate limits. Set `MAPART_PROJECTS_DATA` for durable storage and `MAPART_PROJECTS_SECRET` to a stable, newly generated secret. For a public installation with TLS set `MAPART_PROJECTS_SECURE=1`. `MAPART_PROJECTS_ALLOWED_ORIGINS` accepts a comma-separated origin list if your proxy requires an explicit public origin. `MAPART_PROJECTS_MIN_FREE_GIB` sets the free space threshold for imports.

Run `python -m unittest discover -v` to verify project creation, schema import, assignment data and the generated structures.
