# MANibela – online driver monitor

Browser version of the MANibela desktop program. A visitor opens the website,
allows the camera, and sees the driver status, eye / gaze / mouth checks, event
history and alarm sound. Nothing to install on the visitor's side.

```
MANibela/
├── backend/                 Python (FastAPI + OpenCV + MediaPipe)
│   ├── main.py              API routes, sessions
│   ├── detector.py          EAR / MAR / gaze rules, thresholds, status logic
│   ├── image_utils.py       JPEG decoding, low-light (CLAHE)
│   ├── events.py            Event history + cooldown
│   ├── requirements.txt
│   ├── Dockerfile
│   └── tests/               20 automated tests
├── frontend/                Website (HTML / CSS / JavaScript)
│   ├── index.html  style.css  app.js
│   └── config.js            <-- set your backend address here when deployed
├── netlify.toml             Netlify settings (website only)
├── render.yaml              Render settings (backend)
└── run_local.bat / .sh      One-click local start
```

## 1. Run it on your computer

Needs **Python 3.10, 3.11 or 3.12**.

- Windows: double-click `run_local.bat`
- macOS / Linux: `./run_local.sh`

Then open **http://localhost:8000** and press *Start camera*. The backend also
serves the website, so there is nothing else to start. (The camera works on
`localhost` without HTTPS.)

Run the tests:

```
cd backend
pip install -r requirements-dev.txt
pytest
```

## 2. Put it online

The website and the Python backend are deployed **separately**:

| Part | Where | Why |
|---|---|---|
| `frontend/` | Netlify | Static files only |
| `backend/` | Render (or any Docker host) | Needs a long-running Python process with OpenCV + MediaPipe |

### Backend (Render)
1. Push this folder to a GitHub repository.
2. In Render: **New → Blueprint**, pick the repository (it reads `render.yaml`),
   or create a **Web Service** with *Docker* and the path `backend/Dockerfile`.
3. After it deploys, open `https://YOUR-SERVICE.onrender.com/api/health`. You
   should see `{"status":"ok",...}`.

### Website (Netlify)
1. Edit `frontend/config.js` and set `apiBase` to the Render address, e.g.
   `https://manibela-api.onrender.com` (no trailing slash). Commit and push.
2. In Netlify: **Add new site → Import from Git**, pick the repository. The
   settings come from `netlify.toml` (publish folder `frontend`).
3. Back in Render, set the environment variable
   `ALLOWED_ORIGINS=https://YOUR-SITE.netlify.app` so only your website can
   call the API.

### Check it
Open the Netlify address from a phone on mobile data, allow the camera, and
walk through the checklist in the deployment plan (section 8).

## How it works

```
Browser camera -> 640px JPEG, ~5 per second -> POST /api/session/{id}/frame
               <- small JSON result (status, flags, face box, events)
```

- Each visitor gets a **session** with its own timers and event history. Idle
  sessions expire after 60 s; the server accepts at most `MAX_SESSIONS` (20).
- One shared MediaPipe model runs in static-image mode behind a lock, so users
  cannot influence each other's results.
- If frames stop arriving for 2 s the running timers reset, so a network stall
  can't produce a false alarm.
- Alarm sounds are the same two square-wave sounds as the desktop app,
  generated in the browser (Web Audio). They are enabled by the *Start camera*
  click, as browsers require.
- Frames are processed in memory and **never saved**.

## Settings

Detection thresholds (8 s eyes-closed, 1.5 s yawn, 2 s looking away, EAR, MAR,
gaze limit) are at the top of `backend/detector.py`. The desktop crash/impact
detection was not carried over.

Server environment variables: `ALLOWED_ORIGINS`, `MAX_SESSIONS`,
`SESSION_TTL_SECONDS`, `MAX_FRAME_BYTES`.
Browser settings (frame rate, size, JPEG quality): `frontend/app.js`, `CFG`.

## Known limitations

- **Latency and cost:** every frame travels to the server. Detection quality
  and delay depend on the connection and the server's CPU.
- **Keep the tab visible.** Browsers slow down background tabs, which pauses
  monitoring. The page asks for a screen wake lock where supported.
- **Sessions live in server memory**, so run a single instance (the Dockerfile
  uses one worker). Restarting the server drops sessions; the website
  recovers automatically.
- **Free hosting tiers** may sleep when idle (slow first start) or lack the RAM
  MediaPipe needs. Check the host's current plans.
- **MediaPipe is pinned to 0.10.21.** Newer versions removed the
  `mp.solutions.face_mesh` API this code uses.
- Behaviour change from the desktop version: when eyes close, the "looking
  away" timer is cleared (the original kept a stale timer that could fire
  instantly when the eyes reopened).
- Experimental aid only. It can miss drowsiness and raise false alarms, and
  must not replace rest or safe driving.
