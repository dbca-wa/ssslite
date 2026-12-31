"""Unit tests for the ssslite Bottle application.

Runs the WSGI app in-process with WebTest (no server, no network).
The only outbound call, /query-slip/ibp, is tested with requests.get mocked,
and SLIP environment variables are set per-test so no real credentials are used.
"""

import os
import subprocess
import sys

import pytest
import requests
import webtest

import ssslite

app = webtest.TestApp(ssslite.application)

SLIP_URL = "https://slip.example.com/ibp"
QUERY_PARAMS = {
    "f": "geojson",
    "outFields": "*",
    "returnGeometry": True,
    "geometry": "115.85,-31.95",
    "geometryType": "esriGeometryPoint",
    "spatialRel": "esriSpatialRelIntersects",
}


@pytest.fixture(autouse=True)
def slip_env(monkeypatch):
    """Set fake SLIP credentials so no real .env or credentials are ever used."""
    monkeypatch.setenv("SLIP_URL_IBP", SLIP_URL)
    monkeypatch.setenv("SLIP_USERNAME", "test-user")
    monkeypatch.setenv("SLIP_PASSWORD", "test-password")


@pytest.fixture
def mock_upstream(mocker):
    """Patch ssslite.requests.get with a fake response built from a JSON payload."""

    def factory(payload=None, error=False):
        resp = mocker.Mock()
        resp.status_code = 500 if error else 200
        resp.json.return_value = payload or {"features": []}
        resp.raise_for_status.side_effect = requests.HTTPError("upstream error") if error else None
        return mocker.patch("ssslite.requests.get", return_value=resp)

    return factory


# --- Routing and static content ---


def test_index_redirects_to_todaysburns():
    resp = app.get("/", status=302)
    assert resp.headers["Location"].endswith("/todaysburns")


def test_todaysburns_serves_html_with_no_store():
    resp = app.get("/todaysburns")
    assert resp.status_int == 200
    assert resp.content_type == "text/html"
    assert resp.headers["Cache-Control"] == "no-store"


def test_ibp_serves_html():
    resp = app.get("/ibp")
    assert resp.status_int == 200
    assert resp.content_type == "text/html"


def test_bait_serves_html():
    resp = app.get("/bait")
    assert resp.status_int == 200
    assert resp.content_type == "text/html"


def test_favicon_served():
    resp = app.get("/favicon.ico")
    assert resp.status_int == 200
    assert len(resp.body) > 0


def test_static_file_served():
    resp = app.get("/static/ibp.js")
    assert resp.status_int == 200


@pytest.mark.parametrize("path", ["/livez", "/readyz"])
def test_health_endpoints(path):
    resp = app.get(path)
    assert resp.status_int == 200
    assert resp.body == b"OK"


def test_unknown_route_returns_404():
    resp = app.get("/nope", expect_errors=True)
    assert resp.status_int == 404
    assert "Not found" in resp.text


def test_wrong_method_returns_405():
    resp = app.post("/livez", expect_errors=True)
    assert resp.status_int == 405
    assert "Not allowed" in resp.text


# --- /query-slip/ibp ---


def test_query_slip_builds_upstream_request_and_strips_quotes(mock_upstream):
    payload = {
        "features": [{"properties": {"purpose": '"Ground burning"'}}],
    }
    mock_upstream(payload)

    resp = app.get("/query-slip/ibp?x=115.85&y=-31.95")

    ssslite.requests.get.assert_called_once_with(
        f"{SLIP_URL}/query", auth=("test-user", "test-password"), params=QUERY_PARAMS
    )
    assert resp.status_int == 200
    assert resp.content_type == "application/json"
    assert resp.headers["Cache-Control"] == "no-store"
    body = resp.json
    assert body["features"][0]["properties"]["purpose"] == "Ground burning"


def test_query_slip_no_features_returns_empty_json(mock_upstream):
    mock_upstream({"features": []})

    resp = app.get("/query-slip/ibp?x=115.85&y=-31.95")

    assert resp.status_int == 200
    assert resp.content_type == "application/json"
    assert resp.json == {}


def test_query_slip_feature_without_purpose_does_not_crash(mock_upstream):
    payload = {"features": [{"properties": {}}]}
    mock_upstream(payload)

    resp = app.get("/query-slip/ibp?x=115.85&y=-31.95")

    assert resp.status_int == 200
    assert resp.json["features"][0]["properties"]["purpose"] == ""


def test_query_slip_null_purpose_treated_as_empty(mock_upstream):
    payload = {"features": [{"properties": {"purpose": None}}]}
    mock_upstream(payload)

    resp = app.get("/query-slip/ibp?x=115.85&y=-31.95")

    assert resp.status_int == 200
    assert resp.json["features"][0]["properties"]["purpose"] == ""


def test_query_slip_upstream_error_returns_500(mock_upstream):
    mock_upstream(error=True)

    resp = app.get("/query-slip/ibp?x=115.85&y=-31.95", expect_errors=True)

    assert resp.status_int == 500


# --- Import-time behaviour ---


def test_import_succeeds_without_dotenv(tmp_path):
    """The .env autoload must not crash when the file is absent."""
    env = os.environ.copy()
    env["PYTHONPATH"] = ssslite.PROJECT_DIR
    result = subprocess.run(
        [sys.executable, "-c", "import ssslite"],
        capture_output=True,
        cwd=tmp_path,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode()
