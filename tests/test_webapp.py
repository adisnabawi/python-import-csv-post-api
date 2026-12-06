import io
import re
import time

import pytest

import webapp
from tests.conftest import ENERGY_CSV

PASSWORD = "test-password"


@pytest.fixture
def app(tmp_path, write_csv):
    write_csv("data/e.csv", ENERGY_CSV)
    app = webapp.create_app(password=PASSWORD, data_dir=tmp_path / "data",
                            api_url="http://api.example", api_token="tok")
    app.config["TESTING"] = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def csrf_from(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


@pytest.fixture
def logged_in(client):
    """A logged-in client; returns (client, csrf token)."""
    page = client.get("/login").get_data(as_text=True)
    resp = client.post("/login", data={"password": PASSWORD, "csrf_token": csrf_from(page)})
    assert resp.status_code == 302
    with client.session_transaction() as s:
        token = s["csrf"]
    return client, token


def wait_for(client, job_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/jobs/{job_id}").get_json()
        if data["status"] in ("done", "cancelled", "error"):
            return data
        time.sleep(0.05)
    raise AssertionError("import did not finish")


# ------------------------------------------------------------ auth & security

def test_pages_require_login(client):
    assert client.get("/").status_code == 302
    assert client.get("/api/jobs").status_code == 401


def test_wrong_password(client, monkeypatch):
    monkeypatch.setattr(webapp.time, "sleep", lambda _s: None)
    page = client.get("/login").get_data(as_text=True)
    resp = client.post("/login", data={"password": "nope", "csrf_token": csrf_from(page)})
    assert resp.status_code == 401
    assert "Wrong password" in resp.get_data(as_text=True)


def test_login_throttled_after_repeated_failures(client, monkeypatch):
    monkeypatch.setattr(webapp.time, "sleep", lambda _s: None)
    token = csrf_from(client.get("/login").get_data(as_text=True))
    for _ in range(webapp.LOGIN_MAX_FAILS):
        client.post("/login", data={"password": "nope", "csrf_token": token})
    resp = client.post("/login", data={"password": PASSWORD, "csrf_token": token})
    assert "Too many failed attempts" in resp.get_data(as_text=True)


def test_post_without_csrf_rejected(logged_in):
    client, _ = logged_in
    resp = client.post("/api/jobs", data={"dry_run": "on", "data_files": "e.csv"})
    assert resp.status_code == 403


def test_security_headers(logged_in):
    client, _ = logged_in
    resp = client.get("/")
    assert resp.status_code == 200
    assert "script-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Cache-Control"] == "no-store"


def test_index_does_not_leak_token(logged_in):
    client, _ = logged_in
    html = client.get("/").get_data(as_text=True)
    assert "e.csv" in html
    assert "tok" not in re.sub(r"csrf_token|token_field|data-token|Token|token", "", html)


# ------------------------------------------------------------ imports

def test_dry_run_server_file(logged_in):
    client, csrf = logged_in
    resp = client.post("/api/jobs", headers={"X-CSRF-Token": csrf},
                       data={"dry_run": "on", "data_files": "e.csv"})
    assert resp.status_code == 201, resp.get_json()
    data = wait_for(client, resp.get_json()["id"])
    assert data["status"] == "done"
    assert (data["total"], data["sent"], data["failed"]) == (2, 2, 0)
    assert data["file_stats"][0]["mapping"] == "energy"
    assert all("tok" not in e["text"] for e in data["log"])


def test_upload_is_imported_and_cleaned_up(logged_in, fake_post):
    poster = fake_post(200)
    client, csrf = logged_in
    resp = client.post(
        "/api/jobs", headers={"X-CSRF-Token": csrf}, content_type="multipart/form-data",
        data={"files": (io.BytesIO(ENERGY_CSV.encode()), "mine.csv")})
    assert resp.status_code == 201, resp.get_json()
    data = wait_for(client, resp.get_json()["id"])
    assert (data["sent"], data["failed"]) == (2, 0)
    assert data["files"] == ["mine.csv"]
    assert poster.calls[0]["url"] == "http://api.example"
    assert poster.calls[0]["data"]["access_key"] == "tok"


@pytest.mark.parametrize("form,message", [
    ({"dry_run": "on"}, "at least one CSV"),
    ({"dry_run": "on", "data_files": "../secret.csv"}, "no longer available"),
    ({"dry_run": "on", "data_files": "e.csv", "preset": "nope"}, "Unknown mapping"),
    ({"dry_run": "on", "data_files": "e.csv", "delimiter": "x"}, "Unsupported delimiter"),
    ({"dry_run": "on", "data_files": "e.csv", "encoding": "utf-32"}, "Unsupported encoding"),
    ({"dry_run": "on", "data_files": "e.csv", "retries": "99"}, "between"),
    ({"dry_run": "on", "data_files": "e.csv", "timeout": "abc"}, "must be a number"),
    ({"dry_run": "on", "data_files": "e.csv", "preset": "custom", "mapping": "bad"},
     "invalid mapping"),
])
def test_create_job_validation(logged_in, form, message):
    client, csrf = logged_in
    resp = client.post("/api/jobs", headers={"X-CSRF-Token": csrf}, data=form)
    assert resp.status_code == 400
    assert message in resp.get_json()["error"]


def test_rejects_non_csv_upload(logged_in):
    client, csrf = logged_in
    resp = client.post(
        "/api/jobs", headers={"X-CSRF-Token": csrf}, content_type="multipart/form-data",
        data={"dry_run": "on", "files": (io.BytesIO(b"x"), "evil.exe")})
    assert resp.status_code == 400
    assert "not a .csv" in resp.get_json()["error"]


def test_url_override_ignored_unless_allowed(logged_in, fake_post):
    poster = fake_post(200)
    client, csrf = logged_in
    resp = client.post("/api/jobs", headers={"X-CSRF-Token": csrf},
                       data={"data_files": "e.csv", "url": "http://evil.example"})
    wait_for(client, resp.get_json()["id"])
    assert {c["url"] for c in poster.calls} == {"http://api.example"}


def test_real_import_needs_url(tmp_path, write_csv):
    write_csv("data/e.csv", ENERGY_CSV)
    app = webapp.create_app(password=PASSWORD, data_dir=tmp_path / "data")
    client = app.test_client()
    token = csrf_from(client.get("/login").get_data(as_text=True))
    client.post("/login", data={"password": PASSWORD, "csrf_token": token})
    with client.session_transaction() as s:
        csrf = s["csrf"]
    resp = client.post("/api/jobs", headers={"X-CSRF-Token": csrf}, data={"data_files": "e.csv"})
    assert resp.status_code == 400
    assert "only a dry run" in resp.get_json()["error"]


def test_unknown_job(logged_in):
    client, csrf = logged_in
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.get("/jobs/nope").status_code == 404
    assert client.post("/api/jobs/nope/cancel", headers={"X-CSRF-Token": csrf}).status_code == 404


def test_job_listed_after_run(logged_in):
    client, csrf = logged_in
    job_id = client.post("/api/jobs", headers={"X-CSRF-Token": csrf},
                         data={"dry_run": "on", "data_files": "e.csv"}).get_json()["id"]
    wait_for(client, job_id)
    assert [j["id"] for j in client.get("/api/jobs").get_json()["jobs"]] == [job_id]
    assert client.get(f"/jobs/{job_id}").status_code == 200


def test_env_flag(monkeypatch):
    for value, expected in [("1", True), ("yes", True), ("On", True), ("0", False), ("", False)]:
        monkeypatch.setenv("X_FLAG", value)
        assert webapp.env_flag("X_FLAG") is expected
