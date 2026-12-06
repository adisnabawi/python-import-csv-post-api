import threading

import pytest
import requests

import csvpost
from csvpost import Settings, Source
from tests.conftest import EDUCATION_CSV, ENERGY_CSV, ROOT, FakeResponse


def run(sources, **settings):
    return list(csvpost.run_import(sources, Settings(**settings)))


def rows(events):
    return [e for e in events if e.kind == "row"]


# ------------------------------------------------------------ parse_mapping

def test_parse_mapping_strips_whitespace():
    assert csvpost.parse_mapping([" power = Real Power (kW) ", "t=Time"]) == {
        "power": "Real Power (kW)", "t": "Time"}


def test_parse_mapping_keeps_equals_in_column_name():
    assert csvpost.parse_mapping(["x=a=b"]) == {"x": "a=b"}


@pytest.mark.parametrize("pairs", [["nofield"], ["=Column"], ["field="], ["  =  "]])
def test_parse_mapping_rejects_bad_pairs(pairs):
    with pytest.raises(ValueError, match="invalid mapping"):
        csvpost.parse_mapping(pairs)


def test_parse_mapping_rejects_empty():
    with pytest.raises(ValueError, match="empty"):
        csvpost.parse_mapping([])


# ------------------------------------------------------------ find_csv_files

def test_find_csv_files_folder_sorted_and_filtered(tmp_path, write_csv):
    write_csv("b.csv", "a\n")
    write_csv("a.CSV", "a\n")
    write_csv(".hidden.csv", "a\n")
    write_csv("notes.txt", "a\n")
    write_csv("sub/c.csv", "a\n")
    found = csvpost.find_csv_files([str(tmp_path)])
    assert [p.name for p in found] == ["a.CSV", "b.csv"]


def test_find_csv_files_recursive(tmp_path, write_csv):
    write_csv("a.csv", "a\n")
    write_csv("sub/c.csv", "a\n")
    found = csvpost.find_csv_files([str(tmp_path)], recursive=True)
    assert sorted(p.name for p in found) == ["a.csv", "c.csv"]


def test_find_csv_files_deduplicates(tmp_path, write_csv):
    path = write_csv("a.csv", "a\n")
    found = csvpost.find_csv_files([str(path), str(tmp_path), str(path)])
    assert found == [path]


def test_find_csv_files_missing_path(tmp_path):
    with pytest.raises(FileNotFoundError):
        csvpost.find_csv_files([str(tmp_path / "nope.csv")])


def test_find_csv_files_warns_on_empty_folder(tmp_path):
    warnings = []
    assert csvpost.find_csv_files([str(tmp_path)], warn=warnings.append) == []
    assert warnings and "no CSV files" in warnings[0]


# ------------------------------------------------------------ presets

def test_detect_preset():
    assert csvpost.detect_preset(ENERGY_CSV.splitlines()[0].split(",")) == "energy"
    assert csvpost.detect_preset(EDUCATION_CSV.splitlines()[0].split(",")) == "education"
    assert csvpost.detect_preset(["foo", "bar"]) is None


def test_detect_preset_prefers_most_columns():
    header = set(csvpost.PRESETS["energy"].values()) | set(csvpost.PRESETS["education"].values())
    assert csvpost.detect_preset(header) == "education"


def test_resolve_mapping_explicit_wins(write_csv):
    path = write_csv("a.csv", ENERGY_CSV)
    settings = Settings(mapping={"x": "ID"}, mapping_label="mine")
    assert csvpost.resolve_mapping(path, settings) == ("mine", {"x": "ID"})


def test_resolve_mapping_no_match(write_csv):
    path = write_csv("a.csv", "foo,bar\n1,2\n")
    with pytest.raises(ValueError, match="no preset matches"):
        csvpost.resolve_mapping(path, Settings())


# ------------------------------------------------------------ read_rows

def test_read_rows_maps_and_strips(write_csv):
    path = write_csv("a.csv", "A,B\n  1 , x \n")
    assert list(csvpost.read_rows(path, {"one": "A", "two": "B"})) == [
        (2, {"one": "1", "two": "x"})]


def test_read_rows_skips_blank_lines(write_csv):
    path = write_csv("a.csv", "A,B\n1,2\n,\n\n3,4\n")
    assert [p["a"] for _, p in csvpost.read_rows(path, {"a": "A"})] == ["1", "3"]


def test_read_rows_short_row_gives_empty_string(write_csv):
    path = write_csv("a.csv", "A,B\n1\n")
    assert list(csvpost.read_rows(path, {"b": "B"})) == [(2, {"b": ""})]


def test_read_rows_missing_column(write_csv):
    path = write_csv("a.csv", "A,B\n1,2\n")
    with pytest.raises(ValueError, match="column\\(s\\) not found: C"):
        list(csvpost.read_rows(path, {"c": "C"}))


def test_read_rows_empty_file(write_csv):
    path = write_csv("a.csv", "")
    assert list(csvpost.read_rows(path, {"a": "A"})) == []


def test_read_rows_handles_bom_and_delimiter(write_csv):
    path = write_csv("a.csv", "A;B\n1;2\n", encoding="utf-8-sig")
    assert list(csvpost.read_rows(path, {"a": "A"}, delimiter=";")) == [(2, {"a": "1"})]


def test_count_rows_demo_data():
    assert csvpost.count_rows(ROOT / "data/energy-readings.csv", Settings()) == 1268
    assert csvpost.count_rows(ROOT / "data/education-results.csv", Settings()) == 600


def test_masked():
    assert csvpost.masked({"a": 1, "k": "secret"}, "k") == {"a": 1, "k": "***"}


# ------------------------------------------------------------ post

def test_post_retries_5xx_then_succeeds(fake_post):
    poster = fake_post(503, 502, 200)
    with requests.Session() as s:
        resp = csvpost.post(s, "http://x", {"a": 1}, False, 5, retries=2)
    assert resp.status_code == 200
    assert len(poster.calls) == 3


def test_post_returns_last_5xx_after_retries(fake_post):
    poster = fake_post(500)
    with requests.Session() as s:
        resp = csvpost.post(s, "http://x", {}, False, 5, retries=1)
    assert resp.status_code == 500
    assert len(poster.calls) == 2


def test_post_does_not_retry_4xx(fake_post):
    poster = fake_post(422, 200)
    with requests.Session() as s:
        assert csvpost.post(s, "http://x", {}, False, 5, retries=3).status_code == 422
    assert len(poster.calls) == 1


def test_post_raises_after_network_errors(fake_post):
    poster = fake_post(requests.ConnectionError("down"))
    with requests.Session() as s, pytest.raises(requests.ConnectionError):
        csvpost.post(s, "http://x", {}, False, 5, retries=2)
    assert len(poster.calls) == 3


@pytest.mark.parametrize("as_json,key", [(True, "json"), (False, "data")])
def test_post_body_format(fake_post, as_json, key):
    poster = fake_post(200)
    with requests.Session() as s:
        csvpost.post(s, "http://x", {"a": "1"}, as_json, 7, retries=0)
    assert poster.calls[0][key] == {"a": "1"}
    assert poster.calls[0]["timeout"] == 7


# ------------------------------------------------------------ run_import

def test_run_import_sends_rows_with_token(fake_post, write_csv):
    poster = fake_post(201)
    path = write_csv("e.csv", ENERGY_CSV)
    events = run([Source(path, "e.csv")], url="http://api", token="tok")
    assert [e.kind for e in events] == ["file", "row", "row"]
    assert events[0].message == "mapping: energy"
    assert all(e.ok and e.status == 201 for e in rows(events))
    assert poster.calls[0]["url"] == "http://api"
    assert poster.calls[0]["data"] == {
        "power": "4349", "energy": "6.04028", "devicetime": "26012021-000001",
        "access_key": "tok"}


def test_run_import_no_token_field_without_token(fake_post, write_csv):
    poster = fake_post(200)
    path = write_csv("e.csv", ENERGY_CSV)
    run([Source(path, "e.csv")], url="http://api")
    assert "access_key" not in poster.calls[0]["data"]


def test_run_import_dry_run_masks_token_and_sends_nothing(fake_post, write_csv):
    poster = fake_post(200)
    path = write_csv("e.csv", ENERGY_CSV)
    events = rows(run([Source(path, "e.csv")], token="tok", token_field="key", dry_run=True))
    assert len(events) == 2
    assert events[0].payload["key"] == "***"
    assert "tok" not in events[0].message
    assert poster.calls == []


def test_run_import_reports_failures(fake_post, write_csv):
    fake_post(FakeResponse(400, "bad row"), requests.ConnectionError("boom"))
    path = write_csv("e.csv", ENERGY_CSV)
    events = rows(run([Source(path, "e.csv")], url="http://api", retries=0))
    assert [(e.ok, e.status) for e in events] == [(False, 400), (False, None)]
    assert "bad row" in events[0].message
    assert "request failed" in events[1].message


def test_run_import_skips_bad_file_and_continues(fake_post, write_csv):
    fake_post(200)
    bad = write_csv("bad.csv", "foo\n1\n")
    good = write_csv("edu.csv", EDUCATION_CSV)
    events = run([Source(bad, "bad.csv"), Source(good, "edu.csv")], url="http://api")
    assert [e.kind for e in events] == ["file_error", "file", "row"]
    assert events[1].message == "mapping: education"


def test_run_import_limit_spans_files(fake_post, write_csv):
    poster = fake_post(200)
    a = write_csv("a.csv", ENERGY_CSV)
    b = write_csv("b.csv", ENERGY_CSV)
    events = run([Source(a, "a"), Source(b, "b")], url="http://api", limit=3)
    assert len(rows(events)) == 3
    assert len(poster.calls) == 3


def test_run_import_stop_event(fake_post, write_csv):
    fake_post(200)
    path = write_csv("e.csv", ENERGY_CSV)
    stop = threading.Event()
    seen = []
    for ev in csvpost.run_import([Source(path, "e")], Settings(url="http://api"), stop=stop):
        seen.append(ev)
        if ev.kind == "row":
            stop.set()
    assert len(rows(seen)) == 1
