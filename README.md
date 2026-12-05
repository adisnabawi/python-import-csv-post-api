# python-import-csv-post-api

Read rows from CSV files and POST each row to an API endpoint.

There are two ways to use it:

- **Command line** (`import-csv-post.py`): good for scripts and scheduled jobs.
- **Web app** (`webapp.py`): upload or pick CSV files in the browser and watch each import's progress live.

Both use the same import engine (`csvpost.py`), so they read files, map columns and send rows the same way.

## Requirements

- Python 3.9+

Install the dependencies into a virtual environment in the project folder, so your global Python packages aren't changed:

```bash
python3 -m venv .venv                         # once
source .venv/bin/activate                     # in each new terminal
python -m pip install -r requirements.txt     # once, and when requirements change
```

This installs `requests` (used by both), plus `flask` and `waitress` (used only by the web app). The commands below assume the virtual environment is active. Without activating it, run `.venv/bin/python` instead of `python3`. Leave it with `deactivate`.

## Project layout

```
csvpost.py            Shared import engine: reading, column mapping, sending, retries
import-csv-post.py    Command-line tool
webapp.py             Web app
templates/, static/   Web app pages, styles and script
data/                 Demo CSV files (the default input folder)
```

## Demo data

The `data/` folder has two example datasets with different columns:

| File | Rows | Contents |
|------|------|----------|
| `energy-readings.csv` | 1,268 | Two hours of power meter readings from 26/01/2021, one every 5–6 seconds |
| `education-results.csv` | 600 | Mid-year 2024 exam results for 120 fictional students in 5 subjects |

The education data identifies students by ID only (`STU-0001`, etc.) and has no names or other personal details. Replace either file with your own data.

## Column mapping

Each row is turned into API fields using a mapping of **API field → CSV column**. Two presets are built in, one for each demo dataset:

**`energy`**

| API field | CSV column |
|-----------|------------|
| `power` | `Real Power (kW)` |
| `energy` | `Energy (kWh)` |
| `devicetime` | `Device Time` |

**`education`**

| API field | CSV column |
|-----------|------------|
| `student_id` | `Student ID` |
| `school` | `School Code` |
| `subject` | `Subject` |
| `exam_date` | `Exam Date` |
| `score` | `Score` |
| `grade` | `Grade` |

When an access token is set, it is added to every row as `access_key` (change the name with `--token-field`).

By default, the mapping is **auto-detected for each file**: a file uses the preset whose columns it has, so one run imports both demo files correctly. You can also force a preset or write your own mapping. A file that doesn't have the required columns is skipped, and the other files are still imported.

To add a preset of your own, add an entry to `PRESETS` in `csvpost.py`. Both the command line and the web app will offer it.

## Command line

Set the API URL and access token as environment variables, then run the script:

```bash
export API_URL="https://example.com/api/readings"
export API_TOKEN="your-access-token"
python3 import-csv-post.py
```

With no path given, the script imports every `.csv` file in `data/`. You can also pass files or folders:

```bash
python3 import-csv-post.py data/energy-readings.csv   # one file
python3 import-csv-post.py exports/                   # every .csv in a folder
python3 import-csv-post.py exports/ --recursive       # include subfolders
python3 import-csv-post.py a.csv b.csv exports/       # any mix
```

Files in a folder are processed in order of their names. A file listed twice is only sent once.

Preview what would be sent, without making any requests:

```bash
python3 import-csv-post.py --dry-run --limit 5
```

Force a preset, or map columns yourself (`--map` replaces auto-detection and presets):

```bash
python3 import-csv-post.py data/ --preset education
python3 import-csv-post.py other.csv \
  --map power="Real Power (kW)" \
  --map timestamp="Timestamp"
```

### Options

| Option | Default | Description |
|--------|---------|-------------|
| `PATH ...` | `data` | CSV file(s) or folder(s) to read |
| `--recursive` | off | Also look in subfolders |
| `--url` | `$API_URL` | API endpoint |
| `--token` | `$API_TOKEN` | Access token (left out of the payload if not set) |
| `--token-field` | `access_key` | Payload field that carries the token |
| `--preset NAME` | auto-detect | Use one built-in mapping for every file: `energy` or `education` |
| `--map FIELD=COLUMN` | | Map an API field to a CSV column; repeatable |
| `--json` | off | Send a JSON body instead of form data |
| `--delimiter` | `,` | CSV delimiter, e.g. `";"` |
| `--encoding` | `utf-8-sig` | File encoding |
| `--timeout` | `10` | Request timeout in seconds |
| `--retries` | `2` | Retries per row on network errors or 5xx responses |
| `--delay` | `0` | Seconds to wait between requests |
| `--limit N` | all | Only send the first N rows in total, across all files |
| `--dry-run` | off | Print payloads (token masked) without sending |

Run `python3 import-csv-post.py --help` for the full list.

### Exit codes

- `0`: all rows sent
- `1`: one or more rows failed (details are printed to stderr)
- `2`: a path doesn't exist, no CSV files were found, or a file was skipped because it couldn't be read or is missing a mapped column

## Web app

```bash
export API_URL="https://example.com/api/readings"
export API_TOKEN="your-access-token"
export WEB_PASSWORD="choose-a-strong-password"
python3 webapp.py
```

Open <http://localhost:8000> and log in. If you don't set `WEB_PASSWORD`, a random password is generated and printed in the terminal each time the app starts.

In the app you can:

1. Upload CSV files (drag and drop, or click to choose) or tick files from the server's `data/` folder. Before you start, the app shows each uploaded file's columns and which preset matches them.
2. Choose the mapping: auto-detect, a preset, or a custom mapping.
3. Start a dry run (the default) or a real import. The advanced options match the command-line options.
4. Follow the progress live: a progress bar, sent and failed counts, results for each file, and a log with an "errors only" filter. You can stop an import part way through.

Recent imports are listed on the main page. Imports are kept in memory only, so the list is cleared when the app restarts.

### Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `API_URL` | | Where rows are sent. Without it, only dry runs are possible. |
| `API_TOKEN` | | Access token added to every row |
| `WEB_PASSWORD` | random | Login password |
| `WEB_HOST` | `127.0.0.1` | Address to listen on |
| `WEB_PORT` | `8000` | Port to listen on |
| `WEB_SECRET_KEY` | random | Key that signs session cookies. Set it to keep users logged in across restarts. |
| `WEB_COOKIE_SECURE` | off | Set to `1` when the app is served over HTTPS |
| `WEB_ALLOW_OVERRIDE` | off | Set to `1` to let users enter a different API URL and token in the form |
| `WEB_DATA_DIR` | `data` | Folder of server-side CSV files to offer |
| `WEB_MAX_UPLOAD_MB` | `50` | Largest upload per import |

### Security

The web app is built to be safe to run on a shared machine or network:

- **Login required** for every page and API call. Passwords are compared in constant time, and after 5 wrong attempts from one address, logins are refused for 15 minutes.
- **Local by default:** it listens on `127.0.0.1` only. To open it to other machines, set `WEB_HOST=0.0.0.0`, put it behind a reverse proxy with HTTPS, and set `WEB_COOKIE_SECURE=1`. Without HTTPS, the password and data travel unencrypted.
- **Secrets stay on the server:** the API URL and token come from environment variables, are never sent to the browser, and are masked in dry-run output. Users can't send data to a different server unless `WEB_ALLOW_OVERRIDE=1` is set.
- **Sessions:** cookies are signed, `HttpOnly` and `SameSite=Strict`, and expire after 8 hours.
- **CSRF protection** on every form and API request.
- **Strict browser policy:** a Content-Security-Policy that allows no inline scripts, plus headers that block framing, send no referrer and stop pages being cached.
- **Upload handling:** only `.csv` files, at most 20 files per import, with a size limit. Uploads are saved under generated names in a private temporary folder, which is deleted when the import ends. Server-side files can only be picked from the list the app shows, so no other paths are reachable.
- **Input checks:** every option is checked against an allowed list or range.
- **Limits:** at most 2 imports run at once and 10 can be waiting, so the app can't be flooded.
- **Production server:** pages are served by `waitress`, not Flask's development server.
