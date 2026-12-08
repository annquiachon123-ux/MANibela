/* MANibela – browser side
 *
 * Camera (getUserMedia) -> small JPEG frames -> Python API -> detection result
 * -> dashboard, face brackets, event history and alarm sound.
 */
(() => {
  "use strict";

  // ------------------------------------------------------------
  // Settings
  // ------------------------------------------------------------

  const CFG = Object.assign(
    {
      apiBase: "",
      frameWidth: 640,        // frames are downscaled to this width before sending
      jpegQuality: 0.6,
      targetFps: 5,           // frames per second sent to the server
      requestTimeoutMs: 6000,
    },
    window.MANIBELA_CONFIG || {}
  );

  const API = String(CFG.apiBase || "").replace(/\/+$/, "");

  const COLORS = {
    cyan: "#37d9e6",
    amber: "#ffa31a",
    red: "#ff4545",
    green: "#38d27a",
    white: "#ffffff",
  };

  // ------------------------------------------------------------
  // Elements
  // ------------------------------------------------------------

  const $ = (id) => document.getElementById(id);

  const el = {
    startBtn: $("startBtn"),
    stopBtn: $("stopBtn"),
    stage: $("stage"),
    video: $("video"),
    overlay: $("overlay"),
    grab: $("grab"),
    banner: $("banner"),
    lowLight: $("lowLight"),
    strip: $("strip"),
    statusWord: $("statusWord"),
    statusHint: $("statusHint"),
    lampEyes: $("lampEyes"),
    lampGaze: $("lampGaze"),
    lampMouth: $("lampMouth"),
    closure: $("closure"),
    closureLabel: $("closureLabel"),
    closureTime: $("closureTime"),
    closureBar: $("closureBar"),
    events: $("events"),
    volume: $("volume"),
    muteBtn: $("muteBtn"),
    testBtn: $("testBtn"),
    connection: $("connection"),
  };

  // ------------------------------------------------------------
  // Alarm sound (browser replacement for winsound)
  // Same two sounds as the desktop app, generated as square waves.
  // ------------------------------------------------------------

  const Sound = (() => {
    const RATE = 22050;
    let ctx = null;
    let gain = null;
    let source = null;
    let current = 0;           // 0 = silent, 1 = warning beeps, 2 = siren
    let volume = 0.7;
    let muted = false;
    let buffers = null;

    function squareBuffer(samples) {
      const buf = ctx.createBuffer(1, samples.length, RATE);
      buf.copyToChannel(samples, 0);
      return buf;
    }

    function buildBuffers() {
      // Warning: three sharp 1800 Hz beeps
      const beep = Math.floor(RATE * 0.15);
      const gap = Math.floor(RATE * 0.08);
      const warning = new Float32Array(3 * (beep + gap));
      let pos = 0;
      for (let n = 0; n < 3; n++) {
        let phase = 0;
        for (let i = 0; i < beep; i++) {
          phase += (2 * Math.PI * 1800) / RATE;
          warning[pos++] = Math.sin(phase) >= 0 ? 1 : -1;
        }
        pos += gap; // silence
      }

      // Siren: sweeping 700 - 2200 Hz over two seconds
      const total = RATE * 2;
      const siren = new Float32Array(total);
      let phase = 0;
      for (let i = 0; i < total; i++) {
        const t = i / total;
        const tri = 1 - Math.abs(2 * t - 1);
        phase += (2 * Math.PI * (700 + 1500 * tri)) / RATE;
        siren[i] = Math.sin(phase) >= 0 ? 1 : -1;
      }

      return { 1: squareBuffer(warning), 2: squareBuffer(siren) };
    }

    function applyGain() {
      if (gain) gain.gain.value = muted ? 0 : volume;
    }

    // Must be called from a user action (a click) so the browser allows audio.
    function unlock() {
      if (!ctx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return false;
        ctx = new AC();
        gain = ctx.createGain();
        gain.connect(ctx.destination);
        buffers = buildBuffers();
      }
      if (ctx.state === "suspended") ctx.resume();
      applyGain();
      return true;
    }

    function play(level, loop) {
      const node = ctx.createBufferSource();
      node.buffer = buffers[level];
      node.loop = loop;
      node.connect(gain);
      node.start();
      return node;
    }

    function stopSource() {
      if (source) {
        try { source.stop(); } catch (_) { /* already stopped */ }
        source.disconnect();
        source = null;
      }
    }

    return {
      unlock,

      start(level) {
        if (!ctx || level === current) return;
        stopSource();
        current = level;
        if (level) source = play(level, true);
      },

      stop() {
        stopSource();
        current = 0;
      },

      test() {
        if (!unlock()) return;
        const node = play(1, false);
        node.onended = () => node.disconnect();
      },

      setVolume(v) { volume = v; applyGain(); },

      toggleMute() { muted = !muted; applyGain(); return muted; },
    };
  })();

  // ------------------------------------------------------------
  // App state
  // ------------------------------------------------------------

  let running = false;
  let stream = null;
  let sessionId = null;
  let loopTimer = null;
  let inFlight = null;         // AbortController of the current request
  let failures = 0;
  let wakeLock = null;

  // ------------------------------------------------------------
  // UI helpers
  // ------------------------------------------------------------

  function setConnection(state, text) {
    el.connection.dataset.state = state;
    el.connection.textContent = "Server: " + text;
  }

  function setStatus(word, level, hint) {
    el.strip.dataset.level = level;
    el.statusWord.textContent = word;
    el.statusHint.textContent = hint;
  }

  function setLamp(lamp, ok, okText, badText) {
    const value = lamp.querySelector(".lamp-value");
    if (ok === null) {
      lamp.dataset.ok = "";
      value.textContent = "–";
    } else {
      lamp.dataset.ok = String(ok);
      value.textContent = ok ? okText : badText;
    }
  }

  function clearLamps() {
    setLamp(el.lampEyes, null);
    setLamp(el.lampGaze, null);
    setLamp(el.lampMouth, null);
    el.closure.hidden = true;
  }

  function renderEvents(list) {
    el.events.textContent = "";

    if (!list || list.length === 0) {
      const li = document.createElement("li");
      li.className = "empty";
      li.textContent = "No events recorded";
      el.events.appendChild(li);
      return;
    }

    for (const ev of list) {
      const li = document.createElement("li");
      const time = document.createElement("span");
      const name = document.createElement("span");
      time.className = "time";
      time.textContent = new Date(ev.ts).toLocaleTimeString([], {
        hour: "2-digit", minute: "2-digit", second: "2-digit",
      });
      name.textContent = ev.event;
      li.append(time, name);
      el.events.appendChild(li);
    }
  }

  const HINTS = {
    ATTENTIVE: "Eyes open and on the road.",
    DROWSY: "Eyes have been closed too long.",
    "LOOKING AWAY": "Your gaze has left the road.",
    YAWNING: "Yawning detected. Consider taking a break.",
    "NO FACE": "No face in view. Face the camera so it can monitor you.",
  };

  function titleCase(text) {
    return text.charAt(0) + text.slice(1).toLowerCase();
  }

  function render(r) {
    // Status strip
    setStatus(titleCase(r.status), r.level, HINTS[r.status] || "");

    // Lamps
    if (r.face_found) {
      setLamp(el.lampEyes, r.eyes_ok, "Open", "Closed");
      setLamp(el.lampGaze, r.gaze_ok, "On road", "Away");
      setLamp(el.lampMouth, r.mouth_ok, "Normal", "Yawning");
    } else {
      clearLamps();
    }

    // Eyes-closed countdown toward the alarm
    const required = r.eye_closed_required || 8;
    if (r.face_found && r.eyes_closed_seconds > 0) {
      const secs = Math.min(r.eyes_closed_seconds, required);
      el.closure.hidden = false;
      el.closure.dataset.hot = String(secs >= required);
      el.closureTime.textContent = secs.toFixed(1) + " s of " + required + " s";
      el.closureBar.style.width = (secs / required) * 100 + "%";
    } else {
      el.closure.hidden = true;
    }

    // Banner + flashing border
    if (r.banner) {
      el.banner.textContent = r.banner;
      el.banner.hidden = false;
    } else {
      el.banner.hidden = true;
    }
    el.stage.classList.toggle("alert", Boolean(r.banner));

    el.lowLight.hidden = !r.low_light;

    renderEvents(r.events);
    drawOverlay(r);

    // Sound
    if (r.alarm_level) Sound.start(r.alarm_level);
    else Sound.stop();
  }

  // ------------------------------------------------------------
  // Overlay: face brackets and pupil markers
  // ------------------------------------------------------------

  function glowLine(ctx, x1, y1, x2, y2, color, thickness) {
    ctx.lineCap = "round";
    ctx.strokeStyle = color;
    ctx.lineWidth = thickness + 3;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();

    ctx.strokeStyle = COLORS.white;
    ctx.lineWidth = Math.max(1, thickness - 1);
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  }

  function drawOverlay(r) {
    const canvas = el.overlay;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const pw = Math.round(rect.width * dpr);
    const ph = Math.round(rect.height * dpr);

    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);

    if (!r || !r.face_box) return;

    const W = rect.width;
    const H = rect.height;
    const scale = Math.max(0.5, W / 1280);
    const pad = 20 * scale;
    const len = 30 * scale;
    const thick = Math.max(2, 3 * scale);

    const b = r.face_box;
    const x1 = Math.max(0, b.x1 * W - pad);
    const y1 = Math.max(0, b.y1 * H - pad);
    const x2 = Math.min(W, b.x2 * W + pad);
    const y2 = Math.min(H, b.y2 * H + pad);

    const color =
      r.level === "danger" ? COLORS.red :
      r.level === "warning" ? COLORS.amber : COLORS.cyan;

    const corners = [
      [x1, y1, x1 + len, y1, x1, y1 + len],
      [x2, y1, x2 - len, y1, x2, y1 + len],
      [x1, y2, x1 + len, y2, x1, y2 - len],
      [x2, y2, x2 - len, y2, x2, y2 - len],
    ];
    for (const [cx, cy, hx, hy, vx, vy] of corners) {
      glowLine(ctx, cx, cy, hx, hy, color, thick);
      glowLine(ctx, cx, cy, vx, vy, color, thick);
    }

    // Pupil markers: green when looking at the road, red when away
    ctx.fillStyle = r.gaze_ok ? COLORS.green : COLORS.red;
    for (const [ix, iy] of r.iris || []) {
      ctx.beginPath();
      ctx.arc(ix * W, iy * H, Math.max(3, 4 * scale), 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function clearOverlay() {
    const ctx = el.overlay.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, el.overlay.width, el.overlay.height);
  }

  // ------------------------------------------------------------
  // Backend communication
  // ------------------------------------------------------------

  class ApiError extends Error {
    constructor(status, message) {
      super(message);
      this.status = status;
    }
  }

  async function api(path, options = {}) {
    const controller = new AbortController();
    inFlight = controller;
    const timer = setTimeout(() => controller.abort(), CFG.requestTimeoutMs);

    try {
      const res = await fetch(API + path, { ...options, signal: controller.signal });
      if (!res.ok) {
        let detail = "";
        try { detail = (await res.json()).detail || ""; } catch (_) { /* no body */ }
        throw new ApiError(res.status, detail || "Request failed (" + res.status + ")");
      }
      return await res.json();
    } finally {
      clearTimeout(timer);
      if (inFlight === controller) inFlight = null;
    }
  }

  async function createSession() {
    const data = await api("/api/session", { method: "POST" });
    sessionId = data.session_id;
  }

  function captureFrame() {
    const vw = el.video.videoWidth;
    const vh = el.video.videoHeight;
    if (!vw || !vh) return Promise.resolve(null);

    const w = Math.min(CFG.frameWidth, vw);
    const h = Math.round((w * vh) / vw);

    el.grab.width = w;
    el.grab.height = h;
    el.grab.getContext("2d").drawImage(el.video, 0, 0, w, h);

    return new Promise((resolve) => el.grab.toBlob(resolve, "image/jpeg", CFG.jpegQuality));
  }

  async function tick() {
    if (!running) return;

    const started = performance.now();

    try {
      const blob = await captureFrame();

      if (blob && running) {
        const result = await api("/api/session/" + encodeURIComponent(sessionId) + "/frame", {
          method: "POST",
          headers: { "Content-Type": "image/jpeg" },
          body: blob,
        });

        if (!running) return;

        failures = 0;
        setConnection("ok", "connected");
        render(result);
      }
    } catch (err) {
      if (!running) return;

      if (err instanceof ApiError && err.status === 404) {
        // Session expired on the server (idle or restarted): start a new one.
        try { await createSession(); failures = 0; } catch (_) { failures++; }
      } else {
        failures++;
      }

      if (failures >= 2) {
        Sound.stop();
        el.stage.classList.remove("alert");
        el.banner.hidden = true;
        clearOverlay();
        clearLamps();
        setStatus("Connection lost", "idle", "Retrying. Monitoring is paused until the server responds.");
        setConnection("error", err && err.message ? err.message : "not reachable");
      }
    }

    if (!running) return;

    const interval = 1000 / CFG.targetFps;
    const backoff = failures ? Math.min(3000, failures * 500) : 0;
    const wait = Math.max(0, interval - (performance.now() - started)) + backoff;
    loopTimer = setTimeout(tick, wait);
  }

  // ------------------------------------------------------------
  // Start / stop
  // ------------------------------------------------------------

  function cameraErrorMessage(err) {
    switch (err && err.name) {
      case "NotAllowedError":
      case "SecurityError":
        return "Camera access was blocked. Allow the camera for this site in your browser settings, then try again.";
      case "NotFoundError":
      case "OverconstrainedError":
        return "No camera was found on this device.";
      case "NotReadableError":
      case "AbortError":
        return "The camera is in use by another app. Close it and try again.";
      default:
        return "Could not start the camera.";
    }
  }

  async function requestWakeLock() {
    try {
      if ("wakeLock" in navigator) wakeLock = await navigator.wakeLock.request("screen");
    } catch (_) { /* optional feature */ }
  }

  function releaseWakeLock() {
    if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; }
  }

  async function start() {
    if (running) return;

    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus("Camera unavailable", "danger",
        "The camera needs a secure (https) page or localhost, and a modern browser.");
      return;
    }

    el.startBtn.disabled = true;
    setStatus("Starting", "idle", "Waiting for camera permission…");

    // Switch the alarm sound on while we still have the user's click.
    Sound.unlock();

    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
    } catch (err) {
      setStatus("Camera unavailable", "danger", cameraErrorMessage(err));
      el.startBtn.disabled = false;
      return;
    }

    el.video.srcObject = stream;
    try { await el.video.play(); } catch (_) { /* autoplay attribute covers it */ }

    await new Promise((resolve) => {
      if (el.video.videoWidth) return resolve();
      el.video.addEventListener("loadedmetadata", resolve, { once: true });
    });

    el.stage.style.setProperty("--ar", el.video.videoWidth + " / " + el.video.videoHeight);
    el.stage.dataset.state = "on";

    setStatus("Connecting", "idle", "Connecting to the analysis server…");

    try {
      await createSession();
    } catch (err) {
      stopCamera();
      el.stage.dataset.state = "off";
      const busy = err instanceof ApiError && err.status === 503;
      setStatus("Server unavailable", "danger",
        busy ? "The server is busy. Try again in a moment."
             : "Could not reach the analysis server. If it was idle, it may need a minute to wake up. Try again.");
      setConnection("error", busy ? "busy" : "not reachable");
      el.startBtn.disabled = false;
      return;
    }

    running = true;
    failures = 0;
    el.stopBtn.disabled = false;
    setConnection("ok", "connected");
    setStatus("Monitoring", "idle", "Looking for your face…");
    requestWakeLock();
    tick();
  }

  function stopCamera() {
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      stream = null;
    }
    el.video.srcObject = null;
  }

  function stop() {
    const id = sessionId;

    running = false;
    clearTimeout(loopTimer);
    loopTimer = null;
    if (inFlight) inFlight.abort();

    Sound.stop();
    stopCamera();
    releaseWakeLock();

    if (id) {
      fetch(API + "/api/session/" + encodeURIComponent(id), { method: "DELETE", keepalive: true })
        .catch(() => {});
    }
    sessionId = null;

    el.stage.dataset.state = "off";
    el.stage.classList.remove("alert");
    el.banner.hidden = true;
    el.lowLight.hidden = true;
    clearOverlay();
    clearLamps();
    renderEvents([]);

    setStatus("Camera off", "idle", "Start the camera to begin monitoring.");
    setConnection("idle", "not connected");
    el.startBtn.disabled = false;
    el.stopBtn.disabled = true;
  }

  // ------------------------------------------------------------
  // Events
  // ------------------------------------------------------------

  el.startBtn.addEventListener("click", start);
  el.stopBtn.addEventListener("click", stop);
  el.testBtn.addEventListener("click", () => Sound.test());

  el.volume.addEventListener("input", () => {
    Sound.setVolume(Number(el.volume.value) / 100);
  });

  el.muteBtn.addEventListener("click", () => {
    const muted = Sound.toggleMute();
    el.muteBtn.setAttribute("aria-pressed", String(muted));
    el.muteBtn.textContent = muted ? "Unmute" : "Mute";
  });

  // Browsers drop the screen wake lock when the tab is hidden.
  document.addEventListener("visibilitychange", () => {
    if (running && document.visibilityState === "visible") requestWakeLock();
  });

  // Tell the server to forget this session if the page is closed.
  window.addEventListener("pagehide", () => {
    if (sessionId && navigator.sendBeacon) {
      navigator.sendBeacon(API + "/api/session/" + encodeURIComponent(sessionId) + "/stop");
    }
  });

  Sound.setVolume(Number(el.volume.value) / 100);
})();
