// Smart Home Digital Twin Frontend Client
const isLocalFile = window.location.protocol === "file:" || !window.location.hostname;
const host = isLocalFile ? "localhost" : window.location.hostname;
// Backend twin service runs on port 8000
const backendPort = (window.location.port === "8080" || isLocalFile) ? "8000" : (window.location.port || "8000");

const TWIN_API_BASE = `http://${host}:${backendPort}`;
const WS_URL = `ws://${host}:${backendPort}/ws`;

let socket = null;
let currentState = null;
let energyHistory = []; // { ts, actual, forecast, isAlert }

// Elements
const connPill = document.getElementById("conn-pill");
const connText = document.getElementById("conn-text");
const twinTimeEl = document.getElementById("twin-time");
const replaySpeedEl = document.getElementById("replay-speed");
const houseStateText = document.getElementById("house-state-text");
const houseStatePill = document.getElementById("house-state-pill");

// Outside Strip
const outsideNorthVal = document.getElementById("outside-north-val");
const outsideSuspectBadge = document.getElementById("outside-suspect-badge");
const weatherTempVal = document.getElementById("weather-temp-val");
const weatherPressVal = document.getElementById("weather-press-val");
const weatherRhVal = document.getElementById("weather-rh-val");
const weatherWindVal = document.getElementById("weather-wind-val");

// Energy
const applianceWhEl = document.getElementById("appliance-wh");
const forecastWhEl = document.getElementById("forecast-wh");
const lightsWhEl = document.getElementById("lights-wh");
const energyCanvas = document.getElementById("energyChart");

// ML
const mlVersionEl = document.getElementById("ml-version");
const mlDriftStateEl = document.getElementById("ml-drift-state");
const mlRollingMaeEl = document.getElementById("ml-rolling-mae");
const mlBaselineMaeEl = document.getElementById("ml-baseline-mae");
const mlLastRetrainEl = document.getElementById("ml-last-retrain");

// Event Feed
const eventFeedList = document.getElementById("event-feed-list");

// Modal
const roomModal = document.getElementById("room-modal");
const modalTitle = document.getElementById("modal-room-title");
const modalBadges = document.getElementById("modal-room-badges");
const modalClose = document.getElementById("modal-close");
const modalTempCanvas = document.getElementById("modalTempChart");
const modalHumidityCanvas = document.getElementById("modalHumidityChart");

// ===================== Floor plan =====================
// >= 900 px: isometric, both floors (exploded).  600-899 px: isometric, one floor at a time.
// < 600 px: the flat plan (floorplan-flat.svg, same ids).

const MONITORED_ROOMS = ["kitchen", "living_room", "laundry", "office", "bathroom", "ironing_room", "teen_room", "parents_room"];
const HOUSE = { lat: 50.52, lon: 3.73 };   // Stambruges, Belgium
// Screen bearing of plan-north, clockwise from plan-up. Derived from the façade: the terrace side
// (plan +x, screen bearing 90) faces compass 190 (10 deg SW of south), so north = 90 - 190 = -100 = 260.
const PLAN_NORTH_DEG = 260;
const LIGHTS_FULL_WH = 70;    // house-total lighting sub-meter, roughly 0-70 Wh
const SHADOW_WIDTH_CAP = 1.5; // shadow length <= 1.5 x the floor's footprint width (low winter sun)
const HUMIDITY_DOMAIN = [20, 80];               // %RH, fixed so the scale means the same thing all day
const COMFORT_BANDS = { low: 18, high: 24 };    // twin/app/rules/thresholds.yaml
const LAYERS = ["comfort", "temperature", "humidity", "energy"];
const DEG = Math.PI / 180;

const TINT_COLOR = "#ff9e50";   // ~2400 K
const TINT_MAX = 0.16;
const GLOW_COLOR = "#ffc46b";
const VOLUME_ALPHA = 0.45;      // matches .room-volume fill-opacity in style.css
const TEMP_STOPS = ["#5b9bd5", "#f4f1ea", "#e8a33a"];   // blue -> neutral -> amber (safe for deuteranopia)
const HUM_STOPS = ["#eef6f3", "#0f766e"];               // pale -> saturated teal

// Only a room that is NOT comfortable gets a tinted fill; comfortable rooms stay neutral,
// keeping the green on the badge text alone.
const colorMap = {
  cold: { bg: "#e0f2fe", stroke: "#0284c7", text: "COLD" },
  comfortable: { bg: "#ffffff", stroke: "#cbd5e1", text: "COMFORT", badge: "#15803d" },
  warm: { bg: "#fef3c7", stroke: "#d97706", text: "WARM" },
  unknown: { bg: "#f1f5f9", stroke: "#94a3b8", text: "NORMAL" }
};

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

const fp = {
  container: document.getElementById("floorplan-container"),
  svg: null,
  iso: false,
  meta: null,
  loadingKind: null,
  floorChoice: "ground",   // Ground at every width so the card fits one screen; Both is opt-in
  layer: "comfort",
  sun: null,         // sun as currently drawn {az, el}, eased toward sunTarget
  sunTarget: null,
  sunAnim: 0,
  legendHtml: ""
};

function planKind() {
  return window.innerWidth < 600 ? "flat" : "iso";
}

// The Both view needs >= 900 px; below that the floor control is mandatory
function effectiveFloor() {
  return window.innerWidth < 900 && fp.floorChoice === "both" ? "ground" : fp.floorChoice;
}

function setContainerClass() {
  const want = planKind() === "flat" ? "fp-flat" : `fp-${effectiveFloor()}`;
  ["fp-flat", "fp-both", "fp-ground", "fp-upper"].forEach(c => fp.container.classList.toggle(c, c === want));
}

function syncControls() {
  const flat = planKind() === "flat";
  const single = window.innerWidth < 900;
  const floorCtl = document.getElementById("fp-floor-control");
  const floorSelect = document.getElementById("fp-floor-select");
  if (floorCtl && floorSelect) {
    floorCtl.hidden = flat;
    const both = floorSelect.querySelector('option[value="both"]');
    both.disabled = single;   // Both needs >= 900 px (spec section 2)
    both.textContent = single ? "Both (needs a wider screen)" : "Both";
    floorSelect.value = effectiveFloor();
  }
  document.querySelectorAll('input[name="fp-layer"]').forEach(input => { input.checked = input.value === fp.layer; });
}

// Initialize Floor Plan SVG
async function loadFloorplan() {
  const kind = planKind();
  fp.loadingKind = kind;
  setContainerClass();
  syncControls();
  try {
    const resp = await fetch(kind === "flat" ? "floorplan-flat.svg" : "floorplan.svg");
    const svgText = await resp.text();
    if (fp.loadingKind !== kind) return;   // a resize asked for the other plan meanwhile
    fp.loadingKind = null;
    fp.container.innerHTML = svgText;
    fp.svg = fp.container.querySelector("svg");
    fp.iso = !!fp.svg && fp.svg.classList.contains("fp-iso-svg");
    const metaEl = fp.svg && fp.svg.querySelector("#fp-meta");
    fp.meta = metaEl ? JSON.parse(metaEl.textContent) : null;
    fp.sun = null;
    fp.sunTarget = null;
    if (fp.iso) drawCompassNeedle();
    attachRoomClickListeners();
    applyFloorMode();
    if (currentState) updateFloorplan(currentState);
  } catch (err) {
    console.error("Failed to load floor plan", err);
  }
}

function roomName(rid, el) {
  if (el.dataset && el.dataset.name) return el.dataset.name;
  const titleEl = roomTitleEl(rid);
  return titleEl ? titleEl.textContent : rid.replace(/_/g, " ");
}

// Iso plan keeps labels in a top layer (#label-{id}); the flat plan keeps them inside the room group
function roomTitleEl(rid) {
  return document.querySelector(`#label-${rid} .room-title`) || document.querySelector(`#room-${rid} .room-title`);
}

function attachRoomClickListeners() {
  MONITORED_ROOMS.forEach(rid => {
    const el = document.getElementById(`room-${rid}`);
    if (el) {
      el.setAttribute("tabindex", "0");
      el.setAttribute("role", "button");
      el.setAttribute("aria-label", `${roomName(rid, el)}: open 24-hour history`);
      el.addEventListener("click", () => openRoomModal(rid));
      el.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openRoomModal(rid);
        }
      });
    }
  });
}

function applyFloorMode() {
  setContainerClass();
  syncControls();
  if (!fp.svg || !fp.iso || !fp.meta) return;
  const mode = effectiveFloor();
  ["ground", "upper"].forEach(f => {
    const show = mode === "both" || mode === f;
    fp.svg.querySelectorAll(`.floor[data-floor="${f}"], .label-floor[data-floor="${f}"], .sun-shadow[data-floor="${f}"], .floor-plane[data-floor="${f}"]`)
      .forEach(el => { el.style.display = show ? "" : "none"; });
  });
  fp.svg.setAttribute("viewBox", fp.meta.viewBox[mode].join(" "));
  if (fp.sun) drawSun(fp.sun);
}

document.getElementById("fp-floor-select").addEventListener("change", (e) => {
  fp.floorChoice = e.target.value;
  applyFloorMode();
  if (currentState) updateFloorplan(currentState);   // refit labels that were hidden
});

document.querySelectorAll('input[name="fp-layer"]').forEach(input => {
  input.addEventListener("change", () => {
    if (!input.checked) return;
    fp.layer = input.value;
    if (currentState) updateFloorplan(currentState);
  });
});

// ---------- colour maths ----------
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

function hexToRgb(hex) {
  let h = hex.replace("#", "");
  if (h.length === 3) h = h.split("").map(c => c + c).join("");
  const n = parseInt(h, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function rgbToHex(rgb) {
  return "#" + rgb.map(v => Math.round(clamp(v, 0, 255)).toString(16).padStart(2, "0")).join("");
}

function rgbToHsl([r, g, b]) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  const l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h;
  if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  return [h / 6, s, l];
}

function hslToRgb(h, s, l) {
  if (s === 0) return [l * 255, l * 255, l * 255];
  const hue = (p, q, t) => {
    if (t < 0) t += 1;
    if (t > 1) t -= 1;
    if (t < 1 / 6) return p + (q - p) * 6 * t;
    if (t < 1 / 2) return q;
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
    return p;
  };
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  return [hue(p, q, h + 1 / 3) * 255, hue(p, q, h) * 255, hue(p, q, h - 1 / 3) * 255];
}

const toLinear = v => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
const fromLinear = v => 255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055);

function relLuminance(hex) {
  const [r, g, b] = hexToRgb(hex).map(toLinear);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(a, b) {
  const la = relLuminance(a), lb = relLuminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

// Darken (light background) or lighten (dark background) fg until it reaches the target ratio
function ensureContrast(fg, bg, target = 4.6) {
  if (contrastRatio(fg, bg) >= target) return fg;
  const [h, s, l] = rgbToHsl(hexToRgb(fg));
  const darker = relLuminance(bg) > 0.18;
  for (let i = 1; i <= 24; i++) {
    const nl = darker ? l * (1 - i / 24) : l + (1 - l) * (i / 24);
    const c = rgbToHex(hslToRgb(h, s, nl));
    if (contrastRatio(c, bg) >= target) return c;
  }
  return contrastRatio("#000000", bg) >= contrastRatio("#ffffff", bg) ? "#000000" : "#ffffff";
}

function shadeHex(hex, factor) {
  const [h, s, l] = rgbToHsl(hexToRgb(hex));
  return rgbToHex(hslToRgb(h, s, clamp(l * factor, 0, 1)));
}

// Alpha-composite `top` at opacity a over `base` (what the eye sees through a translucent overlay)
function composite(base, top, a) {
  if (!a) return base;
  const b = hexToRgb(base), t = hexToRgb(top);
  return rgbToHex(b.map((v, i) => v * (1 - a) + t[i] * a));
}

function toOklab(hex) {
  const [r, g, b] = hexToRgb(hex).map(toLinear);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}

function fromOklab([L, A, B]) {
  const l = Math.pow(L + 0.3963377774 * A + 0.2158037573 * B, 3);
  const m = Math.pow(L - 0.1055613458 * A - 0.0638541728 * B, 3);
  const s = Math.pow(L - 0.0894841775 * A - 1.291485548 * B, 3);
  return rgbToHex([
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s
  ].map(fromLinear));
}

function mixOklab(a, b, t) {
  const pa = toOklab(a), pb = toOklab(b);
  return fromOklab(pa.map((v, i) => v + (pb[i] - v) * t));
}

function rampColor(stops, t) {
  t = clamp(t, 0, 1);
  const seg = (stops.length - 1) * t;
  const i = Math.min(stops.length - 2, Math.floor(seg));
  return mixOklab(stops[i], stops[i + 1], seg - i);
}

// Night palette: desaturated, dark and slightly cool, keeping each colour's hue so states stay distinct
function nightFill(hex) {
  const [h, s, l] = rgbToHsl(hexToRgb(hex));
  return composite(rgbToHex(hslToRgb(h, s * 0.5, 0.12 + l * 0.16)), "#1e293b", 0.25);
}

function nightStroke(hex) {
  const [h, s] = rgbToHsl(hexToRgb(hex));
  return rgbToHex(hslToRgb(h, s * 0.6, 0.55));
}

// ---------- projection + solar geometry ----------
function project(x, y, z = 0) {
  const k = fp.meta ? fp.meta.projection.k : 0.866;
  return [(x - y) * k, (x + y) * 0.5 - z];
}

function polyPoints(planPts, z) {
  return planPts.map(([x, y]) => project(x, y, z).map(v => v.toFixed(1)).join(",")).join(" ");
}

// Unit vector in plan space for a compass bearing (deg clockwise from true north)
function planDir(bearing) {
  const b = (bearing + PLAN_NORTH_DEG) * DEG;
  return [Math.sin(b), -Math.cos(b)];
}

function drawCompassNeedle() {
  const c = fp.meta.compass;
  const needle = fp.svg.querySelector(".compass-needle");
  const nText = fp.svg.querySelector(".compass-n");
  const [nx, ny] = planDir(0);
  if (needle) {
    needle.setAttribute("points", polyPoints([
      [c.x + nx * c.r * 1.25, c.y + ny * c.r * 1.25],
      [c.x - ny * 16, c.y + nx * 16],
      [c.x, c.y],
      [c.x + ny * 16, c.y - nx * 16]
    ], 0));
  }
  if (nText) {
    const [tx, ty] = project(c.x + nx * c.r * 1.6, c.y + ny * c.r * 1.6, 0);
    nText.setAttribute("x", tx.toFixed(1));
    nText.setAttribute("y", (ty + 7).toFixed(1));
  }
}

// The dataset clock is Belgian civil time: CET (UTC+1), CEST (UTC+2) from the last Sunday of March
// to the last Sunday of October, switching at 01:00 UTC. Strings with an explicit offset are honoured.
function lastSundayUtc(year, monthIndex) {
  const d = new Date(Date.UTC(year, monthIndex + 1, 0));
  d.setUTCDate(d.getUTCDate() - d.getUTCDay());
  return d.getTime() + 3600e3;
}

function twinInstant(s) {
  if (!s) return null;
  if (/T.*([zZ]|[+-]\d\d:?\d\d)$/.test(s)) {
    const d = new Date(s);
    return isNaN(d) ? null : d;
  }
  const m = s.match(/^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d))?/);
  if (!m) return null;
  const [Y, Mo, D, h, mi, se] = m.slice(1).map(v => Number(v || 0));
  const wall = Date.UTC(Y, Mo - 1, D, h, mi, se);
  const cestUtc = wall - 2 * 3600e3;
  const dst = cestUtc >= lastSundayUtc(Y, 2) && cestUtc < lastSundayUtc(Y, 9);
  return new Date(wall - (dst ? 2 : 1) * 3600e3);
}

// NOAA general solar position (fractional year -> equation of time -> declination -> hour angle)
function solarPosition(date, lat, lon) {
  const y = date.getUTCFullYear();
  const leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
  const doy = Math.floor((date.getTime() - Date.UTC(y, 0, 1)) / 864e5) + 1;
  const hour = date.getUTCHours() + date.getUTCMinutes() / 60 + date.getUTCSeconds() / 3600;
  const g = (2 * Math.PI / (leap ? 366 : 365)) * (doy - 1 + (hour - 12) / 24);
  const eqTime = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g)
    - 0.014615 * Math.cos(2 * g) - 0.040849 * Math.sin(2 * g));
  const decl = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g)
    + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
  const trueSolarMin = hour * 60 + eqTime + 4 * lon;
  const ha = (trueSolarMin / 4 - 180) * DEG;
  const phi = lat * DEG;
  const cosZen = clamp(Math.sin(phi) * Math.sin(decl) + Math.cos(phi) * Math.cos(decl) * Math.cos(ha), -1, 1);
  const el = 90 - Math.acos(cosZen) / DEG;
  const az = (Math.atan2(Math.sin(ha), Math.cos(ha) * Math.sin(phi) - Math.tan(decl) * Math.cos(phi)) / DEG + 540) % 360;
  return { az, el };
}

function convexHull(points) {
  const p = points.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower = [], upper = [];
  for (const pt of p) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], pt) <= 0) lower.pop();
    lower.push(pt);
  }
  for (let i = p.length - 1; i >= 0; i--) {
    const pt = p[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], pt) <= 0) upper.pop();
    upper.push(pt);
  }
  return lower.slice(0, -1).concat(upper.slice(0, -1));
}

// Footprint bounds of one floor's masses (plan units)
function floorBounds(floor) {
  const xs = floor.masses.flatMap(([x, , w]) => [x, x + w]);
  const ys = floor.masses.flatMap(([, y, , h]) => [y, y + h]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  return { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, width: Math.max(x1 - x0, y1 - y0) };
}

// One sweep per floor slab, at `part` of the full length: every mass swept along the sun's ground-plane offset. All hulls share a
// winding, so the nonzero fill paints their union once at a single opacity. Length is capped at
// SHADOW_WIDTH_CAP x the floor's footprint width so a low sun cannot throw it across the canvas.
function shadowPath(floor, sun, part) {
  const [vx, vy] = planDir(sun.az + 180);
  const perUnit = 1 / Math.tan(Math.max(sun.el, 0.5) * DEG);
  const z = floor.base - fp.meta.projection.slabH;   // lands on the plane under the slab
  const maxLen = SHADOW_WIDTH_CAP * floorBounds(floor).width;
  return floor.masses.map(([x, y, w, h, H]) => {
    const len = Math.min(maxLen, H * perUnit) * part;
    const ox = vx * len, oy = vy * len;
    const corners = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
    const hull = convexHull(corners.concat(corners.map(([a, b]) => [a + ox, b + oy])));
    return "M" + hull.map(([a, b]) => project(a, b, z).map(v => v.toFixed(1)).join(",")).join(" L") + " Z";
  }).join(" ");
}

// Stacked sweeps of growing length: darkest where the shadow meets the wall, fading to its tip
function drawSun(sun) {
  if (!fp.svg || !fp.meta) return;
  const day = sun.el > 0;
  for (const [fid, floor] of Object.entries(fp.meta.floors)) {
    const steps = fp.svg.querySelectorAll(`#shadow-${fid} path`);
    steps.forEach((path, i) => path.setAttribute("d", day ? shadowPath(floor, sun, (i + 1) / steps.length) : ""));
  }
}

const angleDelta = (from, to) => ((to - from + 540) % 360) - 180;

// Ease the drawn sun toward the latest twin-time position; jump under reduced motion or on big leaps
function setSunTarget(sun) {
  const t = fp.sunTarget;
  if (t && fp.sun && Math.abs(angleDelta(t.az, sun.az)) < 0.01 && Math.abs(t.el - sun.el) < 0.01) return;
  fp.sunTarget = sun;
  cancelAnimationFrame(fp.sunAnim);
  const leap = fp.sun && (Math.abs(angleDelta(fp.sun.az, sun.az)) > 45 || Math.abs(fp.sun.el - sun.el) > 20);
  if (!fp.sun || leap || reducedMotion.matches) {
    fp.sun = { ...sun };
    drawSun(fp.sun);
    return;
  }
  const from = { ...fp.sun }, t0 = performance.now(), dur = 800;
  const step = (now) => {
    const k = Math.min(1, (now - t0) / dur);
    const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
    fp.sun = { az: from.az + angleDelta(from.az, sun.az) * e, el: from.el + (sun.el - from.el) * e };
    drawSun(fp.sun);
    if (k < 1) fp.sunAnim = requestAnimationFrame(step);
  };
  fp.sunAnim = requestAnimationFrame(step);
}

// ---------- Moon: position and phase (currently unused) ----------
const norm360 = a => ((a % 360) + 360) % 360;

// Low-precision lunar position (abridged Meeus / Astronomical Almanac series, ~0.3 deg), with
// topocentric parallax on altitude. Validated against the 2016 phase instants and May moonrise.
function moonPosition(date, lat, lon) {
  const d = date.getTime() / 864e5 + 2440587.5 - 2451545.0;   // days since J2000.0
  const T = d / 36525;
  const s = x => Math.sin(x * DEG), c = x => Math.cos(x * DEG);
  const L = 218.32 + 481267.881 * T + 6.29 * s(135.0 + 477198.87 * T) - 1.27 * s(259.3 - 413335.36 * T)
    + 0.66 * s(235.7 + 890534.22 * T) + 0.21 * s(269.9 + 954397.74 * T) - 0.19 * s(357.5 + 35999.05 * T)
    - 0.11 * s(186.5 + 966404.03 * T);
  const B = 5.13 * s(93.3 + 483202.02 * T) + 0.28 * s(228.2 + 960400.89 * T) - 0.28 * s(318.3 + 6003.15 * T)
    - 0.17 * s(217.6 - 407332.21 * T);
  const P = 0.9508 + 0.0518 * c(135.0 + 477198.87 * T) + 0.0095 * c(259.3 - 413335.36 * T)
    + 0.0078 * c(235.7 + 890534.22 * T) + 0.0028 * c(269.9 + 954397.74 * T);
  const eps = (23.439 - 0.0000004 * d) * DEG, l = L * DEG, b = B * DEG;
  const x = Math.cos(b) * Math.cos(l), y = Math.cos(b) * Math.sin(l), z = Math.sin(b);
  const ye = y * Math.cos(eps) - z * Math.sin(eps), ze = y * Math.sin(eps) + z * Math.cos(eps);
  const ra = Math.atan2(ye, x), dec = Math.asin(ze);
  const ha = norm360(280.46061837 + 360.98564736629 * d + lon) * DEG - ra, phi = lat * DEG;
  const alt = Math.asin(Math.sin(phi) * Math.sin(dec) + Math.cos(phi) * Math.cos(dec) * Math.cos(ha));
  const az = norm360(Math.atan2(Math.sin(ha), Math.cos(ha) * Math.sin(phi) - Math.tan(dec) * Math.cos(phi)) / DEG + 180);
  return { az, el: (alt - Math.asin(Math.sin(P * DEG) * Math.cos(alt))) / DEG, lon: norm360(L) };
}

// Illuminated fraction from the Moon-Sun elongation
function moonPhase(date, moonLon) {
  const d = date.getTime() / 864e5 + 2440587.5 - 2451545.0;
  const g = (357.529 + 0.98560028 * d) * DEG;
  const sunLon = norm360(280.459 + 0.98564736 * d + 1.915 * Math.sin(g) + 0.020 * Math.sin(2 * g));
  const elong = norm360(moonLon - sunLon);
  return { illum: (1 - Math.cos(elong * DEG)) / 2, waxing: elong < 180 };
}

// Lit part of the disc with the bright limb on +x; the group is rotated so +x faces the sun
function moonLitPath(r, k) {
  if (k < 0.01) return "";
  const rx = (r * Math.abs(1 - 2 * k)).toFixed(2);
  return `M0,${-r} A${r},${r} 0 0 1 0,${r} A${rx},${r} 0 0 ${k < 0.5 ? 0 : 1} 0,${-r} Z`;
}

function computeEnvironment(state) {
  const when = twinInstant(state.twin_time);
  const sun = when ? solarPosition(when, HOUSE.lat, HOUSE.lon) : { az: 180, el: 35 };
  const lightsWh = state.house ? state.house.lights_power_wh : null;
  const lights = lightsWh != null ? clamp(lightsWh / LIGHTS_FULL_WH, 0, 1) : 0;
  const night = sun.el <= 0;
  return {
    sun, night, lights, lightsWh, known: !!when,
    // warm below 10 deg elevation, neutral above 40 deg, linear between
    tintAlpha: night ? 0 : TINT_MAX * clamp((40 - sun.el) / 30, 0, 1),
    glowAlpha: lights * (night ? 0.32 : 0.08)
  };
}

const COMPASS_8 = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];

function applyEnvironment(env) {
  const svg = fp.svg;
  svg.classList.toggle("is-night", env.night);
  fp.container.classList.toggle("is-night", env.night);
  svg.style.setProperty("--tint-alpha", env.tintAlpha.toFixed(3));
  svg.style.setProperty("--glow-alpha", env.glowAlpha.toFixed(3));
  // Night window glow (inside each opening) scales with the house-total lighting load
  svg.style.setProperty("--win-glow", env.night ? (0.12 + 0.88 * env.lights).toFixed(3) : "0");
  setSunTarget(env.sun);
}

function updateLightingStatus(env) {
  const sunEl = document.getElementById("fp-sun-status");
  const lightsEl = document.getElementById("fp-lights-value");
  if (sunEl) {
    const { el, az } = env.sun;
    sunEl.textContent = !env.known ? "Sun position: waiting for twin time"
      : env.night ? `🌙 Night: sun ${Math.abs(el).toFixed(0)}° below the horizon`
      : `☀️ Sun ${el.toFixed(0)}° above the horizon, from the ${COMPASS_8[Math.round(az / 45) % 8]} (${az.toFixed(0)}°)`;
  }
  if (lightsEl) lightsEl.textContent = env.lightsWh != null ? `${env.lightsWh.toFixed(0)} Wh` : "-- Wh";
  const sw = document.getElementById("fp-glow-swatch");
  if (sw) sw.style.opacity = (0.15 + 0.85 * env.lights).toFixed(2);
}

// WebSocket Connection
function connectWebSocket() {
  if (!currentState) {
    connPill.className = "pill pill-connection disconnected";
    connText.innerText = "Connecting...";
  }

  socket = new WebSocket(WS_URL);

  socket.onopen = () => {
    connPill.className = "pill pill-connection connected";
    connText.innerText = "Live";
  };

  socket.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "state_snapshot" && msg.data) {
        connPill.className = "pill pill-connection connected";
        connText.innerText = "Live";
        handleStateUpdate(msg.data);
      }
    } catch (e) {
      console.warn("WS parse error:", e);
    }
  };

  socket.onclose = () => {
    // Only display disconnected if we are not actively receiving state
    if (!currentState) {
      connPill.className = "pill pill-connection disconnected";
      connText.innerText = "Disconnected";
    }
    setTimeout(connectWebSocket, 3000);
  };

  socket.onerror = () => {
    socket.close();
  };
}

// Fetch Initial State via REST (with polling fallback)
async function fetchInitialState() {
  try {
    const resp = await fetch(`${TWIN_API_BASE}/state`);
    if (resp.ok) {
      const data = await resp.json();
      connPill.className = "pill pill-connection connected";
      connText.innerText = "Live";
      handleStateUpdate(data);
    }
  } catch (e) {
    console.warn("REST state fetch waiting for twin service:", e);
    if (!currentState) {
      connPill.className = "pill pill-connection disconnected";
      connText.innerText = "Connecting...";
    }
  }
}

// Sensor health: "outside_north/humidity" -> "Outside (north) humidity"
function sensorDisplayName(sensorId) {
  const [place, quantity] = sensorId.split("/");
  let name = place.replace(/_(north|south|east|west)$/, " ($1)").replace(/_/g, " ");
  name = name.charAt(0).toUpperCase() + name.slice(1);
  return quantity ? `${name} ${quantity.replace(/_/g, " ")}` : name;
}

// state.sensors is a dict: sensor_id -> {health, last_ts, ...}
function renderSensorHealth(sensors) {
  const pill = document.getElementById("sensor-health-pill");
  const text = document.getElementById("sensor-health-text");
  const list = document.getElementById("sensor-issues");
  if (!pill || !text || !list) return;

  const issues = Object.entries(sensors)
    .filter(([, s]) => s && (s.health === "stale" || s.health === "suspect"))
    .sort(([a], [b]) => a.localeCompare(b));
  const level = issues.some(([, s]) => s.health === "stale") ? "stale" : issues.length ? "suspect" : "ok";

  pill.classList.remove("ok", "suspect", "stale");
  pill.classList.add(level);
  text.textContent = issues.length === 0 ? "SENSORS OK"
    : `${issues.length} SENSOR ${issues.length === 1 ? "ISSUE" : "ISSUES"}`;

  list.replaceChildren();
  for (const [sid, s] of issues) {
    const item = document.createElement("span");
    const dot = document.createElement("span");
    dot.className = `dot ${s.health}`;
    dot.setAttribute("aria-hidden", "true");
    dot.textContent = "●";
    const reason = s.health === "stale"
      ? `last reading ${s.last_ts ? s.last_ts.slice(11, 16) : "--:--"}`
      : "stuck at a sensor limit";
    item.append(dot, `${sensorDisplayName(sid)}: ${s.health.toUpperCase()}, ${reason}`);
    list.appendChild(item);
  }
  list.hidden = issues.length === 0;
}

// Handle State Update
function handleStateUpdate(state) {
  currentState = state;

  // Header
  if (state.twin_time) {
    const dateObj = new Date(state.twin_time);
    twinTimeEl.innerText = dateObj.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + 
      " (" + dateObj.toISOString().slice(0, 10) + ")";
  }
  if (state.replay_speed) {
    replaySpeedEl.innerText = `${state.replay_speed}x`;
  }
  if (state.house && state.house.energy_state) {
    const hState = state.house.energy_state.toUpperCase();
    houseStateText.innerText = hState;
    if (hState === "ACTIVE") {
      houseStatePill.style.background = "#f1d72f";
      houseStatePill.style.borderColor = "#f1d72f";
      houseStatePill.style.color = "#0c0d0d";
    } else if (hState === "NIGHT") {
      houseStatePill.style.background = "#4687f6";
      houseStatePill.style.borderColor = "#4687f6";
      houseStatePill.style.color = "#ffffff";
    } else {
      houseStatePill.style.background = "#f5f5f5";
      houseStatePill.style.borderColor = "#f5f5f5";
      houseStatePill.style.color = "#0c0d0d";
    }
  }

  if (state.sensors) {
    renderSensorHealth(state.sensors);
  }

  // Outside strip
  if (state.outside) {
    const t = state.outside.temperature != null ? `${state.outside.temperature.toFixed(1)} °C` : "--";
    const rh = state.outside.humidity != null ? `${state.outside.humidity.toFixed(1)} %` : "--";
    outsideNorthVal.innerText = `${t} | ${rh}`;
    // visibility, not display: the badge's space is always reserved so toggling it cannot reflow the strip
    outsideSuspectBadge.style.visibility = state.outside.humidity_suspect ? "visible" : "hidden";
  }
  if (state.weather) {
    weatherTempVal.innerText = state.weather.temperature != null ? `${state.weather.temperature.toFixed(1)} °C` : "--";
    weatherPressVal.innerText = state.weather.pressure != null ? `${state.weather.pressure.toFixed(1)} mmHg` : "--";
    weatherRhVal.innerText = state.weather.humidity != null ? `${state.weather.humidity.toFixed(1)} %` : "--";
    weatherWindVal.innerText = state.weather.windspeed != null ? `${state.weather.windspeed.toFixed(1)} m/s` : "--";
  }

  // Energy
  if (state.house) {
    const appWh = state.house.appliances_power_wh != null ? `${state.house.appliances_power_wh.toFixed(0)} Wh` : "--";
    const fcWh = state.house.forecast_next_hour_wh != null ? `${state.house.forecast_next_hour_wh.toFixed(0)} Wh` : "--";
    const ltWh = state.house.lights_power_wh != null ? `${state.house.lights_power_wh.toFixed(0)} Wh` : "--";
    applianceWhEl.innerText = appWh;
    forecastWhEl.innerText = fcWh;
    lightsWhEl.innerText = ltWh;

    // Record for Energy Chart
    if (state.house.appliances_power_wh != null && state.twin_time) {
      const isAlert = state.house.active_alerts && state.house.active_alerts.includes("high_usage");
      energyHistory.push({
        ts: state.twin_time,
        actual: state.house.appliances_power_wh,
        forecast: state.house.forecast_next_hour_wh,
        isAlert: isAlert
      });
      if (energyHistory.length > 144) energyHistory.shift(); // 24h
      renderEnergyChart();
    }
  }

  // ML Meta
  if (state.house && state.house.ml_meta) {
    const meta = state.house.ml_meta;
    mlVersionEl.innerText = `v${meta.model_version || 1} (RF-200)`;
    mlDriftStateEl.innerText = (meta.drift_state || "OK").toUpperCase();
    if (meta.drift_state === "drift") {
      mlDriftStateEl.style.color = "#e65656";
    } else if (meta.drift_state === "watch") {
      mlDriftStateEl.style.color = "#e46c11";
    } else {
      mlDriftStateEl.style.color = "#60c395";
    }

    mlRollingMaeEl.innerText = meta.rolling_mae != null ? `${meta.rolling_mae.toFixed(1)} Wh` : "--";
    mlBaselineMaeEl.innerText = meta.baseline_last_hour_mae != null ? `${meta.baseline_last_hour_mae.toFixed(1)} Wh` : "--";
    mlLastRetrainEl.innerText = meta.last_retrain ? meta.last_retrain.replace("T", " ").slice(0, 16) : "None yet";
  }

  // Event feed
  renderEventFeed(state.recent_events || []);

  // Floor plan SVG
  updateFloorplan(state);
}

// Live temperature domain across the monitored rooms (the Temperature layer's diverging scale)
function layerScales(state) {
  const temps = MONITORED_ROOMS.map(r => state.rooms[r] && state.rooms[r].temperature).filter(v => v != null);
  let lo = temps.length ? Math.min(...temps) : COMFORT_BANDS.low;
  let hi = temps.length ? Math.max(...temps) : COMFORT_BANDS.high;
  if (hi - lo < 1) {   // keep sensor noise from spanning the whole scale
    const mid = (hi + lo) / 2;
    lo = mid - 0.5;
    hi = mid + 0.5;
  }
  return { tLo: lo, tHi: hi };
}

// Last announced comfort|humidity|events per room. Survives plan reloads, so a resize never re-announces.
const roomSignatures = {};
const COMFORT_WORDS = { cold: "cold", comfortable: "comfortable", warm: "warm", unknown: "no reading" };

const NO_DATA = { bg: "#e2e8f0", stroke: "#94a3b8" };
const NEUTRAL_LABEL = "#1e293b";

// Exactly one encoding per layer. frac (0-1) drives the translucent volume fill; null = no volume.
function layerEncoding(room, style, scales) {
  switch (fp.layer) {
    case "temperature": {
      if (room.temperature == null) return { ...NO_DATA, frac: null, badge: NEUTRAL_LABEL };
      const t = clamp((room.temperature - scales.tLo) / (scales.tHi - scales.tLo), 0, 1);
      const c = rampColor(TEMP_STOPS, t);
      return { bg: c, stroke: shadeHex(c, 0.62), frac: 0.12 + 0.88 * t, badge: NEUTRAL_LABEL };
    }
    case "humidity": {
      if (room.humidity == null) return { ...NO_DATA, frac: null, badge: NEUTRAL_LABEL };
      const [lo, hi] = HUMIDITY_DOMAIN;
      const t = clamp((room.humidity - lo) / (hi - lo), 0, 1);
      const c = rampColor(HUM_STOPS, t);
      return { bg: c, stroke: shadeHex(c, 0.62), frac: 0.08 + 0.92 * t, badge: NEUTRAL_LABEL };
    }
    case "energy":
      // Energy is metered for the whole house only: rooms stay neutral
      return { bg: "#eef2f6", stroke: "#94a3b8", frac: null, badge: NEUTRAL_LABEL };
    default:
      return { bg: style.bg, stroke: style.stroke, frac: null, badge: style.badge || style.stroke };
  }
}

// Walls take their colour from the floor fill so the active encoding reaches every face.
// Caps (wall tops) are the lightest surface: ~112% of the floor's lightness.
const WALL_SHADES = { "wall-left": [0.88, 0.62], "wall-right": [0.78, 0.58], "wall-cap": [1.12, 0.66] };
function paintWalls(groupEl, fill) {
  for (const [cls, [f, s]] of Object.entries(WALL_SHADES)) {
    groupEl.querySelectorAll(`.${cls}`).forEach(el => {
      el.setAttribute("fill", shadeHex(fill, f));
      el.setAttribute("stroke", shadeHex(fill, s));
    });
  }
}

// Translucent volume rising from the floor to a fraction of the wall height; returns what it adds to the label background
function updateVolume(groupEl, fill, enc, behind) {
  const vol = groupEl.querySelector(".room-volume");
  if (!vol || !fp.meta) return behind;
  if (enc.frac == null) {
    vol.style.display = "none";
    return behind;
  }
  const [x, y, w, h] = groupEl.dataset.rect.split(" ").map(Number);
  const base = Number(groupEl.dataset.base);
  const inset = 12;
  const z = base + 2 + enc.frac * fp.meta.projection.wallH * 0.84;
  vol.setAttribute("points", polyPoints([[x + inset, y + inset], [x + w - inset, y + inset],
    [x + w - inset, y + h - inset], [x + inset, y + h - inset]], z));
  const vc = shadeHex(fill, 0.72);
  vol.setAttribute("fill", vc);
  vol.setAttribute("stroke", shadeHex(fill, 0.5));
  vol.style.display = "inline";
  return composite(behind, vc, VOLUME_ALPHA);
}

function setLabelColours(rid, bgEff, enc, night) {
  const pref = night
    ? { title: "#f8fafc", metric: "#e2e8f0", badge: nightStroke(enc.badge), icons: "#f8fafc" }
    : { title: "#0f172a", metric: "#1e293b", badge: enc.badge, icons: "#0f172a" };
  const els = {
    title: roomTitleEl(rid),
    metric: document.getElementById(`metric-${rid}`),
    badge: document.getElementById(`badge-${rid}`),
    icons: document.getElementById(`icons-${rid}`)
  };
  for (const [k, el] of Object.entries(els)) {
    if (el) el.style.fill = ensureContrast(pref[k], bgEff);
  }
  const labelGroup = document.getElementById(`label-${rid}`);
  if (labelGroup) labelGroup.style.setProperty("--halo", bgEff);
}

// Update Floor Plan SVG elements
function updateFloorplan(state) {
  if (!state.rooms || !fp.svg) return;

  const envReal = computeEnvironment(state);
  updateLightingStatus(envReal);
  // The flat fallback has no lighting layer: it always renders the day palette
  const env = fp.iso ? envReal : { ...envReal, night: false, tintAlpha: 0, glowAlpha: 0 };
  if (fp.iso) applyEnvironment(env);
  LAYERS.forEach(l => fp.svg.classList.toggle(`layer-${l}`, l === fp.layer));
  const scales = layerScales(state);
  const announcements = [];

  for (const [rid, room] of Object.entries(state.rooms)) {
    const groupEl = document.getElementById(`room-${rid}`);
    if (!groupEl) continue;

    const bgRect = groupEl.querySelector(".room-bg");
    const metricText = document.getElementById(`metric-${rid}`);
    const badgeText = document.getElementById(`badge-${rid}`);
    const iconsText = document.getElementById(`icons-${rid}`);

    const cState = room.comfort_state || "unknown";
    const style = colorMap[cState] || colorMap.unknown;
    const enc = layerEncoding(room, style, scales);
    const fill = env.night ? nightFill(enc.bg) : enc.bg;
    const stroke = env.night ? nightStroke(enc.stroke) : enc.stroke;

    if (bgRect) {
      bgRect.setAttribute("fill", fill);
      bgRect.setAttribute("stroke", stroke);
    }
    paintWalls(groupEl, fill);

    // What actually sits behind the label: floor, volume, interior glow, daylight tint
    let behind = updateVolume(groupEl, fill, enc, fill);
    behind = composite(behind, GLOW_COLOR, env.glowAlpha);
    behind = composite(behind, TINT_COLOR, env.tintAlpha);

    const events = room.active_events || [];
    groupEl.classList.toggle("has-shower", events.includes("shower"));
    groupEl.classList.toggle("has-cooking", events.includes("cooking"));
    groupEl.classList.toggle("has-ventilate", !!room.ventilate_advice);
    groupEl.classList.toggle("has-mould", !!room.mould_risk);

    const t = room.temperature != null ? `${room.temperature.toFixed(1)}°C` : "--";
    const rh = room.humidity != null ? `${room.humidity.toFixed(0)}%` : "--";
    const hState = (room.humidity_state || "normal").toUpperCase();

    if (metricText) {
      metricText.textContent = `${t} | ${rh}`;
      fitTextToRoom(metricText, bgRect);
    }

    if (badgeText) {
      badgeText.textContent = `${style.text} • ${hState}`;
      fitTextToRoom(badgeText, bgRect);
    }

    const flags = [];
    if (events.includes("shower")) flags.push(["🚿", "Shower"]);
    if (events.includes("cooking")) flags.push(["🍳", "Cooking"]);
    if (room.ventilate_advice) flags.push(["💨", "Ventilate"]);
    if (room.mould_risk) flags.push(["🍄", "Mould Risk"]);
    const icons = flags.map(([icon, word]) => ` ${icon} ${word}`).join("");
    if (iconsText) {
      iconsText.textContent = icons;
      fitTextToRoom(iconsText, bgRect);
    }

    setLabelColours(rid, behind, enc, env.night);

    // The group's accessible name stays stable (set once in attachRoomClickListeners). State changes are
    // announced once through #fp-live, only when comfort, humidity state or active events actually change.
    const sig = [cState, room.humidity_state || "normal", [...events].sort().join(",")].join("|");
    const prevSig = roomSignatures[rid];
    roomSignatures[rid] = sig;
    if (prevSig !== undefined && prevSig !== sig) {
      const eventWords = events.length ? `, ${events.join(", ")} in progress` : "";
      announcements.push(`${roomName(rid, groupEl)} is now ${COMFORT_WORDS[cState] || "no reading"}, humidity ${hState.toLowerCase()}${eventWords}.`);
    }
  }

  if (announcements.length) {
    const live = document.getElementById("fp-live");
    if (live) live.textContent = announcements.join(" ");
  }

  // Update Outside North Wall element in SVG
  const outNorthMetric = document.getElementById("metric-outside_north");
  const outRhMetric = document.getElementById("metric-outside_rh");
  const plateBg = fp.iso ? (env.night ? "#0f172a" : composite("#ffffff", TINT_COLOR, env.tintAlpha)) : "#f8fafc";
  const plateText = env.night ? "#e2e8f0" : "#334155";
  if (outNorthMetric && state.outside && state.outside.temperature != null) {
    outNorthMetric.textContent = `${state.outside.temperature.toFixed(1)} °C`;
    outNorthMetric.style.fill = ensureContrast(plateText, plateBg);
  }
  if (outRhMetric && state.outside) {
    if (state.outside.humidity_suspect) {
      outRhMetric.textContent = "SUSPECT";
      outRhMetric.style.fill = ensureContrast("#ea580c", plateBg);
    } else if (state.outside.humidity != null) {
      outRhMetric.textContent = `${state.outside.humidity.toFixed(1)} %`;
      outRhMetric.style.fill = ensureContrast(plateText, plateBg);
    }
  }

  renderFloorplanLegend(state, scales, envReal);
}

function renderFloorplanLegend(state, scales, env) {
  const el = document.getElementById("fp-legend");
  if (!el) return;
  let html;
  if (fp.layer === "temperature") {
    const mid = (scales.tLo + scales.tHi) / 2;
    html = `<span class="legend-caption">Room air temperature (°C), live range across the 8 rooms. Volume height = position in range.</span>
      <span class="legend-scale">
        <span class="legend-ramp" style="background:linear-gradient(90deg, ${[0, 0.25, 0.5, 0.75, 1].map(t => rampColor(TEMP_STOPS, t)).join(",")})"></span>
        <span class="legend-ticks"><span>${scales.tLo.toFixed(1)} °C</span><span>${mid.toFixed(1)} °C</span><span>${scales.tHi.toFixed(1)} °C</span></span>
      </span>`;
  } else if (fp.layer === "humidity") {
    const [lo, hi] = HUMIDITY_DOMAIN;
    html = `<span class="legend-caption">Relative humidity (%RH), fixed ${lo}–${hi} % scale. Volume height = humidity. Dry &lt; 30 %, humid &gt; 70 %.</span>
      <span class="legend-scale">
        <span class="legend-ramp" style="background:linear-gradient(90deg, ${[0, 0.5, 1].map(t => rampColor(HUM_STOPS, t)).join(",")})"></span>
        <span class="legend-ticks"><span>${lo} %</span><span>${(lo + hi) / 2} %</span><span>${hi} %</span></span>
      </span>`;
  } else if (fp.layer === "energy") {
    const app = state.house && state.house.appliances_power_wh != null ? `${state.house.appliances_power_wh.toFixed(0)} Wh` : "-- Wh";
    const lt = env.lightsWh != null ? `${env.lightsWh.toFixed(0)} Wh` : "-- Wh";
    html = `<span class="legend-caption">Energy is metered for the whole house, not per room, so rooms stay neutral.</span>
      <span class="legend-chip"><span class="legend-box" style="background:#eef2f6;border-color:#94a3b8"></span>Rooms: no per-room data</span>
      <span class="legend-chip"><b>Appliances (total, 10 min):</b>&nbsp;${app}</span>
      <span class="legend-chip"><span class="legend-box legend-glow"></span><b>House lighting load (total):</b>&nbsp;${lt}, shown as the interior glow</span>`;
  } else {
    html = `<span class="legend-caption">Comfort band from room temperature (°C), thresholds ${COMFORT_BANDS.low}–${COMFORT_BANDS.high} °C:</span>
      ${[["cold", `Cold &lt; ${COMFORT_BANDS.low} °C`], ["comfortable", `Comfortable ${COMFORT_BANDS.low}–${COMFORT_BANDS.high} °C`],
        ["warm", `Warm &gt; ${COMFORT_BANDS.high} °C`], ["unknown", "No reading"]]
        .map(([k, label]) => `<span class="legend-chip"><span class="legend-box" style="background:${colorMap[k].bg};border-color:${colorMap[k].stroke}"></span>${label}</span>`).join("")}`;
  }
  if (html !== fp.legendHtml) {
    fp.legendHtml = html;
    el.innerHTML = html;
  }
}

// Shrink a room label so it stays inside its room (SVG user units). Iso floor polygons carry
// data-fit-width (the usable chord of the projected room); the flat plan falls back to the rect's bbox.
function fitTextToRoom(textEl, rectEl, pad = 6) {
  if (!textEl || !rectEl) return;
  textEl.style.fontSize = "";
  textEl.removeAttribute("textLength");
  textEl.removeAttribute("lengthAdjust");
  if (!textEl.textContent.trim()) return;

  let boxW = parseFloat(rectEl.getAttribute("data-fit-width"));
  if (!boxW) {
    try { boxW = rectEl.getBBox().width; } catch (e) { return; }
  }
  const maxW = boxW - pad * 2;
  const len = textEl.getComputedTextLength();
  if (!len || maxW <= 0 || len <= maxW) return;

  const base = parseFloat(getComputedStyle(textEl).fontSize) || 10;
  const minSize = Math.max(7, base * 0.55);
  textEl.style.fontSize = `${Math.max(minSize, Math.floor((base * maxW / len) * 10) / 10)}px`;
  // At the size floor, compress the spacing for whatever still overflows
  if (textEl.getComputedTextLength() > maxW) {
    textEl.setAttribute("textLength", maxW);
    textEl.setAttribute("lengthAdjust", "spacingAndGlyphs");
  }
}

// Chart palette for the dark theme (matches the CSS tokens in style.css)
const CHART_GRID = "#272a29";
const CHART_TEXT = "#9ca3af";
const CHART_FONT = '10px "Helvetica Neue", Helvetica, Arial, sans-serif';
const CHART_ACTUAL = "#60c395";
const CHART_FORECAST = "#f1d72f";
const CHART_ALERT = "#e65656";

// Size a canvas to its parent at the device pixel ratio; returns a context drawing in CSS pixels.
function prepareCanvas(canvas) {
  const width = canvas.parentElement.clientWidth;
  const height = canvas.parentElement.clientHeight;
  if (!width || !height) return null;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return { ctx, width, height };
}

// Activity panel: plain-language event log, newest first
const EVENT_TYPES = {
  shower: { label: "Shower", lane: "Shower" },
  cooking: { label: "Cooking", lane: "Cooking" },
  high_usage: { label: "High usage", lane: "High usage" }
};
let lastFeedHtml = null;

const pad2 = (n) => String(n).padStart(2, "0");
const hhmm = (d) => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function describeEvent(ev) {
  const timeStr = ev.start_ts ? ev.start_ts.slice(11, 16) : "--:--";
  const endTime = ev.end_ts ? ev.end_ts.slice(11, 16) : null;
  const timedOut = ev.details?.end_reason === "max_duration_reached";
  if (ev.event_type === "shower") {
    if (!endTime) return `🚿 Shower detected in bathroom (humidity spike +${ev.details?.rise?.toFixed(1) || 8}%)`;
    return timedOut
      ? `🚿 Shower in bathroom from ${timeStr}, humidity still high after 2 h`
      : `🚿 Shower in bathroom (${timeStr} – ${endTime}, humidity back to normal)`;
  }
  if (ev.event_type === "cooking") {
    if (!endTime) return `🍳 Cooking activity detected in kitchen (humidity spike +${ev.details?.rise?.toFixed(1) || 5}%)`;
    return timedOut
      ? `🍳 Cooking in kitchen from ${timeStr}, humidity still high after 2 h`
      : `🍳 Cooking in kitchen (${timeStr} – ${endTime})`;
  }
  if (ev.event_type === "high_usage") {
    return `⚠️ High energy usage alert: +${ev.details?.error || 0} Wh above forecast`;
  }
  return `${ev.event_type} event in ${ev.room || "house"}`;
}

function renderEventFeed(events) {
  events = events || [];
  const typeKey = (ev) => (EVENT_TYPES[ev.event_type] ? ev.event_type : "other");

  // Event log (newest first)
  let feedHtml;
  if (events.length === 0) {
    feedHtml = `<div class="event-item">No recent events recorded.</div>`;
  } else {
    feedHtml = events.slice(0, 15).map(ev => {
      const type = typeKey(ev);
      const d = ev.start_ts ? new Date(ev.start_ts) : null;
      const day = d ? `${MONTHS[d.getMonth()]} ${d.getDate()}` : "";
      const time = d ? hhmm(d) : "--:--";
      const label = (EVENT_TYPES[type] || { label: "Event" }).label;
      const open = ev.end_ts ? "" : `<span class="open">● ongoing</span>`;
      return `
      <div class="event-item ${type}">
        <span class="event-time"><span class="day">${day}</span>${time}</span>
        <span class="event-tag c-${type}">${label}</span>
        <span class="event-text">${describeEvent(ev)}${open}</span>
      </div>`;
    }).join("");
  }
  if (feedHtml !== lastFeedHtml) {
    lastFeedHtml = feedHtml;
    eventFeedList.innerHTML = feedHtml;
  }
}

// Render Responsive Canvas Energy Line Chart
function renderEnergyChart() {
  if (!energyCanvas || energyHistory.length < 1) return;
  const prepared = prepareCanvas(energyCanvas);
  if (!prepared) return;
  const { ctx, width, height } = prepared;
  const n = energyHistory.length;

  // Compute max scale
  const maxActual = Math.max(...energyHistory.map(d => Math.max(d.actual || 0, d.forecast || 0)), 200);
  const padding = { top: 12, right: 30, bottom: 30, left: 45 };
  const chartW = width - padding.left - padding.right;
  const chartH = height - padding.top - padding.bottom;
  // A single point sits mid-chart (idx / (n - 1) would divide by zero)
  const xAt = (idx) => n === 1 ? padding.left + chartW / 2 : padding.left + (idx / (n - 1)) * chartW;

  // Grid Lines & Axis
  ctx.strokeStyle = CHART_GRID;
  ctx.lineWidth = 1;
  ctx.fillStyle = CHART_TEXT;
  ctx.font = CHART_FONT;
  for (let i = 0; i <= 4; i++) {
    const yVal = Math.round((maxActual / 4) * i);
    const yPos = padding.top + chartH - (chartH * (yVal / maxActual));
    ctx.beginPath();
    ctx.moveTo(padding.left, yPos);
    ctx.lineTo(padding.left + chartW, yPos);
    ctx.stroke();
    ctx.fillText(`${yVal} Wh`, 5, yPos + 3);
  }

  // Draw Forecast Line (Dashed Orange)
  ctx.beginPath();
  ctx.strokeStyle = CHART_FORECAST;
  ctx.lineWidth = 2;
  ctx.setLineDash([4, 4]);
  energyHistory.forEach((pt, idx) => {
    if (pt.forecast == null) return;
    const x = xAt(idx);
    const y = padding.top + chartH - (chartH * (pt.forecast / maxActual));
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.setLineDash([]);

  // Draw Actual Appliance Energy Line (Solid Blue)
  ctx.beginPath();
  ctx.strokeStyle = CHART_ACTUAL;
  ctx.lineWidth = 2;
  energyHistory.forEach((pt, idx) => {
    const x = xAt(idx);
    const y = padding.top + chartH - (chartH * (pt.actual / maxActual));
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // One point draws no line: mark it with dots in the series colours
  if (n === 1) {
    const pt = energyHistory[0];
    const dot = (value, color) => {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(xAt(0), padding.top + chartH - (chartH * (value / maxActual)), 3, 0, Math.PI * 2);
      ctx.fill();
    };
    if (pt.forecast != null) dot(pt.forecast, CHART_FORECAST);
    dot(pt.actual, CHART_ACTUAL);
  }

  // Draw Alert Markers (Red dots)
  energyHistory.forEach((pt, idx) => {
    if (pt.isAlert) {
      const x = xAt(idx);
      const y = padding.top + chartH - (chartH * (pt.actual / maxActual));
      ctx.fillStyle = CHART_ALERT;
      ctx.beginPath();
      ctx.arc(x, y, 5, 0, Math.PI * 2);
      ctx.fill();
    }
  });
  // Legend is HTML (.chart-legend in index.html) so it wraps instead of clipping on narrow screens
}

// Room History Modal
let lastRoomHistory = null;   // kept so the modal charts can redraw on resize
let modalReturnFocus = null;  // the room that opened the modal gets focus back on close

async function openRoomModal(roomId) {
  modalReturnFocus = document.activeElement;
  lastRoomHistory = null;
  roomModal.classList.add("open");
  modalClose.focus();
  modalTitle.innerText = `${roomId.replace('_', ' ').toUpperCase()} - 24h Sensor History`;
  modalBadges.innerHTML = `<span style="font-size:12px; color:#9ca3af;">Loading telemetry...</span>`;

  try {
    const resp = await fetch(`${TWIN_API_BASE}/rooms/${roomId}`);
    if (!resp.ok) return;
    const data = await resp.json();
    const r = data.room;

    modalBadges.innerHTML = `
      <span class="pill pill-time">Comfort: <b>${(r.comfort_state || 'unknown').toUpperCase()}</b></span>
      <span class="pill pill-time">Humidity: <b>${(r.humidity_state || 'normal').toUpperCase()}</b></span>
      ${r.ventilate_advice ? '<span class="pill" style="background:rgba(228,108,17,0.14); border-color:rgba(228,108,17,0.5); color:#f8a668;">Ventilate Advice ON</span>' : ''}
      ${r.mould_risk ? '<span class="pill" style="background:rgba(230,86,86,0.14); border-color:rgba(230,86,86,0.5); color:#f08a8a;">Mould Risk Warning</span>' : ''}
    `;

    lastRoomHistory = data;
    drawRoomCharts(data);
  } catch (err) {
    console.warn("Failed to load room history:", err);
  }
}

function drawRoomCharts(data) {
  drawSimpleChart(modalTempCanvas, data.temperature_history || [], "°C", "#4687f6");
  drawSimpleChart(modalHumidityCanvas, data.humidity_history || [], "%", "#60c395");
}

function closeRoomModal() {
  if (!roomModal.classList.contains("open")) return;
  roomModal.classList.remove("open");
  if (modalReturnFocus && typeof modalReturnFocus.focus === "function") modalReturnFocus.focus();
  modalReturnFocus = null;
}

function drawSimpleChart(canvas, points, unit, strokeColor) {
  if (!canvas || points.length < 1) return;
  const prepared = prepareCanvas(canvas);
  if (!prepared) return;
  const { ctx, width, height } = prepared;
  const values = points.map(p => p.value);
  const minVal = Math.floor(Math.min(...values) - 1);
  const maxVal = Math.ceil(Math.max(...values) + 1);
  const padding = { top: 10, right: 15, bottom: 20, left: 35 };
  const chartW = width - padding.left - padding.right;
  const chartH = height - padding.top - padding.bottom;

  ctx.strokeStyle = CHART_GRID;
  ctx.lineWidth = 1;
  ctx.fillStyle = CHART_TEXT;
  ctx.font = CHART_FONT;

  // Base Y Axis
  ctx.fillText(`${maxVal}${unit}`, 2, padding.top + 8);
  ctx.fillText(`${minVal}${unit}`, 2, padding.top + chartH);

  // Line
  ctx.beginPath();
  ctx.strokeStyle = strokeColor;
  ctx.lineWidth = 2;
  const xAt = (idx) => points.length === 1 ? padding.left + chartW / 2 : padding.left + (idx / (points.length - 1)) * chartW;
  const yAt = (v) => padding.top + chartH - (chartH * ((v - minVal) / (maxVal - minVal || 1)));
  points.forEach((pt, idx) => {
    if (idx === 0) ctx.moveTo(xAt(idx), yAt(pt.value));
    else ctx.lineTo(xAt(idx), yAt(pt.value));
  });
  ctx.stroke();
  if (points.length === 1) {
    ctx.fillStyle = strokeColor;
    ctx.beginPath();
    ctx.arc(xAt(0), yAt(points[0].value), 3, 0, Math.PI * 2);
    ctx.fill();
  }
}

modalClose.addEventListener("click", closeRoomModal);

roomModal.addEventListener("click", (e) => {
  if (e.target === roomModal) closeRoomModal();
});

// Escape closes the modal; Tab / Shift+Tab stay inside it while it is open
document.addEventListener("keydown", (e) => {
  if (!roomModal.classList.contains("open")) return;
  if (e.key === "Escape") {
    e.preventDefault();
    closeRoomModal();
    return;
  }
  if (e.key !== "Tab") return;
  const focusables = [...roomModal.querySelectorAll(
    'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
  )].filter(el => !el.disabled && el.offsetParent !== null);
  if (!focusables.length) { e.preventDefault(); return; }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const inside = roomModal.contains(document.activeElement);
  if (e.shiftKey && (!inside || document.activeElement === first)) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && (!inside || document.activeElement === last)) {
    e.preventDefault();
    first.focus();
  }
});

// Redraw canvases at the new size (also fires when devicePixelRatio changes on zoom)
let resizeFrame = 0;
window.addEventListener("resize", () => {
  cancelAnimationFrame(resizeFrame);
  resizeFrame = requestAnimationFrame(() => {
    renderEnergyChart();
    if (roomModal.classList.contains("open") && lastRoomHistory) drawRoomCharts(lastRoomHistory);
    resizeFloorplan();
  });
});

// Swap flat <-> isometric across 600 px; otherwise re-apply the floor rule (900 px) and refit labels
function resizeFloorplan() {
  // Compare against an in-flight load first, so a quick there-and-back resize cannot inject a stale plan
  const loaded = fp.loadingKind || (fp.svg ? (fp.iso ? "iso" : "flat") : null);
  if (planKind() !== loaded) {
    loadFloorplan();
    return;
  }
  applyFloorMode();
  if (currentState) updateFloorplan(currentState);
}

// Legend content before any data arrives, so its height is reserved on first paint
renderFloorplanLegend({ house: {} }, layerScales({ rooms: {} }), { lightsWh: null });
syncControls();

// App Startup
window.addEventListener("DOMContentLoaded", () => {
  loadFloorplan();
  fetchInitialState();
  connectWebSocket();
  // Poll fallback every second for smooth updates
  setInterval(fetchInitialState, 1000);
});

