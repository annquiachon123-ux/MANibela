"""
Face, eye, gaze and mouth analysis (ported from the desktop MANibela app).

Design notes for the web version:
  * One shared MediaPipe FaceMesh model runs in static-image mode, guarded by a
    lock. It keeps no memory between frames, so visitors cannot affect each other.
  * Everything that changes over time (timers, event history) lives in a
    SessionState object, one per visitor.
  * analyze_landmarks() is a pure function of landmarks + state + time, so the
    detection rules can be unit-tested without a camera or a face.
"""

import math
import threading
import time
from dataclasses import dataclass, field

import cv2
import mediapipe as mp

from events import EventLog
from image_utils import enhance_low_light, mean_brightness


# ============================================================
# DETECTION SETTINGS (same values as the desktop app)
# ============================================================

# --- Eyes ---
EAR_THRESHOLD = 0.20
EYE_CLOSED_REQUIRED = 8.0          # seconds eyes must stay closed

LEFT_EYE = [33, 160, 158, 133, 153, 144]
RIGHT_EYE = [362, 385, 387, 263, 373, 380]

# --- Mouth ---
MAR_THRESHOLD = 0.55
MOUTH_OPEN_REQUIRED = 1.5          # seconds mouth must stay open

# --- Looking away (iris position across the eye, 0.5 = straight ahead) ---
GAZE_LIMIT = 0.15
LOOK_AWAY_REQUIRED = 2.0           # seconds before the alert triggers

# MediaPipe iris centers (need refine_landmarks=True)
LEFT_IRIS = 468
RIGHT_IRIS = 473

# --- Low light ---
NORMAL_LIGHT_THRESHOLD = 80

# --- Web-specific ---
# If frames stop arriving for this long (slow network, paused tab), running
# timers are reset so a stale timer can't trigger a false alarm.
STALE_FRAME_GAP = 2.0


def public_config() -> dict:
    """Thresholds the browser needs for display purposes."""

    return {
        "eye_closed_required": EYE_CLOSED_REQUIRED,
        "mouth_open_required": MOUTH_OPEN_REQUIRED,
        "look_away_required": LOOK_AWAY_REQUIRED,
    }


# ============================================================
# SESSION STATE (one per visitor)
# ============================================================

@dataclass
class SessionState:
    eye_closed_start: float | None = None
    mouth_open_start: float | None = None
    look_away_start: float | None = None
    last_frame_time: float | None = None
    last_seen: float = field(default_factory=time.time)
    events: EventLog = field(default_factory=EventLog)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def reset_timers(self):
        self.eye_closed_start = None
        self.mouth_open_start = None
        self.look_away_start = None


# ============================================================
# MEASUREMENTS
# ============================================================

def distance(p1, p2):
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1])


def calculate_ear(landmarks, eye_indices, width, height):
    """Eye Aspect Ratio: small when the eye is closed."""

    points = [
        (landmarks[i].x * width, landmarks[i].y * height)
        for i in eye_indices
    ]

    horizontal = distance(points[0], points[3])

    if horizontal == 0:
        return 0

    return (
        distance(points[1], points[5]) +
        distance(points[2], points[4])
    ) / (2.0 * horizontal)


def calculate_mar(landmarks, width, height):
    """Mouth Aspect Ratio: large when the mouth is wide open."""

    def pt(i):
        return (landmarks[i].x * width, landmarks[i].y * height)

    mouth_width = distance(pt(61), pt(291))

    if mouth_width == 0:
        return 0

    return distance(pt(13), pt(14)) / mouth_width


def calculate_gaze(landmarks):
    """
    Where the iris sits between the corners of the eye, averaged over both
    eyes (0.0 - 1.0). About 0.5 means looking straight ahead.
    """

    ratios = []

    for iris, corner_a, corner_b in (
        (LEFT_IRIS, 33, 133),
        (RIGHT_IRIS, 362, 263),
    ):
        iris_x = landmarks[iris].x
        xa = landmarks[corner_a].x
        xb = landmarks[corner_b].x

        left = min(xa, xb)
        eye_width = abs(xb - xa)

        if eye_width > 0:
            ratios.append((iris_x - left) / eye_width)

    if not ratios:
        return 0.5

    return sum(ratios) / len(ratios)


# ============================================================
# DETECTION RULES
# ============================================================

def analyze_landmarks(landmarks, w, h, state: SessionState, now: float) -> dict:
    """Apply the eye / gaze / mouth rules to one face. Updates state timers."""

    eyes_ok = True
    gaze_ok = True
    mouth_ok = True

    drowsy = False
    looking_away = False
    possible_yawn = False

    # ---------------- EYES ----------------

    ear = (
        calculate_ear(landmarks, LEFT_EYE, w, h) +
        calculate_ear(landmarks, RIGHT_EYE, w, h)
    ) / 2.0

    gaze = calculate_gaze(landmarks)

    if ear < EAR_THRESHOLD:

        # Closed eyes are judged as drowsiness. Iris position is unreliable
        # here, so gaze is not checked (and its timer is cleared).
        eyes_ok = False
        state.look_away_start = None

        if state.eye_closed_start is None:
            state.eye_closed_start = now

        if now - state.eye_closed_start >= EYE_CLOSED_REQUIRED:
            drowsy = True

    else:

        state.eye_closed_start = None

        # ---------------- EYE GAZE ----------------

        if abs(gaze - 0.5) > GAZE_LIMIT:

            gaze_ok = False

            if state.look_away_start is None:
                state.look_away_start = now

            if now - state.look_away_start >= LOOK_AWAY_REQUIRED:
                looking_away = True

        else:
            state.look_away_start = None

    # ---------------- MOUTH ----------------

    mar = calculate_mar(landmarks, w, h)

    if mar > MAR_THRESHOLD:

        mouth_ok = False

        if state.mouth_open_start is None:
            state.mouth_open_start = now

        if now - state.mouth_open_start >= MOUTH_OPEN_REQUIRED:
            possible_yawn = True

    else:
        state.mouth_open_start = None

    closed_seconds = (
        now - state.eye_closed_start if state.eye_closed_start is not None else 0.0
    )

    return {
        "eyes_ok": eyes_ok,
        "gaze_ok": gaze_ok,
        "mouth_ok": mouth_ok,
        "drowsy": drowsy,
        "looking_away": looking_away,
        "possible_yawn": possible_yawn,
        "closed_seconds": closed_seconds,
        "ear": ear,
        "mar": mar,
        "gaze": gaze,
    }


def decide_status(face_found, drowsy, looking_away, possible_yawn):
    """Highest priority first. Returns (status, level, banner, alarm_level)."""

    if drowsy:
        return "DROWSY", "danger", "WAKE UP!", 2

    if looking_away:
        return "LOOKING AWAY", "danger", "EYES ON THE ROAD!", 2

    if possible_yawn:
        return "YAWNING", "warning", None, 1

    if not face_found:
        return "NO FACE", "idle", None, 0

    return "ATTENTIVE", "good", None, 0


# ============================================================
# FRAME ANALYSIS
# ============================================================

class FaceAnalyzer:
    """Wraps one shared FaceMesh model. Thread-safe."""

    def __init__(self):
        self._lock = threading.Lock()
        self._mesh = None

    def _get_mesh(self):
        if self._mesh is None:
            self._mesh = mp.solutions.face_mesh.FaceMesh(
                static_image_mode=True,      # no tracking memory between users
                max_num_faces=1,
                refine_landmarks=True,       # needed for iris landmarks
                min_detection_confidence=0.6,
            )
        return self._mesh

    def close(self):
        with self._lock:
            if self._mesh is not None:
                self._mesh.close()
                self._mesh = None

    def process(self, frame_bgr, state: SessionState, now: float | None = None) -> dict:
        """Analyze one frame for one session and return a compact result."""

        now = time.time() if now is None else now

        # Frames stopped arriving for a while: don't trust running timers.
        if state.last_frame_time is not None and now - state.last_frame_time > STALE_FRAME_GAP:
            state.reset_timers()
        state.last_frame_time = now

        # Mirror the image, like the desktop app (so left/right feel natural).
        frame = cv2.flip(frame_bgr, 1)

        brightness = mean_brightness(frame)
        low_light = brightness < NORMAL_LIGHT_THRESHOLD

        if low_light:
            frame = enhance_low_light(frame)

        h, w = frame.shape[:2]

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb.flags.writeable = False

        with self._lock:
            results = self._get_mesh().process(rgb)

        face_found = bool(results.multi_face_landmarks)

        flags = {
            "eyes_ok": True, "gaze_ok": True, "mouth_ok": True,
            "drowsy": False, "looking_away": False, "possible_yawn": False,
            "closed_seconds": 0.0, "ear": None, "mar": None, "gaze": None,
        }
        face_box = None
        iris = []

        if face_found:

            landmarks = results.multi_face_landmarks[0].landmark

            flags = analyze_landmarks(landmarks, w, h, state, now)

            xs = [p.x for p in landmarks]
            ys = [p.y for p in landmarks]
            face_box = {
                "x1": max(0.0, min(xs)), "y1": max(0.0, min(ys)),
                "x2": min(1.0, max(xs)), "y2": min(1.0, max(ys)),
            }
            iris = [
                [landmarks[LEFT_IRIS].x, landmarks[LEFT_IRIS].y],
                [landmarks[RIGHT_IRIS].x, landmarks[RIGHT_IRIS].y],
            ]

        else:
            # No face: no alarm, just reset the timers.
            state.reset_timers()

        # ---------------- EVENTS ----------------

        if flags["drowsy"]:
            state.events.add("Drowsiness Detected", now)

        if flags["looking_away"]:
            state.events.add("Looking Away", now)

        if flags["possible_yawn"]:
            state.events.add("Possible Yawn", now)

        status, level, banner, alarm_level = decide_status(
            face_found, flags["drowsy"], flags["looking_away"], flags["possible_yawn"]
        )

        def rnd(value):
            return None if value is None else round(float(value), 3)

        return {
            "status": status,
            "level": level,
            "banner": banner,
            "alarm_level": alarm_level,
            "face_found": face_found,
            "eyes_ok": flags["eyes_ok"],
            "gaze_ok": flags["gaze_ok"],
            "mouth_ok": flags["mouth_ok"],
            "eyes_closed_seconds": round(flags["closed_seconds"], 2),
            "eye_closed_required": EYE_CLOSED_REQUIRED,
            "low_light": low_light,
            "face_box": face_box,
            "iris": iris,
            "metrics": {
                "ear": rnd(flags["ear"]),
                "mar": rnd(flags["mar"]),
                "gaze": rnd(flags["gaze"]),
                "brightness": round(brightness, 1),
            },
            "events": state.events.to_list(),
        }
