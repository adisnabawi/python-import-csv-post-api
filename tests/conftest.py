import importlib.util
from pathlib import Path

import pytest
import requests

import csvpost

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def write_csv(tmp_path):
    """Write a CSV file under tmp_path and return its path."""
    def _write(name, text, encoding="utf-8"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding=encoding)
        return path
    return _write


ENERGY_CSV = (
    "ID,Timestamp,Device Time,Real Power (kW),Energy (kWh)\n"
    "1,26/01/2021 0:00,26012021-000001,4349,6.04028\n"
    "2,26/01/2021 0:00,26012021-000007,4328,6.01111\n"
)

EDUCATION_CSV = (
    "Record ID,Student ID,School Code,Form,Subject,Exam,Exam Date,Score,Grade\n"
    "1,STU-0001,SCH-001,Form 5,English,Mid-Year 2024,14/05/2024,86,A\n"
)


class FakeResponse:
    def __init__(self, status_code=200, text="ok"):
        self.status_code = status_code
        self.text = text

    @property
    def ok(self):
        return self.status_code < 400


class FakePoster:
    """Stands in for requests.Session.post; records calls and replays responses.

    Each item in `responses` is a status code, a FakeResponse or an exception
    instance to raise. The last item repeats once the list runs out.
    """

    def __init__(self, responses=(200,)):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, session, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        item = self.responses[min(len(self.calls), len(self.responses)) - 1]
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, int):
            return FakeResponse(item)
        return item


@pytest.fixture
def fake_post(monkeypatch):
    """Replace HTTP POSTs with a FakePoster and skip retry back-off sleeps."""
    def _install(*responses):
        poster = FakePoster(responses or (200,))
        monkeypatch.setattr(requests.Session, "post",
                            lambda session, url, **kw: poster(session, url, **kw))
        monkeypatch.setattr(csvpost.time, "sleep", lambda _s: None)
        return poster
    return _install


@pytest.fixture(scope="session")
def cli():
    """The import-csv-post.py module (its file name isn't importable directly)."""
    spec = importlib.util.spec_from_file_location("import_csv_post", ROOT / "import-csv-post.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
