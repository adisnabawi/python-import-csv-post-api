# python-import-csv-post-api

[![CI](https://github.com/adisnabawi/python-import-csv-post-api/actions/workflows/ci.yml/badge.svg)](https://github.com/adisnabawi/python-import-csv-post-api/actions/workflows/ci.yml)

Read rows from CSV files and POST each row to an API endpoint, from the command line or a browser.

| | Use it for |
|---|---|
| **Command line** (`import-csv-post.py`) | Scripts and scheduled jobs |
| **Web app** (`webapp.py`) | Uploading or picking CSV files and watching each import live |

Both use the same import engine (`csvpost.py`), so files are read, mapped and sent the same way.

## Contents

- [Quick start](#quick-start)
- [Column mapping](#column-mapping)
- [Command line](#command-line)
- [Web app](#web-app)
- [Development](#development)
- [Project layout](#project-layout)

## Quick start

Requires Python 3.9+.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

# Preview what would be sent from the demo data, without making requests
python import-csv-post.py --dry-run --limit 5
```

Run `source .venv/bin/activate` again in each new terminal. Without it, use `.venv/bin/python` instead of `python`.

### Demo data

The `data/` folder holds two example datasets. Replace them with your own.

| File | Rows | Contents |
|------|------|----------|
| `energy-readings.csv` | 1,268 | Power meter readings from 26/01/2021, one every 5–6 seconds |
| `education-results.csv` | 600 | Mid-year 2024 exam results for 120 fictional students (IDs only, no personal details) |

## Column mapping

Each row is turned into API fields using a mapping of **API field → CSV column**. Two presets are built in:

| Preset | API field → CSV column |
|--------|------------------------|
| `energy` | `power` → `Real Power (kW)`<br>`energy` → `Energy (kWh)`<br>`devicetime` → `Device Time` |
| `education` | `student_id` → `Student ID`<br>`school` → `School Code`<br>`subject` → `Subject`<br>`exam_date` → `Exam Date`<br>`score` → `Score`<br>`grade` → `Grade` |

- **Auto-detect (default):** each file uses the preset whose columns it has, so one run imports both demo files correctly.
- **Preset or custom mapping:** force one preset for every file, or write your own mapping.
- **Access token:** when set, it is added to every row as `access_key` (rename with `--token-field`).
- **Missing columns:** a file without the required columns is skipped, and the other files are still imported.

To add a preset, add an entry to `PRESETS` in `csvpost.py`. The command line and web app both pick it up.

## Command line

```bash
export API_URL="https://example.com/api/readings"
export API_TOKEN="your-access-token"
python import-csv-post.py                 # every .csv in data/
```

Pass files or folders in any mix:

```bash
python import-csv-post.py data/energy-readings.csv   # one file
python import-csv-post.py exports/ --recursive       # a folder and its subfolders
python import-csv-post.py a.csv b.csv exports/       # several
```

Files in a folder are processed in name order, and a file listed twice is sent once.

Force a preset, or map columns yourself (`--map` overrides presets and auto-detection):

```bash
python import-csv-post.py data/ --preset education
python import-csv-post.py other.csv --map power="Real Power (kW)" --map timestamp="Timestamp"
```

### Options

| Option | Default | Description |
|--------|---------|-------------|
| `PATH ...` | `data` | CSV file(s) or folder(s) to read |
| `--recursive` | off | Also look in subfolders |
| `--url` | `$API_URL` | API endpoint |
| `--token` | `$API_TOKEN` | Access token (left out of the payload if not set) |
| `--token-field` | `access_key` | Payload field that carries the token |
| `--preset NAME` | auto-detect | Use one built-in mapping for every file |
| `--map FIELD=COLUMN` | | Map an API field to a CSV column; repeatable |
| `--json` | off | Send a JSON body instead of form data |
| `--delimiter` | `,` | CSV delimiter, e.g. `";"` |
| `--encoding` | `utf-8-sig` | File encoding |
| `--timeout` | `10` | Request timeout in seconds |
| `--retries` | `2` | Retries per row on network errors or 5xx responses |
| `--delay` | `0` | Seconds to wait between requests |
| `--limit N` | all | Send only the first N rows in total, across all files |
| `--dry-run` | off | Print payloads (token masked) without sending |

### Exit codes

| Code | Meaning |
|------|---------|
| `0` | All rows sent |
| `1` | One or more rows failed (details on stderr) |
| `2` | A path doesn't exist, no CSV files were found, or a file was skipped (unreadable or missing a mapped column) |

## Web app

```bash
python -m pip install -r requirements.txt     # includes flask and waitress
export API_URL="https://example.com/api/readings"
export API_TOKEN="your-access-token"
export WEB_PASSWORD="choose-a-strong-password"
python webapp.py
```

Open <http://localhost:8000> and log in. Without `WEB_PASSWORD`, a random password is printed at start-up.

1. **Choose files:** upload CSVs (drag and drop) or tick files from the server's `data/` folder. Each upload's columns and matching preset are shown before you start.
2. **Choose the mapping:** auto-detect, a preset, or a custom mapping.
3. **Start** a dry run (the default) or a real import. Advanced options match the command line.
4. **Follow progress live:** progress bar, sent and failed counts, per-file results and a log with an "errors only" filter. You can stop an import part way through.

Recent imports are kept in memory, so the list is cleared when the app restarts.

### Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `API_URL` | | Where rows are sent. Without it, only dry runs are possible. |
| `API_TOKEN` | | Access token added to every row |
| `WEB_PASSWORD` | random | Login password |
| `WEB_HOST` | `127.0.0.1` | Address to listen on |
| `WEB_PORT` | `8000` | Port to listen on |
| `WEB_SECRET_KEY` | random | Signs session cookies; set it to keep users logged in across restarts |
| `WEB_COOKIE_SECURE` | off | Set to `1` when served over HTTPS |
| `WEB_ALLOW_OVERRIDE` | off | Set to `1` to let users enter a different API URL and token |
| `WEB_DATA_DIR` | `data` | Folder of server-side CSV files to offer |
| `WEB_MAX_UPLOAD_MB` | `50` | Largest upload per import |

### Security

- **Login required** for every page and API call. Passwords are compared in constant time; after 5 wrong attempts from one address, logins are refused for 15 minutes.
- **Local by default:** listens on `127.0.0.1`. To expose it, set `WEB_HOST=0.0.0.0`, put it behind an HTTPS reverse proxy and set `WEB_COOKIE_SECURE=1`.
- **Secrets stay on the server:** the API URL and token are never sent to the browser and are masked in dry runs. Users can't redirect data elsewhere unless `WEB_ALLOW_OVERRIDE=1`.
- **Sessions:** signed, `HttpOnly`, `SameSite=Strict` cookies that expire after 8 hours.
- **CSRF protection** on every form and API request.
- **Strict browser policy:** a Content-Security-Policy with no inline scripts, plus headers that block framing, referrers and caching.
- **Uploads:** `.csv` only, at most 20 files per import, size-limited, saved under generated names in a private temp folder that is deleted afterwards. Server-side files can only be picked from the list shown.
- **Input checks:** every option is validated against an allowed list or range.
- **Limits:** at most 2 imports run at once and 10 can wait.
- **Production server:** served by `waitress`, not Flask's development server.

## Development

Install the dev tools (pytest, pytest-cov, ruff) and run the checks:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest            # tests
python -m pytest --cov      # tests with coverage
ruff check .                # lint (add --fix to auto-fix)
```

Tests never make real HTTP requests: `requests.Session.post` is replaced with a fake in `tests/conftest.py`.

**CI:** [GitHub Actions](.github/workflows/ci.yml) runs on every push to `main` and every pull request:

- **Lint:** `ruff check`
- **Test:** pytest on Python 3.9–3.13 (Ubuntu), plus Python 3.13 on Windows and macOS, and a dry-run smoke test of the command line on the demo data

Dependabot opens weekly pull requests for pip and GitHub Actions updates.

## Project layout

```
csvpost.py              Shared import engine: reading, column mapping, sending, retries
import-csv-post.py      Command-line tool
webapp.py               Web app
templates/, static/     Web app pages, styles and script
data/                   Demo CSV files (the default input folder)
tests/                  pytest suite
.github/                CI workflow and Dependabot config
requirements.txt        Runtime dependencies
requirements-dev.txt    Test and lint tools
pyproject.toml          pytest and ruff settings
```
