#!/usr/bin/env python3
"""Web interface for importing CSV files and watching the import's progress.

Run:  python3 webapp.py        then open the URL it prints.

Configuration (environment variables):
    API_URL, API_TOKEN     Where rows are sent, and the token. Kept on the server.
    WEB_PASSWORD           Login password. If unset, a random one is printed at start.
    WEB_HOST, WEB_PORT     Listen address (default 127.0.0.1:8000).
    WEB_SECRET_KEY         Signs session cookies. If unset, a random key is used,
                           so everyone is logged out when the app restarts.
    WEB_COOKIE_SECURE=1    Only send the session cookie over HTTPS. Set this when
                           the app is served over HTTPS (e.g. behind a proxy).
    WEB_ALLOW_OVERRIDE=1   Let users enter a different API URL and token in the form.
    WEB_DATA_DIR           Folder of server-side CSV files to offer (default: data).
    WEB_MAX_UPLOAD_MB      Largest upload per request (default 50).
"""

import hmac
import ipaddress
import logging
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from werkzeug.utils import secure_filename

import csvpost

log = logging.getLogger("webapp")

BASE_DIR = Path(__file__).resolve().parent
MAX_FILES = 20
MAX_RUNNING = 2          # imports that run at the same time; others queue
MAX_PENDING = 10         # queued + running imports allowed
MAX_JOBS_KEPT = 50       # finished imports kept in the list
LOG_LINES = 500          # latest log lines kept per import
ERROR_LINES = 1000       # error lines kept per import (separately, so they stay visible)
LOGIN_MAX_FAILS = 5
LOGIN_WINDOW = 15 * 60   # seconds

DELIMITERS = {",": "Comma ( , )", ";": "Semicolon ( ; )", "\t": "Tab", "|": "Pipe ( | )"}
ENCODINGS = ["utf-8-sig", "utf-8", "latin-1", "cp1252"]


def env_flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- jobs

class Job:
    def __init__(self, sources, settings, labels, tmpdir):
        self.id = uuid.uuid4().hex
        self.sources = sources
        self.settings = settings
        self.labels = labels          # display names of the files
        self.tmpdir = tmpdir          # uploads to delete afterwards (or None)
        self.created = time.time()
        self.finished = None
        self.status = "queued"        # queued, counting, running, done, cancelled, error
        self.total = 0
        self.sent = 0
        self.failed = 0
        self.skipped_files = 0
        self.current = None
        # One entry per file: always complete, unlike the log, which is a tail
        self.file_stats = [{"name": n, "mapping": None, "sent": 0, "failed": 0,
                            "error": None, "state": "waiting"} for n in labels]
        self.log = deque(maxlen=LOG_LINES)
        self.errors = deque(maxlen=ERROR_LINES)
        self.seq = 0
        self.stop = threading.Event()
        self.lock = threading.Lock()

    def add_log(self, level, text):
        self.seq += 1
        entry = {"n": self.seq, "level": level, "text": text}
        (self.errors if level == "error" else self.log).append(entry)

    @property
    def active(self):
        return self.status in ("queued", "counting", "running")

    def summary(self):
        return {
            "id": self.id,
            "files": self.labels,
            "status": "cancelling" if self.active and self.stop.is_set() else self.status,
            "dry_run": self.settings.dry_run,
            "created": self.created,
            "finished": self.finished,
            "total": self.total,
            "sent": self.sent,
            "failed": self.failed,
            "processed": self.sent + self.failed,
            "skipped_files": self.skipped_files,
            "current": self.current,
            "file_stats": [dict(f) for f in self.file_stats],
        }

    def snapshot(self, since=0):
        with self.lock:
            data = self.summary()
            data["log"] = sorted((e for e in (*self.log, *self.errors) if e["n"] > since),
                                 key=lambda e: e["n"])
            data["seq"] = self.seq
        return data


class JobManager:
    def __init__(self):
        self.jobs = {}
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(MAX_RUNNING)

    def pending(self):
        with self.lock:
            return sum(1 for j in self.jobs.values() if j.active)

    def start(self, job):
        with self.lock:
            self.jobs[job.id] = job
            finished = sorted((j for j in self.jobs.values() if not j.active),
                              key=lambda j: j.created)
            for old in finished[:max(0, len(finished) - MAX_JOBS_KEPT)]:
                del self.jobs[old.id]
        threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def get(self, job_id):
        with self.lock:
            return self.jobs.get(job_id)

    def all(self):
        with self.lock:
            jobs = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
        out = []
        for j in jobs:
            with j.lock:
                out.append(j.summary())
        return out

    def _run(self, job):
        try:
            with self.slots:
                if job.stop.is_set():
                    return
                with job.lock:
                    job.status = "counting"
                    job.add_log("info", "Counting rows…")
                total = 0
                for src in job.sources:
                    try:
                        total += csvpost.count_rows(src.path, job.settings)
                    except csvpost.FILE_ERRORS:
                        pass  # reported when the import reaches this file
                if job.settings.limit is not None:
                    total = min(total, job.settings.limit)
                with job.lock:
                    job.total = total
                    job.status = "running"
                    job.add_log("info", f"{total} row(s) to "
                                + ("preview (dry run)." if job.settings.dry_run else "send."))

                index = -1
                for ev in csvpost.run_import(job.sources, job.settings, stop=job.stop):
                    with job.lock:
                        reading = index >= 0 and job.file_stats[index]["state"] == "reading"
                        # A file_error while a file is being read belongs to that file;
                        # otherwise "file" and "file_error" both start the next file.
                        if ev.kind == "file" or (ev.kind == "file_error" and not reading):
                            if reading:
                                job.file_stats[index]["state"] = "done"
                            index += 1
                        stats = job.file_stats[index]
                        if ev.kind == "file":
                            job.current = ev.source
                            stats["state"] = "reading"
                            stats["mapping"] = ev.message.replace("mapping: ", "")
                            job.add_log("file", f"{ev.source} ({ev.message})")
                        elif ev.kind == "file_error":
                            job.skipped_files += 1
                            stats["state"] = "skipped"
                            stats["error"] = ev.message
                            job.add_log("error", f"{ev.source}: skipped: {ev.message}")
                        elif ev.ok:
                            job.sent += 1
                            stats["sent"] += 1
                            job.add_log("ok", f"{Path(ev.source).name}:{ev.line} {ev.message}")
                        else:
                            job.failed += 1
                            stats["failed"] += 1
                            job.add_log("error", f"{Path(ev.source).name}:{ev.line} {ev.message}")
        except Exception:
            log.exception("import %s crashed", job.id)
            with job.lock:
                job.status = "error"
                job.add_log("error", "The import stopped because of an internal error. "
                                     "See the server log.")
        finally:
            with job.lock:
                if job.status != "error":
                    job.status = "cancelled" if job.stop.is_set() else "done"
                job.current = None
                job.finished = time.time()
                for stats in job.file_stats:
                    if stats["state"] == "reading":
                        stats["state"] = "done"
                job.add_log("info", f"Finished: {job.sent} sent, {job.failed} failed, "
                                    f"{job.skipped_files} file(s) skipped.")
            if job.tmpdir:
                shutil.rmtree(job.tmpdir, ignore_errors=True)


# ---------------------------------------------------------------- login throttling

class LoginThrottle:
    def __init__(self):
        self.fails = {}
        self.lock = threading.Lock()

    def _recent(self, key, now):
        return [t for t in self.fails.get(key, []) if now - t < LOGIN_WINDOW]

    def blocked(self, key):
        with self.lock:
            return len(self._recent(key, time.time())) >= LOGIN_MAX_FAILS

    def fail(self, key):
        now = time.time()
        with self.lock:
            self.fails[key] = self._recent(key, now) + [now]

    def reset(self, key):
        with self.lock:
            self.fails.pop(key, None)


# ---------------------------------------------------------------- app

def create_app(password, data_dir=None, api_url=None, api_token=None,
               allow_override=False, secret_key=None, cookie_secure=False,
               max_upload_mb=50):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secret_key or secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=cookie_secure,
        SESSION_COOKIE_NAME="csvpost_session",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=max_upload_mb * 1024 * 1024,
        MAX_FORM_MEMORY_SIZE=1024 * 1024,
        TEMPLATES_AUTO_RELOAD=False,
    )
    data_dir = Path(data_dir or BASE_DIR / "data").resolve()
    jobs = JobManager()
    throttle = LoginThrottle()
    password_bytes = password.encode()

    def data_files():
        """CSV files offered from the server's data folder: {name: path}."""
        if not data_dir.is_dir():
            return {}
        return {p.name: p for p in sorted(data_dir.iterdir())
                if p.is_file() and p.suffix.lower() == ".csv" and not p.name.startswith(".")}

    # --- security plumbing

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token

    def is_api():
        return request.path.startswith("/api/")

    def fail(message, status=400):
        return jsonify(error=message), status

    @app.before_request
    def check_csrf():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
            expected = session.get("csrf", "")
            if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
                if is_api():
                    return fail("Your session expired. Reload the page and try again.", 403)
                return redirect(url_for("login", expired=1))

    @app.after_request
    def security_headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; object-src 'none'")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if not request.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(413)
    def too_large(_e):
        msg = f"The upload is larger than the {max_upload_mb} MB limit."
        return fail(msg, 413) if is_api() else (msg, 413)

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not session.get("auth"):
                if is_api():
                    return fail("Please log in again.", 401)
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapper

    # --- pages

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.args.get("expired"):
            error = "Your session expired. Please log in again."
        if request.method == "POST":
            key = request.remote_addr or "unknown"
            if throttle.blocked(key):
                error = "Too many failed attempts. Try again in 15 minutes."
            elif hmac.compare_digest(request.form.get("password", "").encode(), password_bytes):
                throttle.reset(key)
                session.clear()
                session.permanent = True
                session["auth"] = True
                csrf_token()
                return redirect(url_for("index"))
            else:
                throttle.fail(key)
                time.sleep(0.5)
                error = "Wrong password."
        status = 401 if error and request.method == "POST" else 200
        return render_template("login.html", error=error), status

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    @login_required
    def index():
        return render_template(
            "index.html",
            data_files=list(data_files()),
            data_dir_name=data_dir.name,
            api_url=api_url,
            has_token=bool(api_token),
            allow_override=allow_override,
            presets=csvpost.PRESETS,
            delimiters=DELIMITERS,
            encodings=ENCODINGS,
            max_files=MAX_FILES,
            max_upload_mb=max_upload_mb,
        )

    @app.get("/jobs/<job_id>")
    @login_required
    def job_page(job_id):
        job = jobs.get(job_id)
        if not job:
            return render_template("job.html", job=None), 404
        return render_template("job.html", job=job.summary())

    # --- API

    @app.get("/api/jobs")
    @login_required
    def list_jobs():
        return jsonify(jobs=jobs.all())

    @app.get("/api/jobs/<job_id>")
    @login_required
    def get_job(job_id):
        job = jobs.get(job_id)
        if not job:
            return fail("Import not found.", 404)
        since = request.args.get("since", "0")
        return jsonify(job.snapshot(int(since) if since.isdigit() else 0))

    @app.post("/api/jobs/<job_id>/cancel")
    @login_required
    def cancel_job(job_id):
        job = jobs.get(job_id)
        if not job:
            return fail("Import not found.", 404)
        job.stop.set()
        return jsonify(ok=True)

    def number(name, kind, default, lo, hi, label):
        raw = request.form.get(name, "").strip()
        if raw == "":
            return default
        try:
            value = kind(raw)
        except ValueError:
            raise ValueError(f"{label} must be a number.") from None
        if not lo <= value <= hi:
            raise ValueError(f"{label} must be between {lo} and {hi}.")
        return value

    def build_settings(form):
        dry_run = form.get("dry_run") == "on"
        url, token = api_url, api_token
        if allow_override:
            if form.get("url", "").strip():
                url = form["url"].strip()
            if form.get("token", ""):
                token = form["token"]
        if url:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc or len(url) > 2048:
                raise ValueError("The API URL must be a full http:// or https:// address.")
        if token is not None and len(token) > 4096:
            raise ValueError("The token is too long.")
        if not dry_run and not url:
            raise ValueError("No API URL is set up on the server, so only a dry run "
                             "is possible. Set API_URL and restart the app.")

        preset = form.get("preset", "auto")
        label = preset
        if preset == "auto":
            mapping = None
        elif preset == "custom":
            lines = [l for l in form.get("mapping", "").splitlines() if l.strip()]
            if len(lines) > 100:
                raise ValueError("The mapping has too many lines (100 at most).")
            mapping = csvpost.parse_mapping(lines)
        elif preset in csvpost.PRESETS:
            mapping = dict(csvpost.PRESETS[preset])
        else:
            raise ValueError("Unknown mapping preset.")

        token_field = form.get("token_field", "access_key").strip() or "access_key"
        if len(token_field) > 100:
            raise ValueError("The token field name is too long.")
        delimiter = form.get("delimiter", ",")
        if delimiter not in DELIMITERS:
            raise ValueError("Unsupported delimiter.")
        encoding = form.get("encoding", "utf-8-sig")
        if encoding not in ENCODINGS:
            raise ValueError("Unsupported encoding.")

        return csvpost.Settings(
            url=url, token=token or None, token_field=token_field,
            mapping=mapping, mapping_label=label,
            delimiter=delimiter, encoding=encoding,
            as_json=form.get("as_json") == "on",
            timeout=number("timeout", float, 10.0, 1, 120, "Timeout"),
            retries=number("retries", int, 2, 0, 5, "Retries"),
            delay=number("delay", float, 0.0, 0, 60, "Delay"),
            limit=number("limit", int, None, 1, 10_000_000, "Row limit"),
            dry_run=dry_run,
        )

    @app.post("/api/jobs")
    @login_required
    def create_job():
        if jobs.pending() >= MAX_PENDING:
            return fail("Too many imports are running or queued. Wait for one to finish.", 429)
        try:
            settings = build_settings(request.form)
        except ValueError as e:
            return fail(str(e))

        sources, labels = [], []
        available = data_files()
        for name in request.form.getlist("data_files"):
            if name not in available:  # only names we listed: no paths from the client
                return fail("That data file is no longer available. Reload the page.")
            sources.append(csvpost.Source(available[name], name))
            labels.append(f"{data_dir.name}/{name}")

        uploads = [f for f in request.files.getlist("files") if f and f.filename]
        if len(uploads) + len(sources) > MAX_FILES:
            return fail(f"Choose {MAX_FILES} files at most.")
        tmpdir = None
        if uploads:
            tmpdir = tempfile.mkdtemp(prefix="csvpost-")
            os.chmod(tmpdir, 0o700)
            for i, upload in enumerate(uploads):
                original = upload.filename or ""
                if not original.lower().endswith(".csv"):
                    shutil.rmtree(tmpdir, ignore_errors=True)
                    return fail(f"{secure_filename(original) or 'A file'} is not a .csv file.")
                # Stored under a generated name; the client's name is only shown
                path = Path(tmpdir) / f"upload-{i:02d}.csv"
                upload.save(path)
                name = secure_filename(original) or f"upload-{i + 1}.csv"
                sources.append(csvpost.Source(path, name))
                labels.append(name)

        if not sources:
            return fail("Choose at least one CSV file.")

        job = Job(sources, settings, labels, tmpdir)
        jobs.start(job)
        log.info("import %s started: %d file(s), dry_run=%s", job.id, len(sources),
                 settings.dry_run)
        return jsonify(id=job.id, url=url_for("job_page", job_id=job.id)), 201

    return app


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    host = os.environ.get("WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("WEB_PORT", "8000"))
    password = os.environ.get("WEB_PASSWORD")
    generated = not password
    if generated:
        password = secrets.token_urlsafe(12)

    app = create_app(
        password=password,
        data_dir=os.environ.get("WEB_DATA_DIR"),
        api_url=os.environ.get("API_URL"),
        api_token=os.environ.get("API_TOKEN"),
        allow_override=env_flag("WEB_ALLOW_OVERRIDE"),
        secret_key=os.environ.get("WEB_SECRET_KEY"),
        cookie_secure=env_flag("WEB_COOKIE_SECURE"),
        max_upload_mb=int(os.environ.get("WEB_MAX_UPLOAD_MB", "50")),
    )

    try:
        from waitress import serve
    except ImportError:
        sys.exit("waitress is not installed. Activate the project virtual environment "
                 "(source .venv/bin/activate) and run: python -m pip install -r requirements.txt")

    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    print(f"\n  CSV import web app: http://{'localhost' if loopback else host}:{port}")
    if generated:
        print(f"  Password (generated, set WEB_PASSWORD to choose one): {password}")
    if not os.environ.get("API_URL"):
        print("  API_URL is not set: only dry runs are possible.")
    if not loopback:
        print("  WARNING: listening beyond this computer. Serve it over HTTPS "
              "(e.g. behind a reverse proxy) and set WEB_COOKIE_SECURE=1.")
    print()
    serve(app, host=host, port=port, threads=8, ident=None)


if __name__ == "__main__":
    main()
