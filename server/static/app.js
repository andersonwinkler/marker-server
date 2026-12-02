const KEY_STORE = "marker-server-api-key";
const REMEMBER_STORE = "marker-server-api-key-remember";
// Relative to the UI page so a reverse-proxy prefix (e.g. /marker/) works
// without rewriting fetch URLs — same pattern as transcribe-server.
const API_BASE = "./api/v1";
const gate = document.getElementById("gate");
const app = document.getElementById("app");
const keyform = document.getElementById("keyform");
const keyinput = document.getElementById("keyinput");
const keystatus = document.getElementById("keystatus");
const rememberBox = document.getElementById("remember");
const form = document.getElementById("form");
const fileInput = document.getElementById("file");
const drop = document.getElementById("drop");
const filename = document.getElementById("filename");
const status = document.getElementById("status");
const result = document.getElementById("result");
const preview = document.getElementById("preview");
const frame = document.getElementById("frame");
const go = document.getElementById("go");
const bar = document.getElementById("bar");
const barfill = document.getElementById("barfill");
let last = null;
let authNeeded = true;

function getKey() {
  return (sessionStorage.getItem(KEY_STORE) || localStorage.getItem(KEY_STORE) || "").trim();
}
function setKey(value, remember) {
  const v = value.trim();
  sessionStorage.removeItem(KEY_STORE);
  localStorage.removeItem(KEY_STORE);
  if (remember) {
    localStorage.setItem(REMEMBER_STORE, "1");
    localStorage.setItem(KEY_STORE, v);
  } else {
    localStorage.removeItem(REMEMBER_STORE);
    sessionStorage.setItem(KEY_STORE, v);
  }
}
function clearKey() {
  sessionStorage.removeItem(KEY_STORE);
  localStorage.removeItem(KEY_STORE);
  localStorage.removeItem(REMEMBER_STORE);
}
function authHeaders(extra) {
  const headers = Object.assign({}, extra || {});
  const key = getKey();
  if (key) headers["Authorization"] = "Bearer " + key;
  return headers;
}
function showGate(message) {
  gate.classList.add("active");
  app.classList.remove("active");
  keystatus.textContent = message || "";
  keyinput.value = "";
  rememberBox.checked = localStorage.getItem(REMEMBER_STORE) === "1";
  keyinput.focus();
}
function showApp() {
  gate.classList.remove("active");
  app.classList.add("active");
  keystatus.textContent = "";
  initEngines();
}
async function probe(headers) {
  return fetch(API_BASE + "/version", { headers: headers || {} });
}
async function validateKey(key) {
  const res = await probe({ "Authorization": "Bearer " + key });
  if (res.status === 401) return { ok: false, reason: "invalid" };
  if (res.status === 200) return { ok: true };
  if (res.status >= 500) return { ok: false, reason: "unavailable" };
  return { ok: false, reason: "unexpected" };
}
async function authRequired() {
  const res = await probe();
  return res.status === 401;
}
async function boot() {
  try {
    authNeeded = await authRequired();
  } catch (err) {
    showGate("API unreachable. Try again when the server is up.");
    return;
  }
  if (!authNeeded) {
    showApp();
    return;
  }
  const key = getKey();
  if (!key) {
    showGate();
    return;
  }
  try {
    const result = await validateKey(key);
    if (!result.ok) {
      clearKey();
      if (result.reason === "unavailable") {
        showGate("API unreachable. Try again when the server is up.");
      } else {
        showGate("That saved key was rejected. Enter a valid API key.");
      }
      return;
    }
  } catch (err) {
    showGate("API unreachable. Try again when the server is up.");
    return;
  }
  showApp();
}

keyform.addEventListener("submit", async e => {
  e.preventDefault();
  const key = keyinput.value.trim();
  if (!key) return;
  keystatus.textContent = "Checking…";
  try {
    const result = await validateKey(key);
    if (!result.ok) {
      keystatus.textContent = result.reason === "unavailable"
        ? "API unreachable."
        : "Invalid API key.";
      return;
    }
    setKey(key, rememberBox.checked);
    showApp();
  } catch (err) {
    keystatus.textContent = err.message || String(err);
  }
});
document.getElementById("clearkey").addEventListener("click", () => {
  clearKey();
  if (authNeeded) showGate("API key cleared.");
  else showApp();
});

document.getElementById("pick").addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  filename.textContent = fileInput.files[0] ? fileInput.files[0].name : fileHint();
  drop.classList.toggle("has-file", !!fileInput.files[0]);
});
["dragover", "dragenter"].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault();
  drop.classList.add("over");
}));
["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault();
  drop.classList.remove("over");
}));
drop.addEventListener("drop", e => {
  const f = e.dataTransfer.files && e.dataTransfer.files[0];
  if (!f) return;
  const dt = new DataTransfer();
  dt.items.add(f);
  fileInput.files = dt.files;
  filename.textContent = f.name;
  drop.classList.add("has-file");
});

function stem(name) {
  return name.replace(/\.[^.]+$/, "") || "document";
}
function ext(fmt) {
  return fmt === "markdown" ? "md" : fmt === "html" ? "html" : "json";
}
function downloadBlob(name, blob) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const CRC = new Uint32Array(256);
for (let n = 0; n < 256; n++) {
  let c = n;
  for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
  CRC[n] = c >>> 0;
}
function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC[(c ^ bytes[i]) & 255] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function u16(n) { return [n & 255, (n >>> 8) & 255]; }
function u32(n) { return [n & 255, (n >>> 8) & 255, (n >>> 16) & 255, (n >>> 24) & 255]; }
function zipStored(files) {
  const parts = [];
  const central = [];
  let offset = 0;
  const enc = new TextEncoder();
  for (const file of files) {
    const name = enc.encode(file.name);
    const data = file.data;
    const crc = crc32(data);
    const local = [
      ...u32(0x04034b50), ...u16(20), ...u16(0), ...u16(0), ...u16(0), ...u16(0),
      ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(name.length), ...u16(0),
    ];
    parts.push(new Uint8Array(local), name, data);
    central.push([
      ...u32(0x02014b50), ...u16(20), ...u16(20), ...u16(0), ...u16(0), ...u16(0), ...u16(0),
      ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(name.length), ...u16(0), ...u16(0),
      ...u16(0), ...u16(0), ...u32(0), ...u32(offset),
    ]);
    central.push(name);
    offset += local.length + name.length + data.length;
  }
  const centralBytes = [];
  let centralSize = 0;
  for (const part of central) {
    const bytes = part instanceof Uint8Array ? part : new Uint8Array(part);
    centralBytes.push(bytes);
    centralSize += bytes.length;
  }
  const end = new Uint8Array([
    ...u32(0x06054b50), ...u16(0), ...u16(0), ...u16(files.length), ...u16(files.length),
    ...u32(centralSize), ...u32(offset), ...u16(0),
  ]);
  return new Blob([...parts, ...centralBytes, end]);
}
function b64bytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }
function setProgress(done, total) {
  bar.style.display = "block";
  const pct = total > 0 ? Math.min(100, Math.round(100 * done / total)) : 0;
  barfill.style.width = pct + "%";
  status.textContent = total > 0
    ? ("Working… " + done + "/" + total)
    : "Queued…";
}
function detailMessage(payload, fallback) {
  if (!payload) return fallback;
  if (typeof payload.detail === "string") return payload.detail;
  if (payload.error) return payload.error;
  return fallback;
}
async function readJson(res) {
  const text = await res.text();
  try {
    return text ? JSON.parse(text) : {};
  } catch (err) {
    throw new Error(
      "Expected JSON from " + res.url + " (HTTP " + res.status + "), got: "
      + text.slice(0, 120).replace(/\s+/g, " "));
  }
}
async function apiFetch(path, options) {
  const opts = options || {};
  const res = await fetch(API_BASE + path, Object.assign({}, opts, {
    headers: authHeaders(opts.headers)
  }));
  if (res.status === 401) {
    clearKey();
    showGate("API key rejected. Enter it again.");
    throw new Error("Unauthorized");
  }
  return res;
}

form.addEventListener("submit", async e => {
  e.preventDefault();
  if (authNeeded && !getKey()) {
    showGate("API key required.");
    return;
  }
  const file = fileInput.files[0];
  if (!file) {
    status.textContent = "Choose a PDF first.";
    status.className = "error";
    return;
  }
  const body = new FormData();
  body.append("file", file);
  const engine = document.getElementById("engine").value;
  body.append("engine", engine);
  if (engine === "tesseract") {
    // Tesseract hides the Marker option set; send only what it supports.
    const tessProfile = document.getElementById("tess-profile").value;
    body.append("profile", ["clean", "paginated"].includes(tessProfile) ? tessProfile : "clean");
    const langs = Array.from(
      document.querySelectorAll("#langlist input:checked")).map(b => b.value);
    if (langs.length) body.append("langs", langs.join("+"));
    body.append("oem", document.getElementById("oem").value);
  } else {
    body.append("profile", form.profile.value);
    body.append("mode", form.mode.value);
    body.append("chunking", form.chunking.value);
    body.append("force_ocr", form.force_ocr.checked ? "true" : "false");
    body.append("use_llm", form.use_llm.checked ? "true" : "false");
    body.append("extract_images", form.text_only.checked ? "false" : "true");
    if (form.text_only.checked) body.append("image_delivery", "none");
    if (form.page_range.value.trim()) body.append("page_range", form.page_range.value.trim());
  }
  go.disabled = true;
  result.style.display = "none";
  status.className = "";
  setProgress(0, 0);
  const started = Date.now();
  try {
    const startRes = await apiFetch("/jobs", { method: "POST", body });
    const start = await readJson(startRes);
    if (!startRes.ok) throw new Error(detailMessage(start, "Upload failed"));
    const jobId = start.job_id;
    if (!jobId) throw new Error("No job_id returned");

    let st = start;
    while (st.status === "queued" || st.status === "running") {
      setProgress(st.progress?.done || 0, st.progress?.total || 0);
      await sleep(1500);
      const poll = await apiFetch("/jobs/" + jobId);
      st = await readJson(poll);
      if (!poll.ok) throw new Error(detailMessage(st, "Poll failed"));
    }
    if (st.status === "failed") throw new Error(st.error || "Conversion failed");
    if (st.status === "cancelled") throw new Error("Job cancelled");

    const res = await apiFetch("/jobs/" + jobId + "/result");
    const data = await readJson(res);
    if (!res.ok || data.success === false) throw new Error(detailMessage(data, "Result failed"));

    const out = data.markdown != null ? data.markdown
      : (data.html != null ? data.html
      : (data.blocks != null ? JSON.stringify({blocks: data.blocks}, null, 2)
      : (data.output || "")));
    const fmt = data.markdown != null ? "markdown"
      : (data.html != null ? "html" : (data.format || "markdown"));
    last = { name: file.name, format: fmt, output: out, images: data.images || {} };
    const seconds = Math.round((Date.now() - started) / 1000);
    const imageCount = Object.keys(last.images).length;
    const prog = st.progress || {};
    status.textContent = "Finished in " + seconds + "s"
      + (prog.total ? (" (" + prog.done + "/" + prog.total + ")") : "")
      + "." + (imageCount ? (" " + imageCount + " image" + (imageCount === 1 ? "" : "s") + " extracted.") : "");
    bar.style.display = "none";
    document.getElementById("savezip").hidden = imageCount === 0;
    if (fmt === "html") {
      preview.hidden = true;
      frame.hidden = false;
      frame.srcdoc = last.output;
    } else {
      frame.hidden = true;
      preview.hidden = false;
      preview.textContent = last.output;
    }
    result.style.display = "block";
  } catch (err) {
    if (String(err.message || err) !== "Unauthorized") {
      status.textContent = err.message || String(err);
      status.className = "error";
    }
    bar.style.display = "none";
  } finally {
    go.disabled = false;
  }
});

document.getElementById("save").addEventListener("click", () => {
  if (!last) return;
  const name = stem(last.name) + "." + ext(last.format);
  downloadBlob(name, new Blob([last.output], { type: "text/plain;charset=utf-8" }));
});
document.getElementById("savezip").addEventListener("click", () => {
  if (!last) return;
  const enc = new TextEncoder();
  const files = [{ name: stem(last.name) + "." + ext(last.format), data: enc.encode(last.output) }];
  for (const [name, b64] of Object.entries(last.images)) {
    if (!b64) continue;
    files.push({ name, data: b64bytes(b64) });
  }
  downloadBlob(stem(last.name) + ".zip", zipStored(files));
});

// ---- Engine selector (Tesseract fast path / Marker) ----
const MARKER_FILE_HINT = "PDF, image, Word, PowerPoint, Excel, HTML, or EPUB";
const TESS_FILE_HINT = "PDF or image (PNG, JPEG, TIFF, BMP, GIF, WebP)";
const MARKER_ACCEPT = fileInput.getAttribute("accept");
const TESS_ACCEPT = ".pdf,.png,.jpg,.jpeg,.gif,.webp,.tif,.tiff,.bmp,application/pdf";
const TESS_EXT = /\.(pdf|png|jpe?g|gif|webp|tiff?|bmp)$/i;
const engineSelect = document.getElementById("engine");
const markerOptions = document.getElementById("marker-options");
const tesseractOptions = document.getElementById("tesseract-options");
const langList = document.getElementById("langlist");
const langFilter = document.getElementById("langfilter");
const langNote = document.getElementById("lang-note");
let enginesInfo = null;
let langsLoaded = false;
let maxLangs = 5;

function fileHint() {
  return engineSelect.value === "tesseract" ? TESS_FILE_HINT : MARKER_FILE_HINT;
}

function applyEngineVisibility() {
  const isTess = engineSelect.value === "tesseract";
  markerOptions.hidden = isTess;
  tesseractOptions.hidden = !isTess;
  fileInput.setAttribute("accept", isTess ? TESS_ACCEPT : MARKER_ACCEPT);
  if (isTess && fileInput.files[0] && !TESS_EXT.test(fileInput.files[0].name)) {
    fileInput.value = "";
    drop.classList.remove("has-file");
  }
  if (!fileInput.files[0]) filename.textContent = fileHint();
}

function enforceLangCap() {
  const boxes = Array.from(langList.querySelectorAll('input[type="checkbox"]'));
  const checked = boxes.filter(b => b.checked).length;
  boxes.forEach(b => { b.disabled = !b.checked && checked >= maxLangs; });
  langNote.textContent = checked >= maxLangs
    ? `Maximum ${maxLangs} languages selected.`
    : `Up to ${maxLangs} languages (${checked} selected).`;
}

function renderLangs(langs) {
  langList.innerHTML = "";
  langs.forEach(code => {
    const label = document.createElement("label");
    label.className = "check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = code;
    if (code === "eng") cb.checked = true;
    cb.addEventListener("change", enforceLangCap);
    label.appendChild(cb);
    label.appendChild(document.createTextNode(" " + code));
    langList.appendChild(label);
  });
  enforceLangCap();
}

async function loadTessLangs() {
  if (langsLoaded) return;
  try {
    const res = await apiFetch("/tesseract/langs");
    if (!res.ok) return;
    const data = await res.json();
    const cap = Number(data.max_langs);
    if (Number.isInteger(cap) && cap > 0) maxLangs = cap;
    renderLangs((data.langs || []).sort());
    langsLoaded = true;
  } catch (err) {
    // Empty picker: server-side default languages apply on submit.
  }
}

async function initEngines() {
  if (enginesInfo) { applyEngineVisibility(); return; }
  try {
    const res = await apiFetch("/version");
    enginesInfo = res.ok ? ((await res.json()).engines || null) : null;
  } catch (err) {
    enginesInfo = null;
  }
  if (!enginesInfo) {
    // Version unreachable: keep the marker-only default UI.
    engineSelect.value = "marker";
    applyEngineVisibility();
    return;
  }
  for (const opt of engineSelect.options) {
    const available = !!enginesInfo[opt.value];
    opt.hidden = !available;
    opt.disabled = !available;
  }
  if (enginesInfo.marker) engineSelect.value = "marker";
  else if (enginesInfo.tesseract) engineSelect.value = "tesseract";
  applyEngineVisibility();
  if (enginesInfo.tesseract) loadTessLangs();
}

engineSelect.addEventListener("change", () => {
  applyEngineVisibility();
  if (engineSelect.value === "tesseract") loadTessLangs();
});
langFilter.addEventListener("input", () => {
  const q = langFilter.value.trim().toLowerCase();
  for (const label of langList.querySelectorAll("label")) {
    label.style.display = label.textContent.toLowerCase().includes(q) ? "" : "none";
  }
});

boot();
