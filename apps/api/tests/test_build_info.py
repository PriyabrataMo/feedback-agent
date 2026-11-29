"""/healthz and /readyz name the build the process runs (docs/releasing.md): a deploy's smoke check reads them."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_health_checks_name_the_build(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, build_number=42, build_commit="abc1234"))
    with TestClient(app) as c:
        for path in ("/healthz", "/readyz"):
            body = c.get(path).json()
            assert (body["build"], body["commit"]) == (42, "abc1234"), path


def test_outside_a_build_both_are_null(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as c:
        body = c.get("/healthz").json()
    assert body["build"] is None and body["commit"] is None


@pytest.mark.parametrize(("raw", "expected"), [("17", 17), ("", None), ("12a", None), ("-3", None)])
def test_build_number_from_env(monkeypatch, raw, expected):
    monkeypatch.setenv("BUILD_NUMBER", raw)
    monkeypatch.setenv("BUILD_COMMIT", "deadbeef")
    settings = Settings.from_env()
    assert settings.build_number == expected
    assert settings.build_commit == "deadbeef"
