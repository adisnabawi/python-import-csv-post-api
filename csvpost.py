"""Core import logic shared by the command-line tool and the web app.

Reads rows from CSV files, maps columns to API fields and POSTs each row.
"""

import csv
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple

import requests

# Built-in mappings: preset name -> {API field name: CSV column header}.
# With no explicit mapping, each file uses the preset whose columns it has.
PRESETS = {
    "energy": {
        "power": "Real Power (kW)",
        "energy": "Energy (kWh)",
        "devicetime": "Device Time",
    },
    "education": {
        "student_id": "Student ID",
        "school": "School Code",
        "subject": "Subject",
        "exam_date": "Exam Date",
        "score": "Score",
        "grade": "Grade",
    },
}
DEFAULT_MAPPING = PRESETS["energy"]

# Errors that mean a file can't be imported (the run carries on with other files)
FILE_ERRORS = (OSError, ValueError, UnicodeDecodeError, csv.Error)


@dataclass
class Settings:
    url: Optional[str] = None
    token: Optional[str] = None
    token_field: str = "access_key"
    # None = pick a preset per file from its header (see resolve_mapping)
    mapping: Optional[Dict[str, str]] = None
    mapping_label: str = "custom"  # shown in output, e.g. a preset name
    delimiter: str = ","
    encoding: str = "utf-8-sig"
    as_json: bool = False
    timeout: float = 10.0
    retries: int = 2
    delay: float = 0.0
    limit: Optional[int] = None
    dry_run: bool = False


@dataclass
class Source:
    """A CSV file to import, and the name to show for it."""
    path: Path
    name: str


@dataclass
class Event:
    """Something that happened during an import.

    kind is "file" (starting a file), "row" (a row was sent or previewed)
    or "file_error" (a file was skipped).
    """
    kind: str
    source: str
    line: int = 0
    ok: bool = True
    status: Optional[int] = None
    message: str = ""
    payload: Optional[dict] = None  # token masked; only set for dry runs


def parse_mapping(pairs: Iterable[str]) -> Dict[str, str]:
    """Turn ['field=Column', ...] into {'field': 'Column', ...}."""
    mapping = {}
    for pair in pairs:
        field_name, sep, column = pair.partition("=")
        if not sep or not field_name.strip() or not column.strip():
            raise ValueError(f"invalid mapping {pair!r}; expected field=Column Name")
        mapping[field_name.strip()] = column.strip()
    if not mapping:
        raise ValueError("the column mapping is empty")
    return mapping


def find_csv_files(paths: Iterable[str], recursive: bool = False,
                   warn: Optional[Callable[[str], None]] = None) -> List[Path]:
    """Expand files and folders into a de-duplicated list of CSV files.

    Files inside a folder are sorted by name; hidden files are skipped.
    """
    files = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            pattern = "**/*" if recursive else "*"
            found = sorted(p for p in path.glob(pattern)
                           if p.is_file() and p.suffix.lower() == ".csv"
                           and not p.name.startswith("."))
            if not found and warn:
                warn(f"no CSV files in {path}")
            files.extend(found)
        elif path.is_file():
            files.append(path)
        else:
            raise FileNotFoundError(f"no such file or folder: {path}")
    seen = set()
    unique = []
    for f in files:
        key = f.resolve()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def read_header(path: Path, delimiter: str = ",",
                encoding: str = "utf-8-sig") -> List[str]:
    with open(path, newline="", encoding=encoding) as f:
        return next(csv.reader(f, delimiter=delimiter), [])


def detect_preset(header: Iterable[str]) -> Optional[str]:
    """Name of the preset whose columns are all in header (most columns wins)."""
    cols = set(header)
    matches = [name for name, m in PRESETS.items() if set(m.values()) <= cols]
    return max(matches, key=lambda n: len(PRESETS[n]), default=None)


def resolve_mapping(path: Path, settings: "Settings") -> Tuple[str, Dict[str, str]]:
    """Return (label, mapping) to use for this file."""
    if settings.mapping is not None:
        return settings.mapping_label, settings.mapping
    header = read_header(path, settings.delimiter, settings.encoding)
    name = detect_preset(header)
    if name is None:
        raise ValueError(
            "no preset matches this file's columns "
            f"({', '.join(header) or 'none'}); pass a mapping. "
            f"Presets: {', '.join(PRESETS)}"
        )
    return name, PRESETS[name]


def read_rows(path: Path, mapping: Dict[str, str], delimiter: str = ",",
              encoding: str = "utf-8-sig") -> Iterator[Tuple[int, dict]]:
    """Yield (line_number, payload) for each data row in the CSV."""
    with open(path, newline="", encoding=encoding) as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        if not reader.fieldnames:
            return
        missing = [c for c in mapping.values() if c not in reader.fieldnames]
        if missing:
            raise ValueError(
                f"column(s) not found: {', '.join(missing)}. "
                f"Available: {', '.join(reader.fieldnames)}"
            )
        for row in reader:
            if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
                continue  # skip blank lines
            payload = {name: (row[col] or "").strip() for name, col in mapping.items()}
            yield reader.line_num, payload


def count_rows(path: Path, settings: Settings) -> int:
    """Count the rows read_rows would yield. Raises the same errors."""
    _, mapping = resolve_mapping(path, settings)
    return sum(1 for _ in read_rows(path, mapping,
                                    settings.delimiter, settings.encoding))


def masked(payload: dict, token_field: str) -> dict:
    return {k: ("***" if k == token_field else v) for k, v in payload.items()}


def post(session: requests.Session, url: str, payload: dict, as_json: bool,
         timeout: float, retries: int) -> requests.Response:
    """POST one payload, retrying on connection errors and 5xx responses."""
    kwargs = {"json": payload} if as_json else {"data": payload}
    for attempt in range(retries + 1):
        try:
            resp = session.post(url, timeout=timeout, **kwargs)
            if resp.status_code < 500 or attempt == retries:
                return resp
        except requests.RequestException:
            if attempt == retries:
                raise
        time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def run_import(sources: Iterable[Source], settings: Settings,
               stop=None) -> Iterator[Event]:
    """Import every source, yielding an Event for each step.

    stop is an optional threading.Event; when set, the import ends after
    the current row.
    """
    done = 0

    def finished():
        return ((settings.limit is not None and done >= settings.limit)
                or (stop is not None and stop.is_set()))

    with requests.Session() as session:
        for src in sources:
            if finished():
                break
            try:
                label, mapping = resolve_mapping(src.path, settings)
                yield Event("file", src.name, message=f"mapping: {label}")
                for line, payload in read_rows(src.path, mapping,
                                               settings.delimiter, settings.encoding):
                    if finished():
                        break
                    if settings.token:
                        payload[settings.token_field] = settings.token

                    if settings.dry_run:
                        shown = masked(payload, settings.token_field)
                        done += 1
                        yield Event("row", src.name, line, True, None,
                                    str(shown), shown)
                        continue

                    try:
                        resp = post(session, settings.url, payload, settings.as_json,
                                    settings.timeout, settings.retries)
                        if resp.ok:
                            ev = Event("row", src.name, line, True, resp.status_code,
                                       f"{resp.status_code} OK")
                        else:
                            ev = Event("row", src.name, line, False, resp.status_code,
                                       f"{resp.status_code} {resp.text[:200]}")
                    except requests.RequestException as e:
                        ev = Event("row", src.name, line, False, None,
                                   f"request failed: {e}")
                    done += 1
                    yield ev

                    if settings.delay:
                        if stop is not None:
                            stop.wait(settings.delay)
                        else:
                            time.sleep(settings.delay)
            except FILE_ERRORS as e:
                yield Event("file_error", src.name, ok=False, message=str(e))
