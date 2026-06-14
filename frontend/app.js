/* SwiftRoute dashboard — talks only to the FastAPI /api endpoints. */
const POLL_MS = 1500;
let currentMode = "swiftroute";

/* ----------------------------- Map setup ----------------------------- */
const map = L.map("map", { preferCanvas: true, zoomControl: true })
  .setView([28.6314, 77.2194], 14);
L.tileLayer(
  "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png",
  { attribution: "© OpenStreetMap © CARTO", subdomains: "abcd", maxZoom: 20 }
).addTo(map);

const roadRenderer = L.canvas({ padding: 0.3 });
const vehRenderer = L.canvas({ padding: 0.3 });

const layers = {
  cong: L.layerGroup().addTo(map),    // base roads (recolored)
  veh: L.layerGroup().addTo(map),
  sig: L.layerGroup().addTo(map),
  pred: L.layerGroup().addTo(map),
};

const edgeLayer = {};          // edgeId -> L.polyline
let prevActive = new Set();
let prevBottlenecks = new Set();
const tlsMarkers = {};         // tlsId -> L.circleMarker

const BASE_STYLE = { color: "#2c3a55", weight: 1, opacity: 0.55 };

function congColor(score) {
  if (score < 0.30) return "#19e68c";
  if (score < 0.55) return "#ffe14d";
  if (score < 0.78) return "#ff8c2b";
  return "#ff3b4e";
}

/* --------------------------- Load geometry --------------------------- */
async function loadNetwork() {
  const data = await (await fetch("/api/network")).json();
  const gj = L.geoJSON(data, {
    renderer: roadRenderer,
    style: BASE_STYLE,
    onEachFeature: (f, lyr) => { edgeLayer[f.properties.id] = lyr; },
  });
  layers.cong.addLayer(gj);
  try { map.fitBounds(gj.getBounds(), { padding: [20, 20] }); } catch (e) {}
}

async function loadTLS() {
  const data = await (await fetch("/api/tls")).json();
  data.forEach((t) => {
    const m = L.circleMarker([t.lat, t.lon], {
      renderer: roadRenderer, radius: 4, color: "#0a0e18",
      weight: 1, fillColor: "#888", fillOpacity: 0.9,
    });
    tlsMarkers[t.id] = m;
    layers.sig.addLayer(m);
  });
}

/* --------------------------- Live updates ---------------------------- */
function num(id, v) { document.getElementById(id).textContent = v; }

function updateMetrics(m) {
  if (!m || !Object.keys(m).length) return;
  document.getElementById("clock").textContent = m.clock || "--:--:--";
  num("m-running", (m.running ?? 0).toLocaleString());
  document.getElementById("m-speed").innerHTML =
    `${m.avg_speed_kmh ?? 0} <small>km/h</small>`;
  document.getElementById("m-tt").innerHTML =
    `${m.avg_travel_time_min ?? 0} <small>min</small>`;
  num("m-arrived", (m.arrived ?? 0).toLocaleString());
  num("m-cong", m.congested_edges ?? 0);
  document.getElementById("m-queue").innerHTML =
    `${(m.total_halting ?? 0).toLocaleString()} <small>veh</small>`;
  num("m-reroutes", (m.reroutes ?? 0).toLocaleString());
  num("m-teleports", (m.teleports ?? 0).toLocaleString());

  const sp = document.getElementById("m-speed");
  sp.className = "value " + (m.avg_speed_kmh > 25 ? "good" : m.avg_speed_kmh > 12 ? "warn" : "bad");
  const cg = document.getElementById("m-cong");
  cg.className = "value " + (m.congested_edges < 50 ? "good" : m.congested_edges < 200 ? "warn" : "bad");
}

function updateCongestion(cong) {
  const newActive = new Set();
  for (const [eid, d] of Object.entries(cong)) {
    const lyr = edgeLayer[eid];
    if (!lyr) continue;
    const score = d.score ?? d[0] ?? 0;
    lyr.setStyle({ color: congColor(score), weight: 2 + score * 4, opacity: 0.95 });
    newActive.add(eid);
  }
  for (const eid of prevActive) {
    if (!newActive.has(eid) && edgeLayer[eid] && !prevBottlenecks.has(eid))
      edgeLayer[eid].setStyle(BASE_STYLE);
  }
  prevActive = newActive;
}

function updateVehicles(list) {
  layers.veh.clearLayers();
  if (!document.getElementById("ly-veh").checked) return;
  const colors = ["#ff3b4e", "#ff8c2b", "#ffe14d", "#19e68c"];
  for (const [lon, lat, lvl] of list) {
    L.circleMarker([lat, lon], {
      renderer: vehRenderer, radius: 2.2, stroke: false,
      fillColor: colors[lvl] || "#9fb", fillOpacity: 0.85,
    }).addTo(layers.veh);
  }
}

function updateSignals(sigs) {
  num("sig-count", sigs.length);
  let anomalies = 0;
  sigs.forEach((s) => {
    const m = tlsMarkers[s.id];
    if (!m) return;
    const st = (s.state || "").toLowerCase();
    let col = "#888";
    if (st.includes("g")) col = "#19e68c";
    else if (st.includes("y")) col = "#ffe14d";
    else if (st.includes("r")) col = "#ff3b4e";
    const anomaly = s.anomaly;
    if (anomaly) anomalies++;
    m.setStyle({
      fillColor: col,
      radius: anomaly ? 7 : 4,
      color: anomaly ? "#ff3b4e" : "#0a0e18",
      weight: anomaly ? 2 : 1,
    });
  });
  // sidebar list: busiest junctions first
  const top = [...sigs].sort((a, b) => b.queue - a.queue).slice(0, 12);
  const el = document.getElementById("signals");
  if (!top.length) { el.innerHTML = '<div class="empty">Waiting for data…</div>'; return; }
  el.innerHTML = top.map((s) => {
    const st = (s.state || "").toLowerCase();
    const col = st.includes("g") ? "#19e68c" : st.includes("y") ? "#ffe14d" : "#ff3b4e";
    return `<div class="row">
      <span style="width:9px;height:9px;border-radius:50%;background:${col}"></span>
      <span class="edge">J-${s.id.slice(-6)}</span>
      <span class="bar"><div style="width:${Math.min(100, s.queue * 4)}%"></div></span>
      <span class="num">${s.queue}</span>
      ${s.anomaly ? '<span class="pill" style="color:var(--red);border-color:var(--red)">!</span>' : ""}
    </div>`;
  }).join("");
}

function updatePredictions(pred) {
  const pill = document.getElementById("ai-pill");
  const mdl = pred.model || {};
  pill.textContent = "AI: " + (mdl.ready ? "live" : mdl.enabled ? "warming" : "off");
  pill.className = "pill" + (mdl.ready ? " on" : "");

  const bn = pred.bottlenecks || [];
  // highlight on map
  const newBn = new Set();
  bn.forEach((b) => {
    const lyr = edgeLayer[b.edge];
    if (lyr && document.getElementById("ly-pred").checked) {
      lyr.setStyle({ color: "#d24bff", weight: 5, opacity: 1, dashArray: "4 4" });
      newBn.add(b.edge);
    }
  });
  for (const eid of prevBottlenecks) {
    if (!newBn.has(eid) && edgeLayer[eid]) {
      edgeLayer[eid].setStyle(prevActive.has(eid) ? { color: "#ff8c2b", weight: 3, dashArray: null } : BASE_STYLE);
    }
  }
  prevBottlenecks = newBn;

  const el = document.getElementById("bottlenecks");
  if (!bn.length) { el.innerHTML = '<div class="empty">No bottlenecks predicted.</div>'; return; }
  el.innerHTML = bn.slice(0, 10).map((b) => `
    <div class="row">
      <span class="edge">${b.edge.slice(0, 14)}</span>
      <span class="bar"><div style="width:${Math.min(100, b.ratio * 60)}%"></div></span>
      <span class="num">${b.ratio}×</span>
    </div>`).join("");
}

/* ----------------------------- Charts -------------------------------- */
const charts = {};
function mkChart(id, color) {
  return new Chart(document.getElementById(id), {
    type: "line",
    data: { labels: [], datasets: [{ data: [], borderColor: color, backgroundColor: color + "22", borderWidth: 2, fill: true, tension: 0.35, pointRadius: 0 }] },
    options: {
      animation: false, responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { display: false },
        y: { beginAtZero: true, grid: { color: "#1c2740" }, ticks: { color: "#8a96a8", maxTicksLimit: 4 } },
      },
    },
  });
}
function initCharts() {
  charts.speed = mkChart("ch-speed", "#00d2ff");
  charts.queue = mkChart("ch-queue", "#ff8c2b");
  charts.cong = mkChart("ch-cong", "#ff3b4e");
  charts.tp = mkChart("ch-tp", "#19e68c");
}
function updateCharts(history) {
  if (!history || !history.length) return;
  const h = history.slice(-120);
  const labels = h.map((p) => p.clock);
  const set = (c, key) => { c.data.labels = labels; c.data.datasets[0].data = h.map((p) => p[key]); c.update(); };
  set(charts.speed, "avg_speed");
  set(charts.queue, "halting");
  set(charts.cong, "congested");
  set(charts.tp, "throughput");
}

/* --------------------------- Status / poll --------------------------- */
function updateStatus(status) {
  const dot = document.getElementById("statusDot");
  const phase = (status.phase || "").toLowerCase();
  dot.className = "status-dot " + (status.running && phase === "running" ? "running"
    : phase === "paused" ? "paused" : phase.startsWith("error") ? "error" : "");
  if (status.mode && status.mode !== currentMode) reflectMode(status.mode);
  const btn = document.getElementById("pauseBtn");
  btn.textContent = phase === "paused" ? "▶ Resume" : "⏸ Pause";
}

let polling = false;
async function poll() {
  if (polling) return;
  polling = true;
  try {
    const s = await (await fetch("/api/snapshot")).json();
    updateStatus(s.status || {});
    updateMetrics(s.metrics);
    if (document.getElementById("ly-cong").checked) updateCongestion(s.congestion || {});
    updateVehicles(s.vehicles || []);
    updateSignals(s.signals || []);
    updatePredictions(s.predictions || {});
    updateCharts(s.history || []);
  } catch (e) { /* backend not ready yet */ }
  polling = false;
}

/* ----------------------------- Controls ------------------------------ */
async function control(body) {
  return (await fetch("/api/control", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })).json();
}
function reflectMode(mode) {
  currentMode = mode;
  document.getElementById("mode-swift").classList.toggle("active", mode === "swiftroute");
  document.getElementById("mode-baseline").classList.toggle("active", mode === "baseline");
}
async function setMode(mode) {
  reflectMode(mode);
  const speed = document.getElementById("speed").value;
  await control({ action: "start", mode, speed: Number(speed) });
}
async function togglePause() {
  const txt = document.getElementById("pauseBtn").textContent;
  await control({ action: txt.includes("Resume") ? "resume" : "pause" });
}
function setSpeed(v) {
  document.getElementById("speedVal").textContent = v + "×";
  control({ action: "set_speed", speed: Number(v) });
}
function triggerIncident() { control({ action: "incident", duration: 240 }); }

function toggleLayer(name) {
  const on = document.getElementById("ly-" + name).checked;
  if (name === "cong") {
    if (on) map.addLayer(layers.cong); else map.removeLayer(layers.cong);
  } else {
    if (on) map.addLayer(layers[name]); else map.removeLayer(layers[name]);
  }
}

/* --------------------------- Comparison ------------------------------ */
async function loadComparison() {
  const data = await (await fetch("/api/comparison")).json();
  const el = document.getElementById("compare");
  if (!data || !data.rows) {
    el.innerHTML = '<div class="empty">Run <code>python run_comparison.py</code> to populate the A/B results.</div>';
    return;
  }
  const rows = data.rows.map((r) => {
    const cls = r.improvement_pct > 0 ? "up" : r.improvement_pct < 0 ? "down" : "";
    const arrow = r.improvement_pct > 0 ? "▲" : r.improvement_pct < 0 ? "▼" : "·";
    const u = r.unit ? " " + r.unit : "";
    return `<tr>
      <td>${r.label}</td>
      <td class="bcol">${r.baseline}${u}</td>
      <td class="scol">${r.swiftroute}${u}</td>
      <td class="imp ${cls}">${arrow} ${r.improvement_pct}%</td>
    </tr>`;
  }).join("");
  el.innerHTML = `<table>
    <thead><tr><th>Metric</th><th>Baseline</th><th>SwiftRoute</th><th>Improvement</th></tr></thead>
    <tbody>${rows}</tbody></table>
    <div style="color:var(--muted);font-size:12px;margin-top:10px">
      ${data.vehicles?.toLocaleString()} vehicles · ${data.reroutes?.toLocaleString()} predictive reroutes</div>`;
}

/* ------------------------------ Boot --------------------------------- */
(async function boot() {
  initCharts();
  await loadNetwork();
  await loadTLS();
  loadComparison();
  poll();
  setInterval(poll, POLL_MS);
})();
