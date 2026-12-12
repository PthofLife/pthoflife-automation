"""HTTP smoke test: the application served by uvicorn in its own process.

A real server is started the way the README starts it (startup event, schema
migration, worker, graceful shutdown) against a database that still has the
deployed documentary schema, then driven over TCP with the standard library.
A separate process keeps the server's event loop and worker state away from
the other tests.
"""
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
BASE = "/api/documentaries"
UNKNOWN = "00000000-0000-4000-8000-000000000000"


def _http(base_url, method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"{base_url}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.headers.get("content-type", ""), response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("content-type", ""), error.read()


def _json(base_url, method, path, body=None):
    status, content_type, payload = _http(base_url, method, path, body)
    assert content_type.startswith("application/json"), payload[:300]
    return status, json.loads(payload)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("http-smoke")
    db_path = root / "data" / "studio.sqlite3"

    # Reserve a free loopback port for the server process.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    environment = dict(os.environ, PYTHONPATH=os.pathsep.join([str(TESTS_DIR.parent), str(TESTS_DIR)]))
    log_path = root / "server.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(
            [sys.executable, str(TESTS_DIR / "http_smoke_server.py"), str(root), str(port)],
            cwd=TESTS_DIR.parent, env=environment, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 30
            while True:
                if process.poll() is not None:
                    pytest.fail(f"the HTTP server exited with code {process.returncode}:\n{log_path.read_text()}")
                try:
                    if _json(base_url, "GET", "/health") == (200, {"status": "ok"}):
                        break
                except (OSError, AssertionError, ValueError):
                    pass
                if time.monotonic() > deadline:
                    pytest.fail(f"the HTTP server did not start:\n{log_path.read_text()}")
                time.sleep(0.1)

            # The application's own startup brought the deployed schema up to date.
            with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                assert {"documentary_scenes", "documentary_scene_assets"} <= tables
                jobs_before = db.execute("SELECT * FROM jobs").fetchall()
            assert len(jobs_before) == 1
            yield base_url, db_path, jobs_before
        finally:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=20)
                pytest.fail(f"the HTTP server ignored SIGTERM:\n{log_path.read_text()}")
        # After a graceful shutdown uvicorn re-raises the termination signal it
        # captured, so a clean stop on SIGTERM is reported as -SIGTERM.
        clean = (0, -signal.SIGTERM)
        assert process.returncode in clean, f"the HTTP server shut down with code {process.returncode}:\n{log_path.read_text()}"
        assert log_path.read_text().strip() == "", f"unexpected server output:\n{log_path.read_text()}"


def test_health_and_dashboard_over_http(server):
    base_url, _, _ = server
    status, content_type, payload = _http(base_url, "GET", "/")
    assert status == 200 and content_type.startswith("text/html")
    html = payload.decode()
    assert html.startswith("<!doctype html>")
    # The existing video workspace and the documentary panel are both served.
    assert "smoke interview.mp4" in html and "Video jobs" in html and "Add a video" in html
    assert "Shorts highlight suggestions" in html
    assert 'id="generate-documentary-ideas"' in html and "No documentary ideas yet" in html
    assert _json(base_url, "GET", "/api/jobs")[1]["jobs"][0]["original_filename"] == "smoke interview.mp4"
    assert _json(base_url, "GET", "/api/clips")[1] == {"suggestions": []}
    assert _json(base_url, "GET", f"{BASE}/projects") == (200, {"projects": []})


def test_documentary_workflow_over_http(server):
    base_url, db_path, jobs_before = server

    # Ideas
    status, project = _json(base_url, "POST", f"{BASE}/ideas", {"count": 30})
    assert status == 201 and len(project["project"]["ideas"]) == 30
    batch_id = project["project"]["id"]
    idea = project["project"]["ideas"][0]
    approved_idea = _json(base_url, "PATCH", f"{BASE}/ideas/{idea['id']}", {"status": "approved"})
    assert approved_idea[1]["idea"]["status"] == "approved"

    # Project creation
    status, started = _json(base_url, "POST", f"{BASE}/projects", {
        "name": "Smoke project", "description": "Started from an approved idea", "idea_id": idea["id"],
        "priority": "high", "estimated_budget": 300,
    })
    assert status == 201
    project_id = started["project"]["id"]
    assert started["project"]["target_markets"] == idea["target_markets"]
    assert _json(base_url, "PATCH", f"{BASE}/projects/{project_id}/status", {"status": "paused"})[1]["project"]["workflow_status"] == "paused"
    assert _json(base_url, "PATCH", f"{BASE}/projects/{project_id}/status", {"status": "active"})[1]["project"]["workflow_status"] == "active"

    # Research
    status, manual = _json(base_url, "POST", f"{BASE}/ideas/{idea['id']}/research/manual", {
        "claim": "A claim that needs evidence", "source_url": "https://example.org/paper",
        "publisher": "Example Journal", "retrieval_date": "2026-12-01",
    })
    assert status == 201
    research_id = manual["artifact"]["id"]
    verified = _json(base_url, "PATCH", f"{BASE}/research/{research_id}", {"verification_status": "verified"})
    assert verified[1]["artifact"]["verification_status"] == "verified"
    assert len(_json(base_url, "GET", f"{BASE}/ideas/{idea['id']}/research")[1]["artifacts"]) == 1
    assert _json(base_url, "GET", f"{BASE}/projects/{batch_id}")[1]["project"]["stage"] == "research"
    # The project started from the idea reflects the same progress
    assert _json(base_url, "GET", f"{BASE}/projects/{project_id}")[1]["project"]["stage"] == "research"

    # Script
    assert _json(base_url, "POST", f"{BASE}/ideas/{idea['id']}/scripts", {})[0] == 201
    script = _json(base_url, "GET", f"{BASE}/ideas/{idea['id']}/scripts")[1]["scripts"][0]
    assert script["status"] == "draft" and script["main_sections"]
    assert _json(base_url, "POST", f"{BASE}/scripts/{script['id']}/scenes", {})[0] == 409  # not approved yet
    approved = _json(base_url, "PATCH", f"{BASE}/scripts/{script['id']}", {"status": "approved", "approved_by": "smoke-test"})
    assert approved[1]["script"]["status"] == "approved" and approved[1]["script"]["approved_by"] == "smoke-test"
    assert _json(base_url, "GET", f"{BASE}/projects/{project_id}")[1]["project"]["stage"] == "production"

    # Scenes
    status, generated = _json(base_url, "POST", f"{BASE}/scripts/{script['id']}/scenes", {"max_scenes": 4, "target_total_duration": 240})
    assert status == 201 and generated["count"] == 4
    scene = generated["scenes"][0]
    assert _json(base_url, "GET", f"{BASE}/scripts/{script['id']}/scenes")[1]["count"] == 4
    locked = _json(base_url, "PATCH", f"{BASE}/scenes/{scene['id']}", {"is_locked": True})
    assert locked[1]["scene"]["is_locked"] == 1
    status, refused = _json(base_url, "PATCH", f"{BASE}/scenes/{scene['id']}", {"title": "Edited"})
    assert status == 409 and "Unlock" in refused["detail"]

    # Assets
    scene_id = generated["scenes"][1]["id"]
    status, asset = _json(base_url, "POST", f"{BASE}/scenes/{scene_id}/assets", {
        "asset_type": "stock_footage", "file_url": "https://example.org/clip.mp4",
    })
    assert status == 201
    asset_id = asset["asset"]["id"]
    approved_asset = _json(base_url, "POST", f"{BASE}/assets/{asset_id}/approve?notes=Looks%20right")
    assert approved_asset[1]["asset"]["approval_notes"] == "Looks right"
    primary = _json(base_url, "POST", f"{BASE}/scenes/{scene_id}/primary-asset/{asset_id}")
    assert primary[1]["scene"]["primary_asset_id"] == asset_id

    # The dashboard renders everything that was just created
    html = _http(base_url, "GET", "/")[2].decode()
    for expected in (idea["title"], "Smoke project", "Started from an approved idea", "Documentary Script",
                     "Scene Planning", f'id="script-content-{idea["id"]}"', f'id="scenes-content-{idea["id"]}"'):
        assert expected in html, expected
    assert f'''onclick="startDocumentaryProject('{idea["id"]}',''' in html

    # Errors are proper HTTP responses, not server errors
    assert _json(base_url, "GET", f"{BASE}/projects/{UNKNOWN}")[0] == 404
    assert _json(base_url, "PATCH", f"{BASE}/projects/{project_id}/status", {"status": "finished"})[0] == 422
    assert _json(base_url, "PATCH", f"{BASE}/scripts/{script['id']}", {"status": "published"})[0] == 422
    assert _json(base_url, "POST", f"{BASE}/projects", {"name": "No idea", "description": "d"})[0] == 422
    bad_source = {"claim": "c", "source_url": "not-a-url", "retrieval_date": "2026-12-01"}
    assert _json(base_url, "POST", f"{BASE}/ideas/{idea['id']}/research/manual", bad_source)[0] == 422

    # The video and Shorts records are untouched and the database is healthy.
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as db:
        assert db.execute("SELECT * FROM jobs").fetchall() == jobs_before
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
