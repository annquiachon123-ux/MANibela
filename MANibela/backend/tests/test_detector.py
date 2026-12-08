"""Detection rules, tested with synthetic landmarks (no camera or face needed)."""

from types import SimpleNamespace

import detector as d
from detector import SessionState, analyze_landmarks, decide_status

W = H = 100


def make_landmarks(eyes_open=True, iris_ratio=0.5, mouth_open=False):
    """A fake 478-point face. Only the points the rules use are meaningful."""

    pts = [SimpleNamespace(x=0.5, y=0.5) for _ in range(478)]

    def put(i, x, y):
        pts[i] = SimpleNamespace(x=x, y=y)

    vertical = 0.04 if eyes_open else 0.004

    # Eyes: corner, top, top, corner, bottom, bottom (0.1 wide)
    for idx, x0 in ((d.LEFT_EYE, 0.30), (d.RIGHT_EYE, 0.60)):
        put(idx[0], x0, 0.40)
        put(idx[3], x0 + 0.10, 0.40)
        put(idx[1], x0 + 0.03, 0.40 - vertical / 2)
        put(idx[2], x0 + 0.07, 0.40 - vertical / 2)
        put(idx[5], x0 + 0.03, 0.40 + vertical / 2)   # pairs with idx[1]
        put(idx[4], x0 + 0.07, 0.40 + vertical / 2)   # pairs with idx[2]

    # Irises: ratio measured from the left corner of each eye
    put(d.LEFT_IRIS, 0.30 + 0.10 * iris_ratio, 0.40)
    put(d.RIGHT_IRIS, 0.60 + 0.10 * iris_ratio, 0.40)

    # Mouth: corners 61 / 291, lips 13 / 14
    gap = 0.07 if mouth_open else 0.002
    put(61, 0.40, 0.70)
    put(291, 0.50, 0.70)
    put(13, 0.45, 0.70 - gap / 2)
    put(14, 0.45, 0.70 + gap / 2)

    return pts


def run(landmarks, state, start, seconds, step=0.5):
    """Feed the same face for N seconds; return the last analysis."""
    result = None
    t = start
    while t <= start + seconds + 1e-9:
        result = analyze_landmarks(landmarks, W, H, state, t)
        t += step
    return result


# ---------------- measurements ----------------

def test_ear_open_vs_closed():
    open_ear = d.calculate_ear(make_landmarks(True), d.LEFT_EYE, W, H)
    closed_ear = d.calculate_ear(make_landmarks(False), d.LEFT_EYE, W, H)
    assert open_ear > d.EAR_THRESHOLD
    assert closed_ear < d.EAR_THRESHOLD


def test_mar_open_vs_closed():
    assert d.calculate_mar(make_landmarks(mouth_open=False), W, H) < d.MAR_THRESHOLD
    assert d.calculate_mar(make_landmarks(mouth_open=True), W, H) > d.MAR_THRESHOLD


def test_gaze_ratio():
    assert abs(d.calculate_gaze(make_landmarks(iris_ratio=0.5)) - 0.5) < 1e-6
    assert d.calculate_gaze(make_landmarks(iris_ratio=0.9)) > 0.85


# ---------------- eye closure: 8 seconds ----------------

def test_eyes_closed_alarm_only_after_8_seconds():
    state = SessionState()
    closed = make_landmarks(eyes_open=False)

    r = run(closed, state, start=0, seconds=7.5)
    assert r["eyes_ok"] is False          # shown as CLOSED immediately
    assert r["drowsy"] is False           # but no alarm yet

    r = analyze_landmarks(closed, W, H, state, 8.0)
    assert r["drowsy"] is True


def test_blink_resets_the_eye_timer():
    state = SessionState()
    run(make_landmarks(eyes_open=False), state, start=0, seconds=6)
    run(make_landmarks(eyes_open=True), state, start=6.5, seconds=0.5)
    r = run(make_landmarks(eyes_open=False), state, start=7.5, seconds=6)
    assert r["drowsy"] is False


# ---------------- looking away / yawning ----------------

def test_looking_away_after_2_seconds():
    state = SessionState()
    away = make_landmarks(iris_ratio=0.95)

    r = run(away, state, start=0, seconds=1.5)
    assert r["gaze_ok"] is False and r["looking_away"] is False

    r = analyze_landmarks(away, W, H, state, 2.0)
    assert r["looking_away"] is True


def test_yawn_after_1_5_seconds():
    state = SessionState()
    yawn = make_landmarks(mouth_open=True)

    r = run(yawn, state, start=0, seconds=1.0)
    assert r["mouth_ok"] is False and r["possible_yawn"] is False

    r = analyze_landmarks(yawn, W, H, state, 1.5)
    assert r["possible_yawn"] is True


def test_attentive_face_triggers_nothing():
    state = SessionState()
    r = run(make_landmarks(), state, start=0, seconds=20)
    assert not (r["drowsy"] or r["looking_away"] or r["possible_yawn"])
    assert r["eyes_ok"] and r["gaze_ok"] and r["mouth_ok"]


# ---------------- status priority ----------------

def test_status_priority():
    assert decide_status(True, True, True, True)[0] == "DROWSY"
    assert decide_status(True, False, True, True)[0] == "LOOKING AWAY"
    assert decide_status(True, False, False, True)[0] == "YAWNING"
    assert decide_status(False, False, False, False)[0] == "NO FACE"
    assert decide_status(True, False, False, False)[0] == "ATTENTIVE"
    assert decide_status(True, True, False, False)[3] == 2   # siren
    assert decide_status(True, False, False, True)[3] == 1   # warning beeps
    assert decide_status(False, False, False, False)[3] == 0 # silent


# ---------------- event cooldown ----------------

def test_event_cooldown():
    from events import EventLog
    log = EventLog()
    assert log.add("Looking Away", now=100.0) is True
    assert log.add("Looking Away", now=102.0) is False   # inside 5 s cooldown
    assert log.add("Looking Away", now=105.5) is True
    assert len(log.to_list()) == 2
    for i in range(20):
        log.add(f"Event {i}", now=200.0 + i)
    assert len(log.to_list()) == 8                        # capped
