const $ = (id) => document.getElementById(id);

const msg = $("msg");
const badgeSync = $("badge-sync");
const badgeRec = $("badge-rec");
const badgeExp = $("badge-exp");
const recordingIndicator = $("recording-indicator");
const recordingTime = $("recording-time");
const recordingSession = $("recording-session");
const img0 = $("img0");
const img1 = $("img1");
const fps0 = $("fps0");
const fps1 = $("fps1");
const btnRecStart = $("btn-rec-start");
const btnRecStop = $("btn-rec-stop");
let recordingStartedAt = null;
let recordingSessionName = "";

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const detail = data.detail || data.message || res.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

function setMsg(text, isError = false) {
  msg.textContent = text;
  msg.style.color = isError ? "#b42318" : "";
}

function formatElapsed(totalSeconds) {
  const sec = Math.max(0, Math.floor(totalSeconds));
  const hours = String(Math.floor(sec / 3600)).padStart(2, "0");
  const minutes = String(Math.floor((sec % 3600) / 60)).padStart(2, "0");
  const seconds = String(sec % 60).padStart(2, "0");
  return `${hours}:${minutes}:${seconds}`;
}

function updateRecordingTimer() {
  if (recordingStartedAt === null) return;
  recordingTime.textContent = formatElapsed((Date.now() - recordingStartedAt) / 1000);
}

function setRecordingState(active, detail = {}) {
  const wasActive = !recordingIndicator.hidden;
  if (active) {
    const elapsed = Number(detail.elapsed_sec);
    if (!wasActive || recordingStartedAt === null) {
      recordingStartedAt = Date.now() - (Number.isFinite(elapsed) ? elapsed * 1000 : 0);
    }
    if (detail.session) recordingSessionName = detail.session;
    recordingIndicator.hidden = false;
    recordingSession.textContent = recordingSessionName ? `# ${recordingSessionName}` : "";
    badgeRec.textContent = "录像 · 正在录像";
    badgeRec.classList.add("rec");
  } else {
    recordingIndicator.hidden = true;
    recordingStartedAt = null;
    recordingSessionName = "";
    recordingTime.textContent = "00:00:00";
    recordingSession.textContent = "";
    badgeRec.textContent = "录像 · 停止";
    badgeRec.classList.remove("rec");
  }
  btnRecStart.disabled = active;
  btnRecStop.disabled = !active;
  updateRecordingTimer();
}

function applyStatus(st) {
  const syncOn = !!st.sync_enabled && !!st.running;
  badgeSync.textContent = `帧同步 · ${syncOn ? (st.sync_mode || "on").toUpperCase() : "关闭"}`;
  badgeSync.classList.toggle("on", syncOn);

  setRecordingState(!!st.recording, st.recording_detail || {});

  const exp = st.exposure_us ?? st.exposure_advice?.recommended_us;
  badgeExp.textContent = `曝光 · ${exp ?? "—"} μs`;

  const cams = st.cameras || [];
  fps0.textContent = `实时 ${Number(cams[0]?.fps_measured || 0).toFixed(2)} FPS`;
  fps1.textContent = `实时 ${Number(cams[1]?.fps_measured || 0).toFixed(2)} FPS`;

  if (st.message) setMsg(st.message);
}

async function refreshStatus() {
  try {
    const st = await api("/api/status");
    applyStatus(st);
  } catch (e) {
    setMsg(e.message, true);
  }
}

$("btn-start").onclick = async () => {
  setMsg("正在启动相机并开启帧同步…");
  try {
    const st = await api("/api/cameras/start", { method: "POST" });
    applyStatus(st);
    setMsg(st.message || "相机已启动，帧同步运行中");
  } catch (e) {
    setMsg(e.message, true);
  }
};

$("btn-stop").onclick = async () => {
  try {
    const st = await api("/api/cameras/stop", { method: "POST" });
    applyStatus(st);
    setMsg("相机已停止");
  } catch (e) {
    setMsg(e.message, true);
  }
};

btnRecStart.onclick = async () => {
  btnRecStart.disabled = true;
  try {
    const r = await api("/api/record/start", { method: "POST" });
    recordingSessionName = r.session || "";
    setRecordingState(true, { session: recordingSessionName });
    setMsg(`录像开始：${r.session || ""}`);
    await refreshStatus();
  } catch (e) {
    btnRecStart.disabled = false;
    setMsg(e.message, true);
  }
};

btnRecStop.onclick = async () => {
  btnRecStop.disabled = true;
  try {
    const r = await api("/api/record/stop", { method: "POST" });
    setRecordingState(false);
    setMsg(`录像已停止：${r.session || ""}`);
    await refreshStatus();
    await loadSessions();
  } catch (e) {
    btnRecStop.disabled = false;
    setMsg(e.message, true);
  }
};

function connectPreview() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/preview`);
  ws.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data);
      const frames = data.frames || {};
      if (frames.cam0) img0.src = `data:image/jpeg;base64,${frames.cam0}`;
      if (frames.cam1) img1.src = `data:image/jpeg;base64,${frames.cam1}`;
      if (data.status) {
        setRecordingState(!!data.status.recording);
        badgeSync.classList.toggle("on", !!data.status.sync_enabled && !!data.status.running);
      }
    } catch {
      /* ignore */
    }
  };
  ws.onclose = () => setTimeout(connectPreview, 1500);
}

async function loadSessions() {
  const list = $("session-list");
  list.innerHTML = "";
  try {
    const items = await api("/api/recordings");
    if (!items.length) {
      list.innerHTML = `<li>暂无录像</li>`;
      return;
    }
    for (const item of items) {
      const li = document.createElement("li");
      li.textContent = item.session;
      li.onclick = () => {
        [...list.children].forEach((x) => x.classList.remove("active"));
        li.classList.add("active");
        playSession(item);
      };
      list.appendChild(li);
    }
  } catch (e) {
    setMsg(e.message, true);
  }
}

function playSession(item) {
  const files = item.files || [];
  const pickVideo = (name, fallback) =>
    files.find((f) => f === `${name}.mp4`) ||
    files.find((f) => f.startsWith(name)) ||
    fallback;
  const cam0 = pickVideo("cam0", files[0]);
  const cam1 = pickVideo("cam1", files[1]);
  const base = `/api/recordings/${encodeURIComponent(item.session)}`;
  $("player0").src = cam0 ? `${base}/${encodeURIComponent(cam0)}` : "";
  $("player1").src = cam1 ? `${base}/${encodeURIComponent(cam1)}` : "";
  if (cam0) $("player0").play().catch(() => {});
  if (cam1) $("player1").play().catch(() => {});
}

$("btn-refresh").onclick = () => loadSessions();

(async function init() {
  try {
    const advice = await api("/api/exposure_advice");
    badgeExp.textContent = `曝光 · ${advice.recommended_us} μs（推荐）`;
  } catch {
    /* ignore */
  }
  await refreshStatus();
  await loadSessions();
  connectPreview();
  setInterval(refreshStatus, 2000);
  setInterval(updateRecordingTimer, 250);
})();
