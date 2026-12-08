"""End-to-end API tests, including a real face photo through MediaPipe."""

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture()
def client():
    with TestClient(main.app) as c:
        yield c


def jpeg(img) -> bytes:
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


def face_image():
    skimage_data = pytest.importorskip("skimage.data")
    rgb = skimage_data.astronaut()                      # a real portrait photo
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    return cv2.resize(bgr, (640, 640))


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_session_lifecycle(client):
    sid = client.post("/api/session").json()["session_id"]
    assert client.post(f"/api/session/{sid}/stop").json()["stopped"] is True
    r = client.post(f"/api/session/{sid}/frame", content=jpeg(np.zeros((90, 160, 3), np.uint8)))
    assert r.status_code == 404                         # stopped sessions are gone


def test_unknown_session_is_404(client):
    r = client.post("/api/session/nope/frame", content=b"x")
    assert r.status_code == 404


def test_bad_frames_rejected(client):
    sid = client.post("/api/session").json()["session_id"]
    assert client.post(f"/api/session/{sid}/frame", content=b"").status_code == 400
    assert client.post(f"/api/session/{sid}/frame", content=b"not an image").status_code == 400


def test_blank_frame_is_no_face_and_silent(client):
    sid = client.post("/api/session").json()["session_id"]
    blank = np.full((360, 640, 3), 128, np.uint8)
    r = client.post(f"/api/session/{sid}/frame", content=jpeg(blank)).json()
    assert r["status"] == "NO FACE"
    assert r["alarm_level"] == 0 and r["face_found"] is False
    assert r["face_box"] is None


def test_dark_frame_reports_low_light(client):
    sid = client.post("/api/session").json()["session_id"]
    dark = np.full((360, 640, 3), 20, np.uint8)
    r = client.post(f"/api/session/{sid}/frame", content=jpeg(dark)).json()
    assert r["low_light"] is True


def test_real_face_is_detected(client):
    sid = client.post("/api/session").json()["session_id"]
    r = client.post(f"/api/session/{sid}/frame", content=jpeg(face_image())).json()
    assert r["face_found"] is True
    box = r["face_box"]
    assert 0 <= box["x1"] < box["x2"] <= 1 and 0 <= box["y1"] < box["y2"] <= 1
    assert len(r["iris"]) == 2
    assert r["metrics"]["ear"] is not None
    assert r["status"] in {"ATTENTIVE", "YAWNING", "LOOKING AWAY", "DROWSY"}


def test_sessions_do_not_share_state(client):
    a = client.post("/api/session").json()["session_id"]
    b = client.post("/api/session").json()["session_id"]
    assert a != b
    sa, sb = main.store.get(a), main.store.get(b)
    assert sa is not sb and sa.events is not sb.events
    sa.events.add("Looking Away")
    assert sb.events.to_list() == []


def test_session_cap(client, monkeypatch):
    monkeypatch.setattr(main.store, "max_sessions", main.store.count() + 1)
    assert client.post("/api/session").status_code == 200
    assert client.post("/api/session").status_code == 503


def test_session_expiry(client, monkeypatch):
    sid = client.post("/api/session").json()["session_id"]
    monkeypatch.setattr(main.store, "ttl", -1)          # everything counts as idle
    assert main.store.get(sid) is None
