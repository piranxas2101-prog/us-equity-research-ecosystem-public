"use strict";
// Κέντρο Ελέγχου — single-page view over the local ecosystem.
// Every value from data files is escaped before it reaches the page.

const TOKEN = document.querySelector('meta[name="control-token"]').content;
const app = document.getElementById("app");
const state = { run: null, symbols: null, sort: { key: "petros_score", dir: -1 }, page: 0, filters: {}, taxonomy: null };

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (value, digits = 1) => (value === null || value === undefined || value === "") ? "—"
  : (typeof value === "number" ? value.toLocaleString("el-GR", { maximumFractionDigits: digits }) : esc(value));
// one way to show a moment everywhere: day/month/year and a 24-hour time, no seconds (owner 2026-12-05)
const when = (iso) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? esc(iso) : d.toLocaleString("el-GR", { day: "numeric", month: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
};

// A page he already left stops here: its late answer must not be written over the page he opened next.
// Actions, and the strip and counts of the menu (background), always finish.
async function api(path, { background = false, ...options } = {}) {
  const turn = route.turn, left = () => !background && !options.method && turn !== route.turn, stop = () => new Promise(() => {});
  let response;
  try { response = await fetch(path, options); }
  catch (e) { if (left()) return stop(); throw new Error("Το Κέντρο Ελέγχου δεν απαντά. Μάλλον έκλεισε το πρόγραμμά του· ξεκίνησέ το ξανά με το start_control_center.ps1 και ανανέωσε τη σελίδα."); }
  const data = await response.json().catch(() => ({ error: "Μη έγκυρη απάντηση" }));
  if (left()) return stop();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}
async function post(path, body) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Control-Token": TOKEN }, body: JSON.stringify(body) });
}
function toast(message, error = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = "toast" + (error ? " error" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.add("hidden"), 6000);
}

const STATUS_GR = {
  running_pipeline: ["Τρέχει", "info"], building_receipt: ["Σύνοψη αποτελεσμάτων", "info"],
  recording_learning_episodes: ["Καταγραφή μάθησης", "info"], completed: ["Ολοκληρώθηκε", "good"],
  // every finished run carries this status (85 of 85 on 2027-01-01): the page Run says what exactly went wrong instead
  completed_review_required: ["Ολοκληρώθηκε", "good"], failed: ["Απέτυχε", "bad"],
  stopped_by_owner: ["Σταμάτησε από τον ιδιοκτήτη", "warn"],
  interrupted: ["Διακόπηκε (έκλεισε ο υπολογιστής ή σταμάτησε η διεργασία)", "bad"],
};
const pill = (text, cls = "") => `<span class="pill ${cls}">${esc(text)}</span>`;

function kv(obj, skip = []) {
  const entries = Object.entries(obj || {}).filter(([k, v]) => !skip.includes(k) && v !== null && v !== undefined && v !== "" && !(Array.isArray(v) && !v.length) && !(typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length));
  if (!entries.length) return `<p class="muted small">Δεν υπάρχουν στοιχεία.</p>`;
  return `<dl class="kv">${entries.map(([k, v]) => `<dt>${esc(k.replace(/_/g, " "))}</dt><dd>${value(v)}</dd>`).join("")}</dl>`;
}
function value(v) {
  if (Array.isArray(v)) return `<ul class="plain">${v.map((x) => `<li>${typeof x === "object" ? esc(JSON.stringify(x)) : esc(x)}</li>`).join("")}</ul>`;
  if (v && typeof v === "object") return kv(v);
  if (typeof v === "boolean") return v ? "ναι" : "όχι";
  return fmt(v, 2);
}
function setActive(page) {
  document.querySelectorAll(".nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === page));
}

// ------------------------------------------------------------ Run: πώς πήγε η νύχτα (owner 2027-01-01)
const duration = (sec) => sec == null ? "—" : sec < 90 ? `${fmt(sec, 0)}″` : sec < 5400 ? `${fmt(sec / 60, 0)}′` : `${fmt(sec / 3600, 1)} ώρες`;
const RUN_ENDED = ["completed", "completed_review_required", "failed", "stopped_by_owner", "interrupted"];
const STAGE_GR = { completed: ["έγινε", ""], warning: ["δεν έκλεισε καθαρά", "neg"], failed: ["απέτυχε", "neg"], skipped: ["δεν χρειάστηκε", "muted"] };
const orUnknown = (v, digits = 0) => v === null || v === undefined ? "άγνωστο" : fmt(v, digits);

function runNights(nights) {
  if (!nights.length) return "";
  const top = Math.max(1, ...nights.map((n) => n.hours || 0)), failed = nights.some((n) => n.failed);
  return `<div class="nights-box"><div class="nights">${nights.map((n) => {
    const day = n.started_at ? shortDate(dayIn("Europe/Athens", new Date(n.started_at))) : "—", hours = n.hours === null ? "άγνωστο" : fmt(n.hours, 1);
    return `<div class="${n.failed ? "failed" : ""}" title="${day}: ${hours}${n.hours === null ? "" : " ώρες"}${n.failed ? ", δεν ολοκληρώθηκε" : ""}">
      <span>${n.hours === null ? "?" : hours}</span><b data-hpx="${Math.max(2, Math.round(((n.hours || 0) / top) * 70))}"></b><span class="muted">${day}</span></div>`;
  }).join("")}</div><span class="home-caption">Ώρες κάθε νύχτας${failed ? ". Κόκκινο περίγραμμα: δεν ολοκληρώθηκε" : ""}</span></div>`;
}
function runHead(s, active) {
  const run = s.run || {}, p = s.progress || {}, info = s.steps || {}, steps = info.steps || [];
  if (!run.run_id) return `<p class="home-big">Καμία έρευνα ακόμα</p>`;
  const day = run.started_at ? shortDate(dayIn("Europe/Athens", new Date(run.started_at))) : "άγνωστης μέρας";
  const head = (text, cls = "") => `<p class="muted">Έρευνα ${day}</p><p class="home-big ${cls}">${text}</p>`;
  const now = steps.find((st) => st.key === info.current_step);
  if (active) {
    const pct = now && now.key === "babis" && p.babis_to_scan && p.babis_scanned != null ? Math.min(100, (p.babis_scanned / p.babis_to_scan) * 100) : null;
    return `${head(`Τρέχει από τις ${hhmm(run.started_at)}`)}<p>${now ? esc(now.does) : esc((STATUS_GR[run.status] || ["Ετοιμάζεται"])[0])}</p>
      ${pct === null ? "" : `<div class="run-progress"><div class="bar"><div data-w="${pct.toFixed(1)}"></div></div>
        <span class="home-caption">${fmt(p.babis_scanned, 0)} από ${fmt(p.babis_to_scan, 0)} σύμβολα${p.babis_eta_minutes != null ? `, περίπου ${duration(p.babis_eta_minutes * 60)} ακόμα` : ""}</span></div>`}`;
  }
  const hours = run.started_at && run.finished_at ? (Date.parse(run.finished_at) - Date.parse(run.started_at)) / 3600000 : null;
  const took = hours === null ? "" : `, σε ${duration(hours * 3600)}`;
  const said = run.stalled || run.status === "interrupted" ? head("Σταμάτησε στη μέση", "neg")
    : run.status === "failed" ? head(`Απέτυχε στις ${hhmm(run.finished_at)}${took}`, "neg")
    : run.status === "stopped_by_owner" ? head("Τη σταμάτησες εσύ")
    : head(`Τελείωσε στις ${hhmm(run.finished_at)}${took}`);
  const wrong = [...(now ? [`Σταμάτησε στο βήμα: ${now.does}`] : []), ...(s.problems || [])];
  return `${said}<div class="run-wrong">${wrong.map((w) => `<p>${esc(w)}</p>`).join("") || `<p class="muted">Χωρίς σφάλματα</p>`}</div>`;
}
function runSteps(s, active) {
  const info = s.steps || {}, steps = info.steps || [];
  if (!steps.length) return `<p class="muted">Τα βήματα αυτής της έρευνας είναι άγνωστα.</p>`;
  const blocks = [...new Set(steps.map((st) => st.block))];
  return `<table><thead><tr><th>Βήμα</th><th>Πώς πήγε</th><th class="num">Χρόνος</th></tr></thead>${blocks.map((block) => {
    const rows = steps.filter((st) => st.block === block), known = rows.filter((st) => st.seconds != null);
    return `<tbody><tr class="block"><th scope="rowgroup" colspan="2">${esc(block)}</th><td class="num">${known.length ? duration(known.reduce((t, st) => t + st.seconds, 0)) : ""}</td></tr>
      ${rows.map((st) => {
        const [word, cls] = STAGE_GR[st.status] || (st.key === info.current_step ? [active ? "τρέχει τώρα" : "σταμάτησε εδώ", active ? "pos" : "neg"] : [active ? "περιμένει" : "δεν έγινε", "muted"]);
        return `<tr><td>${esc(st.does)}</td><td class="${cls}">${word}</td><td class="num">${st.seconds == null ? "" : duration(st.seconds)}</td></tr>`;
      }).join("")}</tbody>`;
  }).join("")}</table>`;
}
function runSaved(s) {
  return `<p class="muted">Άνοιξε μία για να δεις τις μετοχές όπως ήταν τότε.</p><table><thead><tr><th>Έρευνα</th><th>Είδος</th></tr></thead><tbody>
    ${(s.runs || []).map((r) => `<tr><td><a href="#/screener" data-run="${esc(r.run_id)}" title="${esc(r.run_id)}">${when(r.captured_at)}</a></td><td>${r.full_market ? "Όλη η αγορά" : "Λίστα"}</td></tr>`).join("")}</tbody></table>`;
}
function runLines(s) {
  const run = s.run || {}, p = s.progress || {}, lanes = Object.entries(p.lanes || {});
  return `<p class="muted">${esc(run.run_id || "—")}${run.error ? `. ${esc(run.error)}` : ""}</p>
    ${lanes.length ? `<p class="muted">Σύμβολα ${fmt(p.universe_total, 0)}, για σάρωση ${fmt(p.babis_to_scan, 0)}. Εκτός: ${lanes.map(([k, v]) => `${esc(LANE_GR[k] || k)} ${fmt(v, 0)}`).join(", ")}.</p>` : ""}
    <pre class="log">${esc((p.tail || []).join("\n")) || "—"}</pre>`;
}
async function pageStatus() {
  setActive("status");
  const s = await api("/api/status");
  const run = s.run || {}, f = s.figures || {};
  const active = Boolean(run.status && !RUN_ENDED.includes(run.status) && run.process_alive);
  const panels = { steps: ["Βήματα", () => runSteps(s, active)], saved: ["Παλιότερες έρευνες", () => runSaved(s)], day: ["Η μέρα", () => dayList(s, active)], lines: ["Τεχνικές γραμμές", () => runLines(s)] };
  // the page refreshes every 30 seconds: the open panel and the keyboard's place stay as they were
  const focused = app.contains(document.activeElement) ? document.activeElement.dataset.panel || document.activeElement.id : "";
  const inner = () => document.querySelector("#run-panel .table-wrap"), place = [window.scrollY, inner() ? inner().scrollTop : 0];
  app.innerHTML = `<div class="home run"><h1 class="sr-only">Run</h1>
    <div>${runHead(s, active)}</div>
    ${runNights(s.nights || [])}
    ${active || !run.run_id ? "" : `<div class="home-figures">
      ${[["shortlist", "εταιρείες αναλύθηκαν"], ["petros_candidate", "υποψήφιες του Petros"], ["petros_verdict_changes", "φορές άλλαξε γνώμη ο Petros"]].map(([key, label]) =>
        `<div><div class="home-n">${orUnknown(f[key])}</div><span class="muted">${label}</span></div>`).join("")}</div>`}
    <div class="more-row">${Object.entries(panels).map(([key, [name]]) => `<button class="linklike" data-panel="${key}" aria-expanded="false" aria-controls="run-panel">${name}</button>`).join("")}</div>
    <button id="start-run" ${active ? "disabled" : ""}>${active ? "Τρέχει ήδη έρευνα" : "Νέα έρευνα τώρα"}</button></div>
    <section id="run-panel" class="card run-panel hidden"></section>`;
  const box = document.getElementById("run-panel"), buttons = [...app.querySelectorAll("[data-panel]")];
  const show = () => {
    const open = panels[state.runPanel];
    box.classList.toggle("hidden", !open);
    box.innerHTML = open ? `<h2>${open[0]}</h2><div class="table-wrap">${open[1]()}</div>` : "";
    buttons.forEach((b) => b.setAttribute("aria-expanded", String(b.dataset.panel === state.runPanel)));
    box.querySelectorAll("[data-run]").forEach((a) => a.addEventListener("click", () => { state.run = a.dataset.run; state.symbols = null; }));
  };
  buttons.forEach((b) => b.addEventListener("click", () => {
    state.runPanel = state.runPanel === b.dataset.panel ? null : b.dataset.panel;
    show();
    if (state.runPanel) box.scrollIntoView({ block: "nearest" });
  }));
  show();
  applySizes();
  if (inner()) { inner().scrollTop = place[1]; window.scrollTo(0, place[0]); }
  if (focused) (buttons.find((b) => b.dataset.panel === focused) || document.getElementById(focused))?.focus({ preventScroll: true });
  const btn = document.getElementById("start-run");
  btn.addEventListener("click", async () => {
    if (!confirm("Να ξεκινήσει νέο πλήρες run έρευνας; Κρατά αρκετές ώρες. Δεν ανοίγει θέσεις.")) return;
    btn.disabled = true;
    try { await post("/api/actions/start-research-run", {}); toast("Το run ξεκίνησε στο παρασκήνιο. Θα δεις ειδοποίηση όταν τελειώσει."); }
    catch (e) { toast("Δεν ξεκίνησε: " + e.message, true); btn.disabled = false; }
  });
}

// ------------------------------------------------------------ Σήμερα: η αρχική (owner 2026-11-18)
// One screen: what waits for the owner, how the last session went, what is held, the market. Read-only.
const sgn = (v, digits = 2, unit = "%") => (v === null || v === undefined) ? "άγνωστο"
  : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toLocaleString("el-GR", { minimumFractionDigits: digits, maximumFractionDigits: digits })}${unit}`;
const tone = (v) => (v === null || v === undefined) ? "" : v > 0 ? "pos" : v < 0 ? "neg" : "";
const cap = (s) => s ? String(s)[0].toUpperCase() + String(s).slice(1) : "άγνωστο";
// the page's policy refuses inline style attributes: widths and heights are set here from data attributes
function applySizes(root = app) {
  root.querySelectorAll("[data-w]").forEach((el) => { el.style.width = Math.max(0, Math.min(100, +el.dataset.w)) + "%"; });
  root.querySelectorAll("[data-hpx]").forEach((el) => { el.style.height = el.dataset.hpx + "px"; });
}

// New York's session times in Athens time for today (the clocks of Europe and the US change on different dates)
function zoneOffsetMin(zone, d) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: zone, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit" }).formatToParts(d).map((x) => [x.type, x.value]));
  return (Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute) - Math.floor(d.getTime() / 60000) * 60000) / 60000;
}
function nyToAthens(h, m, day) {  // day: ISO, for a past session (the two clocks change on different Sundays)
  const [y, mo, dd] = (day || dayIn("America/New_York")).split("-").map(Number);
  const guess = Date.UTC(y, mo - 1, dd, h, m);
  const utc = guess - zoneOffsetMin("America/New_York", new Date(guess)) * 60000;
  return new Date(utc).toLocaleTimeString("el-GR", { timeZone: "Europe/Athens", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}
const hhmm = (iso) => iso ? new Date(iso).toLocaleTimeString("el-GR", { timeZone: "Europe/Athens", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : "—";
const dayIn = (zone, d = new Date()) => new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
// the exchange's next session (its own calendar, holidays included), named from Athens: σήμερα / αύριο / τη Δευτέρα
function sessionDayLabel(next = health.next) {
  if (!next) return "άγνωστο πότε";
  const diff = Math.round((Date.parse(next.date) - Date.parse(dayIn("Europe/Athens"))) / 86400000);
  const weekday = new Date(next.date + "T12:00:00").toLocaleDateString("el-GR", { weekday: "long" });
  return diff <= 0 ? "σήμερα" : diff === 1 ? "αύριο" : articleThe(weekday) + " " + weekday;
}
// «τη Δευτέρα» but «την Τρίτη»: the final ν stays before a vowel and before κ, π, τ, ξ, ψ, μπ, ντ, γκ, τσ, τζ
const articleThe = (word) => /^([αεηιουωάέήίόύώκπτξψ]|μπ|ντ|γκ|τσ|τζ)/i.test(word) ? "την" : "τη";
const KOULIS_GR = { existing_account_exposure: "υπάρχουσα έκθεση", duplicate_symbol_proposal: "διπλή πρόταση",
  agent_direction_conflict: "αντίθετες κατευθύνσεις agents", market_state_against: "η αγορά κόντρα",
  unresolved_short_implementation_gates: "ανοιχτοί έλεγχοι για short", results_ahead: "αποτελέσματα μπροστά", shadow_only_strategy: "στρατηγική μόνο σε δοκιμή",
  portfolio_strategy_limit: "όριο θέσεων ανά στρατηγική" };
const shortDate = (iso) => iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : "—";

// The home page in one screen (owner 2027-01-01, design note docs/superpowers/specs/2027-01-01-...): one centred column.
function homeAlarm(run) {
  if (run.stalled || run.status === "interrupted") return "Το βραδινό σταμάτησε στη μέση";
  return run.status === "failed" ? "Το βραδινό απέτυχε" : "";
}
function homeWaits(w) {
  const items = w.items || [], unknown = w.unknown || [];
  const unread = unknown.length ? `<span class="muted">Δεν διαβάστηκαν: ${unknown.map(esc).join(", ")}</span>` : "";
  if (!items.length) return unread ? `<p>${unread}</p>` : `<p class="muted">Τίποτα δεν περιμένει εσένα</p>`;
  return `<p><span class="home-wait">${items.length === 1 ? "Περιμένει" : "Περιμένουν"} εσένα:</span> ${items.map((i) =>
    `<a href="${esc(i.href)}"${i.detail ? ` title="${esc(i.detail)}"` : ""}>${esc(i.text)}</a>`).join(", ")}</p>${unread ? `<p>${unread}</p>` : ""}`;
}
// the mean of the positions that closed in one session, since each was opened; the SPY's day stands apart (owner 2027-01-01)
function closedResult(day) {
  if (day.positions === 0) return `<p class="home-big">Δεν έκλεισε καμία θέση</p>`;
  const won = [[day.winners, "κέρδισε", "κέρδισαν"], [day.losers, "έχασε", "έχασαν"]].map(([n, single, many]) => `${orUnknown(n)} ${n === 1 ? single : many}`);
  const flat = day.with_result - day.winners - day.losers, unknown = day.positions - day.with_result;
  if (flat > 0) won.push(`${fmt(flat, 0)} στο μηδέν`);
  if (unknown > 0) won.push(`${fmt(unknown, 0)} άγνωστες`);
  return `<p class="home-hero ${tone(day.average_result_pct)}">${sgn(day.average_result_pct)}</p>
    <p class="muted">${day.positions === 1 ? "στη μία θέση που έκλεισε" : `μέσο στις ${orUnknown(day.positions)} θέσεις που έκλεισαν`}. ${won.join(", ")}.</p>`;
}
function homeResult(d) {
  const s = d.session || {}, day = s.day_result || {};
  if (!s.session_date) return `<p class="home-big">Καμία συνεδρία ακόμα</p>`;
  return `<p class="muted">Συνεδρία ${shortDate(s.session_date)}</p>${closedResult(day)}<p class="muted">Ο SPY εκείνη τη μέρα ${sgn(s.spy_open_to_close_pct)}.</p>`;
}
// one bar per session, oldest first: the mean of what closed, above or below zero; "?" when unknown, nothing when no position closed
function resultBars(days, tall, column) {
  const top = Math.max(0.01, ...days.map((h) => Math.abs(h.average_result_pct || 0)));
  const half = (h, up, v = h.average_result_pct) => v != null && (up ? v > 0 : v < 0) ? `<b data-hpx="${Math.max(2, Math.round(tall * Math.abs(v) / top))}"></b>` : up && v == null && h.closed !== 0 ? "?" : "";
  return `<span class="diverge">${days.map((h) => column(h, `<span class="up">${half(h, true)}</span><span class="down">${half(h, false)}</span>`)).join("")}</span>`;
}
const barSays = (h) => `${shortDate(h.session_date)}: ${h.closed === 0 ? "δεν έκλεισε καμία θέση" : sgn(h.average_result_pct)}`;
function barsCaption(days) {
  const ups = days.filter((h) => h.average_result_pct > 0).length, unknown = days.filter((h) => h.average_result_pct == null && h.closed !== 0).length;
  return `${days.length === 1 ? `${ups} από 1 συνεδρία` : `${fmt(ups, 0)} από τις ${fmt(days.length, 0)} συνεδρίες`} με κέρδος${unknown ? `, ${fmt(unknown, 0)} άγνωστο` : ""}`;
}
function homeBars(days) {
  if (!days.length) return "";
  return `<a class="home-bars" href="#/trading">${resultBars(days, 44, (h, bar) => `<span class="col" title="${barSays(h)}">${bar}</span>`)}
    <span class="home-caption">${barsCaption(days)}</span></a>`;
}
function homeFigures(held) {
  const near = (held.near_stop || [])[0], total = held.positions || 0;
  const missing = total - (held.with_result || 0);
  // no losing position with a known stop: safe only when every stop and result is known
  const [stop, note] = near ? [symbolLink(near.ticker), `πιο κοντά στο stop, ${fmt(near.room_pct, 2)} μον.`]
    : !total ? ["—", "κοντά στο stop"] : held.stop_unknown ? ["άγνωστο", "κοντά στο stop"] : ["καμία", "κοντά στο stop"];
  return `<div class="home-figures">
      <div><p class="home-n">${fmt(total, 0)}</p><p class="muted">ανοιχτές θέσεις</p></div>
      <div><p class="home-n ${tone(held.mean_pct)}">${total ? sgn(held.mean_pct) : "—"}</p><p class="muted">μέσο ως τώρα${missing ? `, ${fmt(missing, 0)} άγνωστες` : ""}</p></div>
      <div><p class="home-n">${stop}</p><p class="muted">${note}</p></div></div>`;
}
const TREND_SAYS = { up: "ανεβαίνει", down: "πέφτει", flat: "κινείται πλάγια", sideways: "κινείται πλάγια" };
const REWARDS_SAYS = { longs: "ευνοεί τα long", shorts: "ευνοεί τα short", both: "ευνοεί και τα long και τα short" };
const leansAgainst = (m) => {
  const ag = (m && m.agents_candidates) || {};
  return !!m && ((m.rewards === "shorts" && (ag.long || 0) > (ag.short || 0)) || (m.rewards === "longs" && (ag.short || 0) > (ag.long || 0)));
};
function homeMarket(m) {
  if (!m) return `<p class="muted">Η αγορά: άγνωστο</p>`;
  const ag = m.agents_candidates || {};
  const says = `${TREND_SAYS[m.trend] || "τάση άγνωστη"}, ${REWARDS_SAYS[m.rewards] || "τι ευνοεί άγνωστο"}`;
  const agents = ag.long == null && ag.short == null ? ""
    : ` Οι agents ${leansAgainst(m) ? "πάνε αντίθετα" : "προτείνουν"}: ${known(ag.long)} long, ${known(ag.short)} short.`;
  return `<p>Η αγορά στις ${shortDate(m.session)} ${says}.${agents}</p>`;
}
function homeJarvis(j) {
  const n = ((j && j.problem_lines) || []).length;
  return n ? `<p><a class="home-quiet" href="#/jarvis/wrong">Ο Jarvis βρήκε ${n === 1 ? "ένα πρόβλημα" : `${fmt(n, 0)} προβλήματα`}</a></p>` : "";
}

// The day in steps, on the Run page (from the home page, owner 2027-01-01)
function dayList(s, active) {
  const run = s.run || {};
  const rows = [
    [`${hhmm(run.started_at)}`, "Έρευνα", active ? "τρέχει τώρα" : run.finished_at ? `${(STATUS_GR[run.status] || ["άγνωστο"])[0].toLowerCase()} ${hhmm(run.finished_at)}` : "άγνωστο"],
    ["πρωί", "Jarvis και συζήτηση σε δοκιμή", "μετά την έρευνα"],
    [`15:00 ως ${nyToAthens(9, 0)}`, "Έλεγχος πριν το άνοιγμα", sessionDayLabel()],
    [nyToAthens(9, 35), "Εντολές paper", "09:35 Νέα Υόρκη"],
    [`μετά τις ${nyToAthens(16, 0)}`, "Αναφορά συνεδρίας και Jarvis", "μετά το κλείσιμο"]];
  return `<table><tbody>${rows.map(([time, what, note]) => `<tr><td class="num">${esc(time)}</td><td>${esc(what)}</td><td class="muted">${esc(note)}</td></tr>`).join("")}</tbody></table>`;
}

async function pageToday() {
  setActive("today");
  const d = await api("/api/today");
  const alarm = homeAlarm((d.status && d.status.run) || {});
  app.innerHTML = `<div class="home" data-read="${esc(d.generated_at)}"><h1 class="sr-only">Σήμερα</h1>
    <div>${alarm ? `<p><a class="home-alarm" href="#/run">${alarm}</a></p>` : ""}${homeWaits(d.waits || {})}</div>
    <div>${homeResult(d)}</div>
    ${homeBars((d.history || []).slice().reverse())}
    ${homeFigures(d.held || {})}
    <div>${homeMarket(d.market)}${homeJarvis(d.jarvis)}<p id="home-stale" class="home-alarm hidden"></p></div></div>`;
  applySizes();
}
// a refresh that failed is said: the figures on the screen are from an earlier reading
function homeStale() {
  const home = app.querySelector(".home"), line = document.getElementById("home-stale");
  if (!home || !line) return;
  line.textContent = `Δεν ανανεώνεται από τις ${hhmm(home.dataset.read)}`;
  line.classList.remove("hidden");
}

// ------------------------------------------------------------ Σύμβολα
// The list of symbols (owner 2027-01-01, design note 2027-01-01-control-center-symbols-list-design.md)
const COLUMNS = [["ticker", "Μετοχή", 1], ["giannis_score", "Giannis", -1, "num"], ["petros_score", "Petros", -1, "num"],
  ["yankos", "Yankos", 1], ["periklis", "Periklis", 1], ["result", "Θέση", 1, "num"]];
const GROUPS = [["all", "Όλες", () => true], ["held", "Τις κρατάμε", (r) => (r.held || []).length > 0], ["trader", "Υποψήφιες των traders", (r) => r.trader_candidate],
  ["petros", "Υποψήφιες του Petros", (r) => r.petros_candidate], ["review", "Περιμένουν έλεγχο κατηγορίας", (r) => r.in_review]];
const LIST_FRESH_MS = 5 * 60 * 1000;  // held positions change during the day
const score2 = (v) => v == null ? "άγνωστο" : v.toLocaleString("el-GR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const heldCell = (r) => r.held === null ? "άγνωστο" : r.held.map((v) => `<span class="${tone(v)}">${v == null ? "άγνωστο" : sgn(v)}</span>`).join("<br>");
const traderCell = (v) => `<td${/long|short/.test(v) ? "" : ` class="muted"`}>${esc(v)}</td>`;
async function pageScreener() {
  setActive("screener");
  const kept = state.symbols;
  if (!kept || (state.run && kept.run_id !== state.run) || Date.now() - kept.read_at > LIST_FRESH_MS) {
    app.innerHTML = `<p class="muted">Φόρτωση και έλεγχος της έρευνας… Η πρώτη φορά κρατά 10 με 20 δευτερόλεπτα.</p>`;
    const asked = location.hash, d = await api("/api/symbols" + (state.run ? "?run=" + encodeURIComponent(state.run) : ""));
    d.rows.forEach((r) => { const v = (r.held || []).filter((x) => x != null); r.result = v.length ? Math.min(...v) : null; });
    state.symbols = { ...d, read_at: Date.now() };
    if (location.hash !== asked) return;  // the owner moved on while it was loading
  }
  const data = state.symbols, f = state.filters;
  const sectors = [...new Set(data.rows.map((r) => r.sector_label).filter(Boolean))].sort((a, b) => a.localeCompare(b, "el"));
  const groups = GROUPS.map(([key, name, test]) => [key, name, key === "held" && !data.held_known ? null : data.rows.filter(test).length]).filter(([key, , n]) => key !== "review" || n);
  if (!groups.some(([key]) => key === f.group)) f.group = "all";
  if (!sectors.includes(f.sector_label)) f.sector_label = "";
  app.innerHTML = `<div class="symbols"><h1 class="sr-only">Σύμβολα</h1>
    <input id="q" type="search" aria-label="Αναζήτηση" placeholder="Σύμβολο ή εταιρεία" value="${esc(f.q || "")}">
    <div class="more-row">${groups.map(([key, name, n]) => `<button class="linklike ${key === "review" ? "waits" : ""}" data-group="${key}">${name} <span class="muted">${n === null ? "άγνωστο" : fmt(n, 0)}</span></button>`).join("")}
      <select id="sector" aria-label="Κλάδος"><option value="">Όλοι οι κλάδοι</option>${sectors.map((v) => `<option ${f.sector_label === v ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
    <table><thead><tr>${COLUMNS.map(([key, name, , cls]) => `<th class="${cls || ""}" data-col="${key}"><button data-sort="${key}">${name}<span aria-hidden="true"></span></button></th>`).join("")}</tr></thead><tbody id="rows"></tbody></table>
    <div class="pager"><button id="prev" class="linklike">Προηγούμενες</button><span id="page" class="muted" aria-live="polite"></span><button id="next" class="linklike">Επόμενες</button></div>
    <p class="home-caption">Έρευνα ${when(data.captured_at)}. Θέσεις ${data.held_date ? "από τη συνεδρία " + shortDate(data.held_date) : "άγνωστες"}.</p></div>`;
  const rowsBox = document.getElementById("rows");
  const render = () => {
    const q = (f.q || "").trim().toLowerCase(), { key, dir } = state.sort, test = GROUPS.find(([g]) => g === f.group)[2];
    const rows = data.rows.filter((r) => (!q || r.ticker.toLowerCase().includes(q) || String(r.company || "").toLowerCase().includes(q)) && test(r) && (!f.sector_label || r.sector_label === f.sector_label));
    // an unknown value goes last in both directions; a typed symbol comes first
    rows.sort((a, b) => (q && (b.ticker.toLowerCase() === q) - (a.ticker.toLowerCase() === q))
      || (a[key] == null) - (b[key] == null) || (a[key] > b[key] ? dir : a[key] < b[key] ? -dir : 0) || a.ticker.localeCompare(b.ticker));
    // as many rows as fit under the filters, with room for the pager
    const top = rowsBox.getBoundingClientRect().top + window.scrollY;
    const size = Math.max(5, Math.floor((window.innerHeight - top - 130) / 37)), pages = Math.max(1, Math.ceil(rows.length / size));
    state.page = Math.min(state.page, pages - 1);
    rowsBox.innerHTML = rows.slice(state.page * size, (state.page + 1) * size).map((r) => `<tr class="link" data-ticker="${esc(r.ticker)}">
      <td class="who" title="${esc(r.company)}"><a href="#/symbol/${encodeURIComponent(r.ticker)}">${esc(r.ticker)}</a> <span class="muted">${esc(r.company)}</span></td>
      <td class="num">${score2(r.giannis_score)}</td><td class="num">${score2(r.petros_score)}</td>${traderCell(r.yankos)}${traderCell(r.periklis)}<td class="num">${heldCell(r)}</td></tr>`).join("")
      || `<tr><td colspan="6" class="muted">Καμία μετοχή δεν ταιριάζει. Άλλαξε την αναζήτηση, την ομάδα ή τον κλάδο.</td></tr>`;
    document.getElementById("page").textContent = `${fmt(rows.length, 0)} ${rows.length === 1 ? "μετοχή" : "μετοχές"}, σελίδα ${fmt(state.page + 1, 0)} από ${fmt(pages, 0)}`;
    document.getElementById("prev").disabled = state.page === 0;
    document.getElementById("next").disabled = state.page >= pages - 1;
    app.querySelectorAll("[data-group]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.group === f.group)));
    app.querySelectorAll("th[data-col]").forEach((th) => {
      const on = th.dataset.col === key;
      th.setAttribute("aria-sort", !on ? "none" : dir > 0 ? "ascending" : "descending");
      th.querySelector("span").textContent = !on ? "" : dir > 0 ? " ▲" : " ▼";
    });
  };
  const change = (act) => { act(); state.page = 0; render(); };
  document.getElementById("q").addEventListener("input", (e) => change(() => { f.q = e.target.value; }));
  document.getElementById("sector").addEventListener("change", (e) => change(() => { f.sector_label = e.target.value; }));
  app.querySelectorAll("[data-group]").forEach((b) => b.addEventListener("click", () => change(() => { f.group = b.dataset.group; })));
  app.querySelectorAll("[data-sort]").forEach((b) => b.addEventListener("click", () => change(() => {
    const key = b.dataset.sort;
    state.sort = { key, dir: state.sort.key === key ? -state.sort.dir : COLUMNS.find(([c]) => c === key)[2] };
  })));
  document.getElementById("prev").addEventListener("click", () => { state.page--; render(); });
  document.getElementById("next").addEventListener("click", () => { state.page++; render(); });
  rowsBox.addEventListener("click", (e) => { const tr = e.target.closest("tr[data-ticker]"); if (tr) location.hash = "#/symbol/" + encodeURIComponent(tr.dataset.ticker); });
  render();
}

// ------------------------------------------------------------ Σύμβολο
function chart(history) {
  const setups = [...(history.setups || [])].reverse();
  const petros = [...(history.petros || [])].reverse();
  const series = [
    { cls: "var(--accent)", points: setups.filter((s) => s.baseline_price != null).map((s) => [s.observed_at, s.baseline_price]) },
    { cls: "var(--bad)", points: setups.filter((s) => s.giannis_score != null).map((s) => [s.observed_at, s.giannis_score]) },
    { cls: "var(--violet)", points: petros.filter((s) => s.petros_score != null).map((s) => [s.source_run_timestamp, s.petros_score]) },
  ].filter((s) => s.points.length > 1);
  if (!series.length) return `<p class="muted small">Δεν υπάρχει αρκετό ιστορικό για γράφημα.</p>`;
  const times = series.flatMap((s) => s.points.map((p) => new Date(p[0]).getTime())).filter((t) => !isNaN(t));
  const t0 = Math.min(...times), t1 = Math.max(...times) || t0 + 1;
  const W = 800, H = 180, P = 24;
  const paths = series.map((s) => {
    const vals = s.points.map((p) => Number(p[1])); const lo = Math.min(...vals), hi = Math.max(...vals) || lo + 1;
    const d = s.points.map((p, i) => {
      const x = P + ((new Date(p[0]).getTime() - t0) / ((t1 - t0) || 1)) * (W - 2 * P);
      const y = H - P - ((Number(p[1]) - lo) / ((hi - lo) || 1)) * (H - 2 * P);
      return (i ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
    }).join(" ");
    return `<path d="${d}" fill="none" stroke="${s.cls}" stroke-width="2"/>`;
  }).join("");
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${paths}
    <text x="${P}" y="${H - 6}">${esc(new Date(t0).toLocaleDateString("el-GR"))}</text>
    <text x="${W - P}" y="${H - 6}" text-anchor="end">${esc(new Date(t1).toLocaleDateString("el-GR"))}</text></svg>
    <div class="legend"><span><i class="lg-price"></i>τιμή αναφοράς</span><span><i class="lg-giannis"></i>βαθμός Γιάννη</span><span><i class="lg-petros"></i>βαθμός Πέτρου</span>
    <span>(κάθε γραμμή στη δική της κλίμακα)</span></div>`;
}
const INSTRUMENT_GR = { warrant: "Warrant", preferred: "Προνομιούχος", unit: "Unit", right: "Δικαίωμα" };
const LINK_METHOD_GR = { sec_cik: "ίδιος αριθμός SEC (CIK)", ticker_and_issuer_name: "ticker και όνομα εκδότη" };
const LINK_REASON_GR = {
  no_listed_common_stock_with_same_cik: "ο εκδότης δεν έχει εισηγμένη κοινή μετοχή",
  no_sec_identity_and_no_matching_listed_parent: "δεν βρέθηκε ούτε στη SEC ούτε εισηγμένη μητρική με ίδιο όνομα",
  ambiguous_parent: "ταιριάζουν περισσότερες από μία μητρικές",
};
const LANE_GR = { etf_lane: "ETF/funds", spac_lane: "SPAC", issuer_card: "τίτλοι εκδότη" };
function laneCard(lane) {
  if (!lane) return "";
  if (lane.lane === "issuer_card") return "";  // shown by the "Συνδεδεμένοι τίτλοι" card
  const text = lane.lane === "spac_lane"
    ? "SPAC (εταιρεία-κέλυφος): ανήκει στη δική του κατηγορία και δεν σαρώνεται στο κεντρικό run. Αν ολοκληρώσει συγχώνευση και μπει στη λίστα εταιρειών της SEC, περνά αυτόματα στην έρευνα εταιρειών."
    : "ETF/fund: ανήκει στη δική του κατηγορία και δεν σαρώνεται στο κεντρικό run, που ασχολείται μόνο με εταιρείες.";
  const mergers = (lane.merger_filings || []).length
    ? `<p>${pill("κατέθεσε έγγραφα συγχώνευσης", "warn")} ${lane.merger_filings.map((f) => `${esc(f.form)} ${esc(f.filed_date)}`).join(", ")}</p>`
    : lane.lane === "spac_lane" ? `<p class="small muted">Καμία κατάθεση συγχώνευσης στις τελευταίες 30 ημέρες του ημερολογίου SEC.</p>` : "";
  return `<div class="card"><p>${pill(LANE_GR[lane.lane] || lane.lane, "info")} <span class="small muted">${esc(text)}</span></p>${mergers}</div>`;
}
const symbolLink = (t) => `<a href="#/symbol/${encodeURIComponent(t)}">${esc(t)}</a>`;
function instrumentsCard(info) {
  if (!info || (!info.link && !(info.children || []).length)) return "";
  const link = info.link;
  const own = !link ? "" : link.status === "linked"
    ? `<p>${esc(INSTRUMENT_GR[link.instrument_type] || link.instrument_type)} της εταιρείας <b>${symbolLink(link.parent_ticker)}</b>
       <span class="muted small">(σύνδεση: ${esc(LINK_METHOD_GR[link.method] || link.method)}${(link.evidence.alternatives || []).length ? " · άλλες κατηγορίες μετοχών: " + link.evidence.alternatives.map(symbolLink).join(", ") : ""})</span></p>`
    : `<p>${pill("μητρική άγνωστη", "warn")} <span class="small muted">${esc(LINK_REASON_GR[link.reason] || link.reason)}</span></p>`;
  const children = (info.children || []).length ? `<div class="table-wrap"><table><thead><tr><th>Σύμβολο</th><th>Τύπος</th><th>Όνομα</th></tr></thead><tbody>
    ${info.children.map((c) => `<tr><td>${symbolLink(c.ticker)}</td><td>${esc(INSTRUMENT_GR[c.instrument_type] || c.instrument_type)}</td><td class="small">${esc(c.name)}</td></tr>`).join("")}
    </tbody></table></div>` : "";
  return `<div class="card"><h2>Συνδεδεμένοι τίτλοι</h2>${own}${children}</div>`;
}
// One stock in one screen (owner 2027-01-01, design note docs/superpowers/specs/2027-01-01-control-center-symbol-page-design.md):
// what each agent says, the server's words (symbol_summary.py); everything else opens with a click.
const money = (v) => {
  if (v === null || v === undefined) return "άγνωστο";
  const a = Math.abs(v), [n, unit] = a >= 1e9 ? [v / 1e9, " δισ."] : a >= 1e6 ? [v / 1e6, " εκατ."] : [v, ""];
  return (n < 0 ? "−" : "") + fmt(Math.abs(n), unit ? 1 : 0) + unit;
};
const dollars = (v) => fmt(v, Math.abs(v) < 100 ? 2 : 0);  // a 12-dollar stock needs its cents
const SIGNAL_SAYS = { candidate: "Υποψήφια", watch: "Παρακολουθεί" };
function symbolHeld(held) {
  if (!held || !held.positions) return `<p class="muted">Άγνωστο αν την κρατάμε</p>`;
  const day = held.session_date ? `<span class="muted">(${shortDate(held.session_date)})</span>` : "";
  if (!held.positions.length) return `<p class="muted">Δεν την κρατάμε ${day}</p>`;
  return held.positions.map((p) => `<p>Την κρατάμε: ${esc(cap(p.agent))}, ${known(p.direction)}, <b class="${tone(p.result_pct)}">${sgn(p.result_pct)}</b>,
    συνεδρία ${known(p.sessions_held)} από ${known(p.horizon_sessions)}, stop ${p.stop_pct == null ? "άγνωστο" : fmt(p.stop_pct, 2) + "%"} ${day}</p>`).join("");
}
function symbolSummary(s) {
  const val = s.valuation || {}, usd = val.currency === "USD" ? " $" : "";
  const price = val.base == null ? "Χωρίς αποτίμηση" : `Τιμή ${val.price == null ? "άγνωστη" : dollars(val.price) + " $"}, αξία ${dollars(val.base)}${usd} (υπολογισμός, όχι πρόβλεψη)`;
  const why = (a) => a.agent === "Petros" ? [a.why, price].filter(Boolean).join(". ") : a.why;
  const unknown = s.unknown || [], shown = unknown.slice(0, 4);
  return `<div class="says" role="table" aria-label="Τι λέει κάθε agent">${s.agents.map((a) => `<div role="row"><span role="cell" class="muted">${esc(a.agent)}</span>
      <b role="cell">${esc(a.verdict)}</b><span role="cell" class="num">${a.score == null ? "" : score2(a.score)}</span><span role="cell" class="muted">${esc(why(a))}</span></div>`).join("")}</div>
    <div><div class="home-figures four">${s.figures.map((f) => `<div><p class="home-n ${f.value < 0 ? "neg" : ""}">${money(f.value)}</p><p class="muted">${esc(f.label)}</p></div>`).join("")}</div>
      ${s.currency === "USD" || s.figures.every((f) => f.value == null) ? "" : `<p class="home-caption">${s.currency ? `Η εταιρεία δίνει στοιχεία σε ${esc(s.currency)}` : "Νόμισμα άγνωστο"}</p>`}</div>
    ${unknown.length ? `<p class="muted" title="${esc(unknown.join(", "))}">Άγνωστο: ${shown.map(esc).join(", ")}${unknown.length > shown.length ? ` και ${fmt(unknown.length - shown.length, 0)} ακόμη` : ""}</p>` : ""}`;
}
// the range of Petros's value with today's price on it (SVG attributes: the page's policy refuses inline styles)
function valuationPanel(r, val) {
  if (!val || val.base == null) return `<p class="muted">Δεν υπάρχει αποτίμηση σε αυτή την έρευνα.</p>`;
  const usd = val.currency === "USD" ? " $" : "", points = [val.low, val.base, val.high, val.price].filter((v) => v != null);
  const lo = Math.min(...points), hi = Math.max(...points), x = (v) => (30 + 540 * (v - lo) / ((hi - lo) || 1)).toFixed(1);
  const label = (v, y, text, cls = "") => v == null ? "" : `<text x="${x(v)}" y="${y}" class="${cls}" text-anchor="${x(v) < 90 ? "start" : x(v) > 510 ? "end" : "middle"}">${text}</text>`;
  const d = (r.petros || {}).deterministic_valuation || {}, implied = (d.reverse_dcf || {}).implied_fcf_growth, mc = d.monte_carlo || {};
  const row = (name, v, unit = usd) => `<dt>${name}</dt><dd>${v == null ? "άγνωστο" : dollars(v) + unit}</dd>`;
  return `<svg class="value-scale" viewBox="0 0 600 84" role="img" aria-label="Εύρος αξίας από ${fmt(val.low, 0)} έως ${fmt(val.high, 0)}, βασική ${fmt(val.base, 0)}, τιμή ${val.price == null ? "άγνωστη" : fmt(val.price, 0)}">
      ${val.low != null && val.high != null ? `<rect x="${x(val.low)}" y="38" width="${(x(val.high) - x(val.low)).toFixed(1)}" height="8" rx="4" class="span"/>` : ""}
      <line x1="${x(val.base)}" x2="${x(val.base)}" y1="30" y2="54" class="base"/>${val.price == null ? "" : `<circle cx="${x(val.price)}" cy="42" r="8" class="price"/>`}
      ${label(val.price, 20, `τιμή ${val.price == null ? "" : dollars(val.price)}`)}${label(val.base, 74, `αξία ${dollars(val.base)}`, "soft")}</svg>
    <dl class="kv">${row("Τιμή στην έρευνα", val.price, " $")}${row("Κακό σενάριο", val.low)}${row("Βασικό σενάριο", val.base)}${row("Καλό σενάριο", val.high)}
      ${row("Σύγκριση με όμοιες εταιρείες", ((d.peer_multiples || {}).values || {}).pe_fair_value)}
      <dt>Στις πιο πολλές δοκιμές</dt><dd>${mc.p10 == null || mc.p90 == null ? "άγνωστο" : `${dollars(mc.p10)} έως ${dollars(mc.p90)}${usd}`}</dd>
      <dt>Ανάπτυξη που προεξοφλεί η τιμή</dt><dd>${implied == null ? "άγνωστο" : sgn(implied * 100, 1) + " τον χρόνο"}</dd></dl>
    <p class="muted small">Τα σενάρια στηρίζονται σε γενικές παραδοχές, ίδιες για όλες τις εταιρείες. Δεν είναι πρόβλεψη.</p>`;
}
function businessPanel(c) {
  const quotes = (title, list) => (list || []).length ? `<h3 class="gap">${title}</h3>${list.map((q) => `<p class="quote" lang="en">${esc(q.text || q)}</p>`).join("")}` : "";
  const kpis = Object.values((c || {}).sector_kpis || {}).flatMap((k) => (k && k.statements) || []);
  const text = !c ? "" : quotes("Από πού έρχονται τα έσοδα", c.revenue_drivers) + quotes("Τι κοστίζει", c.cost_drivers) + quotes("Ανταγωνισμός", c.competitive_position)
    + quotes("Δείκτες του κλάδου", kpis) + quotes("Κίνδυνοι της εταιρείας", c.company_specific_risks) + quotes("Κίνδυνοι του κλάδου", c.industry_risks);
  return text ? `<p class="muted small">Αποσπάσματα από τις εκθέσεις της εταιρείας, όπως είναι γραμμένα.</p>${text}` : `<p class="muted">Δεν υπάρχουν αποσπάσματα από εκθέσεις για αυτή την εταιρεία.</p>`;
}
function historyPanel(h) {
  const all = h.signals || [], fits = all.filter((x) => x.signal_verdict !== "reject");
  return `${chart(h)}
    <h3 class="gap">Τι έλεγαν οι traders</h3>
    ${all.length ? `<p class="muted small">Στις ${fmt(all.length, 0)} τελευταίες εγγραφές, οι ${fmt(all.length - fits.length, 0)} έλεγαν ότι η στρατηγική δεν ταιριάζει και δεν φαίνονται εδώ.</p>` : ""}
    ${all.length && !fits.length ? "" : rowsTable(fits, [{ label: "Trader", html: (x) => esc(cap(x.agent_name)) }, { label: "Έρευνα", html: (x) => when(x.source_run_timestamp) },
      { label: "Γνώμη", html: (x) => esc(SIGNAL_SAYS[x.signal_verdict] || x.signal_verdict || "άγνωστο") },
      { label: "Κατεύθυνση", html: (x) => x.trade_direction === "flat" ? "—" : known(x.trade_direction) }, { label: "Βαθμός", num: true, html: (x) => fmt(x.signal_score) }])}
    <h3 class="gap">Πού πήγε η τιμή μετά από κάθε έρευνα</h3>
    ${rowsTable((h.outcomes || []).slice(-30).reverse(), [{ label: "Ημερομηνία", html: (o) => known(o.price_session_date) }, { label: "Μέρες μετά", num: true, html: (o) => fmt(o.horizon_days, 0) },
      { label: "Τιμή", num: true, html: (o) => fmt(o.price, 2) }, { label: "Απόδοση", num: true, html: (o) => signed(o.return_pct) }])}`;
}
function everythingPanel(r) {
  const traders = (list) => (list || []).filter(Boolean).map((t) => kv(t)).join("<hr>") || `<p class="muted small">Καμία απόφαση σε αυτή την έρευνα.</p>`;
  const card = (title, body) => `<details class="raw"><summary>${title}</summary>${body}</details>`;
  return `<p class="muted small">Όπως τα έγραψαν οι agents, με τα δικά τους ονόματα.</p>${card("Babis", kv(r.babis))}${card("Giannis", kv(r.giannis))}${card("Petros", kv(r.petros))}
    ${card("Τομεακός agent", kv(r.sector_context))}${card("Yankos", traders((r.other_agents || {}).yankos))}${card("Periklis", traders((r.other_agents || {}).periklis))}${card("Βαθιά έρευνα", kv(r.deep_research))}`;
}
function categoryPanel(c) {
  const says = c.status === "approved_provisional" ? "επιβεβαιωμένη" : c.status === "provisional" ? "προσωρινή" : c.status || "άγνωστο";
  return `<p>${(c.path || []).map((n) => `<a href="#/sectors/${encodeURIComponent(n.id)}">${esc(n.label)}</a>`).join(" › ") || "Χωρίς κατηγορία"} <span class="muted">(${esc(says)})</span></p>
    <div id="fix"><p class="small muted">Η αλλαγή περνά από τον έλεγχο του Babis, μαζί με την αιτιολογία σου, και αναιρείται αν χρειαστεί.</p>
      <div class="actions"><select id="fix-node" aria-label="Νέα κατηγορία"><option value="">Διάλεξε κατηγορία…</option></select><button id="fix-apply" class="primary">Αλλαγή κατηγορίας</button>
        ${c.node_id ? `<button id="fix-confirm" class="good">Η τωρινή είναι σωστή</button>` : ""}</div>
      <textarea id="fix-note" aria-label="Αιτιολογία" placeholder="Σύντομη αιτιολογία (υποχρεωτική)"></textarea></div>`;
}
async function pageSymbol(ticker) {
  setActive("screener");
  app.innerHTML = `<p class="muted">Φόρτωση ${esc(ticker)}… Η πρώτη φορά κρατά 10 με 20 δευτερόλεπτα.</p>`;
  const asked = location.hash;
  const d = await api("/api/symbol/" + encodeURIComponent(ticker) + (state.run ? "?run=" + encodeURIComponent(state.run) : ""));
  if (location.hash !== asked) return;  // the owner moved on while it was loading
  const r = d.record, c = d.classification || {}, s = d.summary || { agents: [], figures: [] };
  const path = c.path || [], ends = path.length > 1 ? [path[0], path[path.length - 1]] : path;
  const panels = [...(r ? [["value", "Αποτίμηση", () => valuationPanel(r, s.valuation)], ["business", "Επιχείρηση", () => businessPanel(r.sector_context)]] : []),
    ["history", "Ιστορικό", () => historyPanel(d.history || {})], ...(r ? [["all", "Όλα τα στοιχεία", () => everythingPanel(r)]] : []),
    ...(["equity_candidate", "adr_candidate"].includes(c.instrument_type) ? [["category", "Διόρθωση κατηγορίας", () => categoryPanel(c)]] : [])];
  app.innerHTML = `<div class="crumbs"><a href="#/screener">Σύμβολα</a> › ${esc(d.ticker)}</div>
    <div class="home symbol"><div><h1>${esc(d.ticker)}</h1>${r && r.company ? `<p>${esc(r.company)}</p>` : ""}
        <p class="muted">${ends.map((n) => `<a href="#/sectors/${encodeURIComponent(n.id)}">${esc(n.label)}</a>`).join(", ") || (r ? "Χωρίς κατηγορία" : "")}</p>
        ${c.in_review ? `<p><a class="home-wait" href="#/review">Περιμένει έλεγχο κατηγοριοποίησης</a></p>` : ""}</div>
      <div>${symbolHeld(s.held)}</div>
      ${r ? symbolSummary(s) : `<p>Δεν έχει ανάλυση εταιρείας σε αυτή την έρευνα.</p>`}
      <div><div class="more-row">${panels.map(([key, name]) => `<button class="linklike" data-panel="${key}" aria-expanded="false" aria-controls="symbol-panel">${name}</button>`).join("")}</div>
        <p class="home-caption">Έρευνα ${when(d.captured_at)}</p></div></div>
    <div id="symbol-panel" class="card symbol-panel hidden"></div>
    <div class="symbol-panel">${laneCard(d.lane)}${instrumentsCard(d.instruments)}</div>`;
  const box = document.getElementById("symbol-panel"), buttons = [...app.querySelectorAll("[data-panel]")];
  buttons.forEach((b) => b.addEventListener("click", () => {
    const open = b.getAttribute("aria-expanded") !== "true";
    buttons.forEach((x) => x.setAttribute("aria-expanded", String(x === b && open)));
    box.classList.toggle("hidden", !open);
    if (!open) return;
    const [key, name, draw] = panels.find(([k]) => k === b.dataset.panel);
    box.innerHTML = `<h2>${name}</h2>${draw()}`;
    if (key === "category") wireCategory(d, c);
    box.scrollIntoView({ block: "nearest" });
  }));
}
async function wireCategory(d, c) {
  const send = async (decision, node) => {
    const note = document.getElementById("fix-note").value.trim();
    if (!note) { toast("Γράψε μια σύντομη αιτιολογία πρώτα.", true); return; }
    if (decision === "choose" && !node) { toast("Διάλεξε κατηγορία.", true); return; }
    try {
      const res = await post("/api/actions/review-decision", { venue_code: c.venue_code, ticker: d.ticker, decision, node, note });
      toast(`${res.ticker}: εφαρμόστηκε (batch ${res.batch_id}).`); state.symbols = null; pageSymbol(d.ticker); refreshHealth();
    } catch (e) { toast("Δεν εφαρμόστηκε: " + e.message, true); }
  };
  document.getElementById("fix-apply").addEventListener("click", () => send("choose", document.getElementById("fix-node").value));
  document.getElementById("fix-confirm")?.addEventListener("click", () => send("confirm", null));
  try { state.taxonomy = state.taxonomy || await api("/api/taxonomy"); }
  catch (e) { toast("Οι κατηγορίες δεν διαβάστηκαν: " + e.message, true); return; }
  document.getElementById("fix-node")?.insertAdjacentHTML("beforeend", state.taxonomy.nodes.map((n) => `<option value="${esc(n.id)}" ${n.id === c.node_id ? "selected" : ""}>${"· ".repeat(n.level - 1)}${esc(n.label)}</option>`).join(""));
}

// ------------------------------------------------------------ shared by the pages below (owner 2027-01-01)
// One sentence with the substance, a few lines, everything else one click away.
const line = (left, title, right, body) => {
  const inside = `<span class="muted">${left}</span><span>${title}</span><span class="line-side">${right || ""}</span>`;
  return body ? `<details class="line"><summary>${inside}</summary><div class="line-body">${body}</div></details>` : `<div class="line still"><div class="line-in">${inside}</div></div>`;
};
const panelButtons = (panels) => `<div class="more-row">${Object.entries(panels).map(([key, [name]]) =>
  `<button class="linklike" data-panel="${key}" aria-expanded="false" aria-controls="page-panel">${name}</button>`).join("")}</div><section id="page-panel" class="card hidden"></section>`;
function wirePanels(panels, open, wired) {
  const box = document.getElementById("page-panel"), buttons = [...app.querySelectorAll("[data-panel]")];
  const show = (key) => {
    open = key;
    box.classList.toggle("hidden", !key);
    box.innerHTML = key ? `<h2>${panels[key][0]}</h2>${panels[key][1]()}` : "";
    buttons.forEach((b) => b.setAttribute("aria-expanded", String(b.dataset.panel === key)));
    if (key && wired) wired(box, key);
    applySizes(box);
  };
  buttons.forEach((b) => b.addEventListener("click", () => {
    show(open === b.dataset.panel ? null : b.dataset.panel);
    if (open) box.scrollIntoView({ block: "nearest" });
  }));
  show(panels[open] ? open : null);
}
const countTabs = (tabs, picked, label) => `<div class="report-tiles tabs" role="group" aria-label="${label}">${tabs.map(([key, n, name]) =>
  `<button data-tab="${key}" aria-pressed="${key === picked}"><b>${fmt(n, 0)}</b><span class="muted">${name}</span></button>`).join("")}</div>`;
// a tab redraws the whole page from what was already read: the keyboard stays on the tab he pressed
function wireTabs(pick) {
  app.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => { pick(b.dataset.tab); app.querySelector(`[data-tab="${b.dataset.tab}"]`)?.focus({ preventScroll: true }); }));
}

// ------------------------------------------------------------ Τομείς
async function pageSectors(nodeId) {
  setActive("sectors");
  const d = await api("/api/sectors");
  const byId = new Map(d.nodes.map((n) => [n.id, n])), node = nodeId ? byId.get(nodeId) : null;
  if (nodeId && !node) { app.innerHTML = `<div class="page"><p class="home-big">Δεν υπάρχει αυτή η κατηγορία</p><p class="page-head"><a href="#/sectors">Όλοι οι τομείς</a></p></div>`; return; }
  const kids = d.nodes.filter((n) => (n.parent || "") === (node ? node.id : "")).sort((a, b) => b.total - a.total);
  const most = Math.max(1, ...kids.map((n) => n.total)), all = node ? node.total : kids.reduce((sum, n) => sum + n.total, 0);
  const path = [];
  for (let n = node && byId.get(node.parent); n; n = byId.get(n.parent)) path.unshift(n);
  const rows = kids.map((n) => `<a class="sector-row" href="#/sectors/${encodeURIComponent(n.id)}"><span>${esc(n.label)}</span>
    <span class="meter run"><div data-w="${(100 * n.total / most).toFixed(1)}"></div></span><span class="num">${fmt(n.total, 0)}</span>
    <span class="home-wait">${n.in_review ? `${fmt(n.in_review, 0)} για έλεγχο` : ""}</span></a>`).join("");
  const general = node && kids.length ? node.total - kids.reduce((sum, n) => sum + n.total, 0) : 0;
  const approved = node ? node.approved : kids.reduce((sum, n) => sum + n.approved, 0);
  const members = node ? await api("/api/sector/" + encodeURIComponent(node.id)) : null;
  const panels = node ? { names: ["Οι μετοχές", () => `<p class="tickers">${members.tickers.map((t) => symbolLink(t)).join(" ") || "Καμία."}</p>`] } : {};
  app.innerHTML = `<div class="page"><div class="page-head">
      ${node ? `<p><a href="#/sectors">Τομείς</a>${path.map((n) => ` › <a href="#/sectors/${encodeURIComponent(n.id)}">${esc(n.label)}</a>`).join("")}</p>` : ""}
      <h1 class="${node ? "" : "sr-only"}">${node ? esc(node.label) : "Τομείς"}</h1>
      <p class="home-big">${fmt(all, 0)} ${all === 1 ? "εταιρεία" : "εταιρείες"}${node ? "" : ` σε ${fmt(kids.length, 0)} τομείς`}</p>
      <p class="muted">${fmt(approved, 0)} με εγκεκριμένη κατηγορία${general > 0 ? `, ${fmt(general, 0)} χωρίς πιο ειδική` : ""}${!node && d.unknown ? `, ${fmt(d.unknown, 0)} ακόμα χωρίς κατηγορία` : ""}.</p></div>
    <div class="sector-rows">${rows}</div>${node ? panelButtons(panels) : ""}</div>`;
  if (node) wirePanels(panels, kids.length ? null : "names");
  applySizes();
}

// ------------------------------------------------------------ Agents
// What each one does, in the words of PIPELINE_OVERVIEW.md's role table.
const AGENT_ROLES = [["babis", "Babis", "Βρίσκει τις εταιρείες και διαλέγει ποιες θα αναλυθούν"],
  ["", "Τομείς", "Κοιτάζουν κάθε εταιρεία με τα μέτρα του κλάδου της"], ["giannis", "Giannis", "Βαθμολογεί τα οικονομικά από τα στοιχεία της SEC"],
  ["petros", "Petros", "Βγάζει την τελική γνώμη και την αποτίμηση"], ["yankos", "Yankos", "Trader για μικρή διάρκεια"],
  ["periklis", "Periklis", "Trader για μεγαλύτερη διάρκεια"], ["sokratis", "Sokratis", "Δάσκαλος: μαθήματα και προτάσεις στους traders"],
  ["miltos", "Miltos", "Επιβεβαιώνει την είσοδο στο 15λεπτο"], ["koulis", "Koulis", "Κρατά τα όρια ρίσκου του χαρτοφυλακίου"],
  ["thymios", "Thymios", "Ελέγχει ότι κάθε εντολή είναι σωστά γραμμένη"], ["jarvis", "Jarvis", "Ελέγχει ότι όλα έτρεξαν και σου φέρνει προτάσεις"]];
const QUEUE_GR = { sector_context_local_evidence_review_required: "μένει έλεγχος στοιχείων", sector_context_sec_ir_review_required: "μένει έλεγχος στοιχείων SEC",
  unresolved_analysis_complete: "αναλύθηκαν", unresolved_analysis_review_required: "θέλουν έλεγχο", removed_non_corporate_instrument: "δεν είναι εταιρείες" };
const TASK_GR = { fundamental_synthesis: "Σύνθεση", fundamental_only_synthesis: "Μόνο θεμελιώδη" };
const MODEL_STATE_GR = { candidate: "υποψήφιο", shadow: "σε δοκιμή", champion: "σε χρήση", rejected: "απορρίφθηκε" };
const agentName = (id) => (AGENT_ROLES.find(([key]) => key && key === id) || [])[1] || id || "άγνωστο";
async function pageAgents() {
  setActive("agents");
  const [d, tax] = await Promise.all([api("/api/agents"), state.taxonomy ? Promise.resolve(state.taxonomy) : api("/api/taxonomy")]);
  state.taxonomy = tax;
  const sectorGr = (id) => id === "sector_unresolved_classification" ? "Χωρίς σίγουρη κατηγορία" : !id ? "Εκτός τομέων" : (tax.nodes.find((n) => "sector_" + n.id === id) || {}).label || id;
  const a = d.audit || {}, counts = a.status_counts || {}, checked = Object.values(counts).reduce((sum, n) => sum + n, 0);
  const learn = new Map(d.learning.map((r) => [r.agent_id, r])), sectors = d.registered.filter((r) => r.agent_type === "sector_research").length;
  const models = new Map();
  d.models.forEach((m) => {  // newest first: the first of a group is its latest
    const key = [m.agent_id, m.task_id, m.state].join("|");
    if (!models.has(key)) models.set(key, { ...m, n: 0 });
    models.get(key).n += 1;
  });
  const panels = {
    learning: ["Τι έχουν μαζέψει", () => rowsTable(d.learning, [{ label: "Agent", html: (r) => esc(agentName(r.agent_id)) }, { label: "Παρατηρήσεις", num: true, html: (r) => orUnknown(r.episodes) },
      { label: "Με γνωστό αποτέλεσμα", num: true, html: (r) => orUnknown(r.outcomes) }, { label: "Τελευταία", html: (r) => when(r.last_recorded) }]) +
      (d.learning_counted_at ? `<p class="muted small">Μετρήθηκαν ${when(d.learning_counted_at)}. Τα αποτελέσματα των traders είναι στο <a href="#/trading">Ιστορικό συνεδριών</a>.</p>` : "")],
    queues: ["Δουλειά των τομέων", () => rowsTable(d.queues, [{ label: "Τομέας", html: (r) => esc(sectorGr(r.agent_id)) }, { label: "Εταιρείες", num: true, html: (r) => orUnknown(r.items) },
      { label: "Κατάσταση", html: (r) => esc(QUEUE_GR[r.status] || r.status || "άγνωστο") }])],
    models: ["Μοντέλα", () => rowsTable([...models.values()], [{ label: "Agent", html: (r) => esc(agentName(r.agent_id)) }, { label: "Εργασία", html: (r) => esc(TASK_GR[r.task_id] || r.task_id) },
      { label: "Κατάσταση", html: (r) => esc(MODEL_STATE_GR[r.state] || r.state || "άγνωστο") }, { label: "Εκδόσεις", num: true, html: (r) => fmt(r.n, 0) },
      { label: "Τελευταία", html: (r) => when(r.updated_at) }, { label: "Γραμμές", num: true, html: (r) => orUnknown(r.training_rows) }])],
  };
  const head = !a.status ? "Ο έλεγχος των agents δεν διαβάστηκε" : a.status !== "pass" ? "Ο έλεγχος των agents δεν πέρασε"
    : checked ? `${fmt(counts.pass || 0, 0)} από ${fmt(checked, 0)} agents πέρασαν τον έλεγχο` : "Ο έλεγχος των agents πέρασε";
  app.innerHTML = `<div class="page"><div class="page-head"><h1 class="sr-only">Agents</h1><p class="home-big ${a.status && a.status !== "pass" ? "neg" : ""}">${head}</p>
      <p class="muted">${a.generated_at ? `Μετά την έρευνα, ${when(a.generated_at)}. Ελέγχονται όσοι δουλεύουν τη νύχτα.` : "Γράφεται στο τέλος κάθε έρευνας."}</p></div>
    <div class="lines">${AGENT_ROLES.map(([id, name, role]) => line(`<b class="who">${name}</b>`, role, id ? learn.has(id) ? `${fmt(learn.get(id).episodes, 0)} παρατηρήσεις` : "" : sectors ? `${fmt(sectors, 0)} agents` : "άγνωστο")).join("")}</div>
    ${panelButtons(panels)}</div>`;
  wirePanels(panels, null);
}

// ------------------------------------------------------------ Έλεγχος κατηγοριοποίησης
const REASON_GR = { no_two_sources_agree: "Δεν συμφωνούν δύο πηγές", would_contradict_prior_approval: "Αντιφάσκει με προηγούμενη έγκριση",
  probable_spac_needs_second_signal: "Πιθανό SPAC, θέλει δεύτερη ένδειξη" };
const SOURCE_GR = { directory: "Κατάλογος Nasdaq", profile: "Προφίλ FMP", sec: "SEC SIC", description: "Περιγραφή (Ollama, συμβουλευτικά)" };
// The desk in three lanes (owner 2026-11-18): a strong suggestion, a weak one, none. In a lane with a suggestion the
// symbols are grouped by what Jarvis proposes; the owner unticks what does not fit and accepts the rest. Every symbol
// still goes through the same governed, reversible decision (one batch each, one line in the action log).
const LANE_INFO = {
  strong: ["Ισχυρή πρόταση Jarvis", "η πρόταση στηρίζεται σε συμφωνία πηγών"],
  weak: ["Αδύναμη πρόταση Jarvis", "μία μόνο πηγή, ή παλιά έγκρισή σου με την οποία δύο πηγές διαφωνούν: ρίξε μια ματιά στη λίστα"],
  none: ["Χωρίς πρόταση", "θέλουν εσένα, ένα ένα"],
};
const laneOf = (i) => !(i.suggestion && i.suggestion.decision) ? "none" : i.suggestion.confidence === "strong" ? "strong" : "weak";
const votesLine = (i) => [...i.votes, ...i.advisory_votes].map((v) => `${SOURCE_GR[v.source] || v.source}: ${v.label || v.node}`).join(" · ") || "καμία πηγή";

function reviewCards(container, items, ctx) {
  container.innerHTML = items.map((i) => {
    const nodes = [...new Map(i.votes.filter((v) => v.node).map((v) => [v.node, v])).values()];
    return `<div class="card review-card" data-venue="${esc(i.venue_code)}" data-ticker="${esc(i.ticker)}">
      <h2>${symbolLink(i.ticker)} <span class="muted small">${esc(i.name || "")}</span></h2>
      <div class="small">${pill(REASON_GR[i.reason] || i.reason, "warn")} · τωρινό: <b>${esc(i.current_label || "κανένα")}</b> · ανοιχτό από ${when(i.first_seen_at)}</div>
      <dl class="kv small">${i.votes.map((v) => `<dt>${esc(SOURCE_GR[v.source] || v.source)}</dt><dd>${esc(v.label || v.node)}</dd>`).join("")}
      ${i.advisory_votes.map((v) => `<dt>${esc(SOURCE_GR[v.source] || v.source)}</dt><dd>${pill(v.label || v.node, "violet")}</dd>`).join("")}</dl>
      <div class="vote-list">${nodes.map((v) => `<button data-node="${esc(v.node)}">Επιλογή: ${esc(v.label || v.node)}</button>`).join("")}
        ${i.current_node ? `<button class="good" data-confirm="1">Ο τωρινός είναι σωστός</button>` : ""}</div>
      <div class="actions"><label class="small muted">Άλλος κόμβος <select class="other"><option value="">διάλεξε…</option>${ctx.options}</select></label><button data-other="1">Εφαρμογή</button></div>
      ${i.suggestion && i.suggestion.decision ? `<div class="small jarvis-suggestion">Πρόταση Jarvis (${esc(i.suggestion.confidence === "strong" ? "ισχυρή" : "αδύναμη")}): <b>${esc(i.suggestion.label || i.suggestion.node)}</b> · ${esc(i.suggestion.reason)}
        <button class="good" data-suggest="1">Δέξου την πρόταση</button></div>` : (i.suggestion ? `<div class="muted small">Jarvis: ${esc(i.suggestion.reason)}</div>` : "")}
      <label class="small muted">Σύντομη αιτιολογία (υποχρεωτική)<textarea class="note"></textarea></label></div>`;
  }).join("") || `<p class="muted">Καμία ανοιχτή διαφωνία.</p>`;
  container.querySelectorAll(".review-card").forEach((card) => {
    const item = items.find((x) => x.ticker === card.dataset.ticker && x.venue_code === card.dataset.venue);
    const send = async (decision, node) => {
      const note = card.querySelector(".note").value.trim();
      if (!note) { toast("Γράψε μια σύντομη αιτιολογία πρώτα.", true); return; }
      card.querySelectorAll("button").forEach((b) => (b.disabled = true));
      try {
        const res = await post("/api/actions/review-decision", { venue_code: item.venue_code, ticker: item.ticker, decision, node, note });
        toast(`${res.ticker}: εφαρμόστηκε (batch ${res.batch_id}).`);
        ctx.remove([item]);
      } catch (e) { toast("Δεν εφαρμόστηκε: " + e.message, true); card.querySelectorAll("button").forEach((b) => (b.disabled = false)); }
    };
    card.querySelectorAll("button[data-node]").forEach((b) => b.addEventListener("click", () => send("choose", b.dataset.node)));
    card.querySelector("button[data-confirm]")?.addEventListener("click", () => send("confirm", null));
    card.querySelector("button[data-suggest]")?.addEventListener("click", () => {
      const note = card.querySelector(".note");
      if (!note.value.trim()) note.value = "Πρόταση Jarvis: " + item.suggestion.reason;
      send(item.suggestion.decision, item.suggestion.decision === "choose" ? item.suggestion.node : null);
    });
    card.querySelector("button[data-other]").addEventListener("click", () => {
      const node = card.querySelector(".other").value; if (!node) { toast("Διάλεξε κόμβο από τη λίστα.", true); return; } send("choose", node);
    });
  });
}

async function acceptGroup(items, note, progress) {
  if (!note) { toast("Γράψε μια σύντομη αιτιολογία για την ομάδα πρώτα.", true); return []; }
  if (!items.length) { toast("Δεν είναι τσεκαρισμένο κανένα σύμβολο.", true); return []; }
  if (!confirm(`Να εφαρμοστεί η πρόταση του Jarvis σε ${items.length} σύμβολα;\nΚάθε σύμβολο γίνεται χωριστό, αναστρέψιμο batch και γράφεται στο ημερολόγιο ενεργειών.`)) return [];
  const done = [], failed = [];
  for (const it of items) {
    progress.textContent = `Εφαρμογή ${done.length + failed.length + 1} από ${items.length}…`;
    try {
      await post("/api/actions/review-decision", { venue_code: it.venue_code, ticker: it.ticker, decision: it.suggestion.decision,
        node: it.suggestion.decision === "choose" ? it.suggestion.node : null, note });
      done.push(it);
    } catch (e) { failed.push(`${it.ticker}: ${e.message}`); }
  }
  progress.textContent = "";
  toast(failed.length ? `Εφαρμόστηκαν ${done.length}· δεν εφαρμόστηκαν ${failed.length}: ${failed.slice(0, 3).join(" · ")}` : `Εφαρμόστηκαν και τα ${done.length}.`, failed.length > 0);
  return done;
}

async function pageReview(lane) {
  setActive("review");
  const [d, tax] = await Promise.all([api("/api/review"), state.taxonomy ? Promise.resolve(state.taxonomy) : api("/api/taxonomy")]);
  state.taxonomy = tax;
  const options = tax.nodes.map((n) => `<option value="${esc(n.id)}">${"· ".repeat(n.level - 1)}${esc(n.label)}</option>`).join("");
  const f = state.filters;
  const counts = () => d.items.reduce((acc, i) => { acc[laneOf(i)] += 1; return acc; }, { strong: 0, weak: 0, none: 0 });
  let current = LANE_INFO[lane] ? lane : null;
  if (!current) { const c = counts(); current = c.strong ? "strong" : c.weak ? "weak" : "none"; }
  const open = new Set();
  const render = () => {
    const c = counts();
    const items = d.items.filter((i) => laneOf(i) === current);
    if (!d.items.length) {
      app.innerHTML = `<div class="page"><div class="page-head"><h1 class="sr-only">Κατηγοριοποίηση</h1><p class="home-big">Καμία κατηγορία δεν περιμένει απόφαση</p>
        <p class="muted">Όταν οι πηγές διαφωνούν για μια εταιρεία, θα τη βρεις εδώ.</p><p><a href="#/sectors">Οι εταιρείες ανά τομέα</a></p></div></div>`;
      return;
    }
    app.innerHTML = `<div class="page wide-page"><div class="page-head"><h1 class="sr-only">Κατηγοριοποίηση</h1>
        <p class="home-big home-wait">${d.items.length === 1 ? "Μία εταιρεία περιμένει" : `${fmt(d.items.length, 0)} εταιρείες περιμένουν`} κατηγορία από εσένα</p>
        <p class="muted">Κάθε απόφαση αναιρείται αν χρειαστεί.</p></div>
      <div class="report-tiles tabs">${Object.entries(LANE_INFO).map(([key, [title, note]]) => `<button type="button" data-lane="${key}" aria-pressed="${key === current}"><b>${fmt(c[key], 0)}</b>
        <span>${esc(title)}</span><span class="muted">${esc(note)}</span></button>`).join("")}</div>
      <section class="card" aria-live="polite"><div class="zone-head"><h2>${esc(LANE_INFO[current][0])} · ${fmt(items.length, 0)}</h2>
        ${current === "none" ? `<span class="filters"><select id="reason" aria-label="Λόγος"><option value="">Όλοι οι λόγοι</option>${[...new Set(items.map((i) => i.reason))].map((r) => `<option value="${esc(r)}" ${f.reason === r ? "selected" : ""}>${esc(REASON_GR[r] || r)}</option>`).join("")}</select>
          <input id="rq" aria-label="Σύμβολο" placeholder="Σύμβολο" value="${esc(f.rq || "")}"><span id="rcount" class="muted small"></span></span>` : `<span class="zone-note">ομαδοποιημένα ανά πρόταση · άνοιξε μια ομάδα, ξετσέκαρε όσα δεν ταιριάζουν, δέξου τα υπόλοιπα</span>`}</div>
        <div id="lane-body"></div></section></div>`;
    app.querySelectorAll("button[data-lane]").forEach((b) => b.addEventListener("click", () => { location.hash = "#/review/" + b.dataset.lane; }));
    const body = document.getElementById("lane-body");
    const ctx = { options, remove: (gone) => { d.items = d.items.filter((i) => !gone.includes(i)); render(); refreshHealth(); } };
    if (current === "none") {
      const draw = () => {
        const shown = items.filter((i) => (!f.reason || i.reason === f.reason) && (!f.rq || i.ticker.toLowerCase().includes(f.rq.toLowerCase()))).slice(0, 60);
        document.getElementById("rcount").textContent = `εμφανίζονται ${shown.length}`;
        body.className = "grid wide"; reviewCards(body, shown, ctx);
      };
      document.getElementById("reason").addEventListener("change", (e) => { f.reason = e.target.value; draw(); });
      document.getElementById("rq").addEventListener("input", (e) => { f.rq = e.target.value; draw(); });
      draw();
      return;
    }
    const groups = new Map();
    items.forEach((i) => {
      const key = i.suggestion.decision + "|" + i.suggestion.node;
      if (!groups.has(key)) groups.set(key, { key, decision: i.suggestion.decision, label: i.suggestion.label || i.suggestion.node, items: [] });
      groups.get(key).items.push(i);
    });
    const sorted = [...groups.values()].sort((a, b) => b.items.length - a.items.length || String(a.label).localeCompare(String(b.label), "el"));
    body.innerHTML = sorted.map((g, n) => `<details class="group" data-key="${esc(g.key)}" ${open.has(g.key) ? "open" : ""}>
        <summary><span class="label">${g.decision === "confirm" ? "Κράτα" : "Άλλαξε σε"}: ${esc(g.label)}</span><span class="n">${fmt(g.items.length, 0)}</span></summary>
        <div class="group-body">
          <div class="picks">${g.items.map((i, k) => `<label><input type="checkbox" checked data-k="${k}">
            <span><b>${esc(i.ticker)}</b> <span class="small">${esc(i.name || "")}</span><span class="src">${esc(votesLine(i))}${i.reason !== "no_two_sources_agree" ? " · " + esc(REASON_GR[i.reason] || i.reason) : ""}</span></span></label>`).join("")}</div>
          <div class="group-actions"><label>Αιτιολογία, μία για όλη την ομάδα<input class="gnote" value="${esc(`Πρόταση Jarvis για την ομάδα: ${g.decision === "confirm" ? "κράτα" : "άλλαξε σε"} ${g.label}`)}"></label>
            <button type="button" class="primary gaccept">Δέξου τα επιλεγμένα (${fmt(g.items.length, 0)})</button>
            <button type="button" class="gone">Ένα ένα</button><span class="progress-note" aria-live="polite"></span></div>
          <div class="grid wide gcards"></div>
        </div></details>`).join("") || `<p class="muted">Τίποτα σε αυτή τη λωρίδα.</p>`;
    body.className = "";
    body.querySelectorAll("details.group").forEach((el) => {
      const g = groups.get(el.dataset.key);
      const picked = () => [...el.querySelectorAll("input[data-k]")].filter((x) => x.checked).map((x) => g.items[+x.dataset.k]);
      const btn = el.querySelector(".gaccept");
      el.addEventListener("toggle", () => { if (el.open) open.add(g.key); else open.delete(g.key); });
      el.querySelectorAll("input[data-k]").forEach((x) => x.addEventListener("change", () => { btn.textContent = `Δέξου τα επιλεγμένα (${picked().length})`; }));
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        const done = await acceptGroup(picked(), el.querySelector(".gnote").value.trim(), el.querySelector(".progress-note"));
        btn.disabled = false;
        if (done.length) ctx.remove(done);
      });
      el.querySelector(".gone").addEventListener("click", () => reviewCards(el.querySelector(".gcards"), g.items, ctx));
    });
  };
  render();
}

// ------------------------------------------------------------ Εκκρεμότητες
// What each agent's desk has open (owner 2026-12-28), from data/pending_board. Read-only: he answers in the conversation.
const PENDING_KINDS = [["date", "με ημερομηνία"], ["doing", "ετοιμάζονται"], ["open", "ανοιχτά, δεν θέλουν κάτι από εσένα"], ["later", "για αργότερα"], ["next", "προτάσεις για μετά"]];
async function pagePending() {
  const d = await api("/api/pending");
  setActive("pending");
  const now = new Date(), today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const talk = (k) => /^local_[0-9a-f-]{36}$/.test(k.session || "") ? `<a href="claude://claude.ai/epitaxy/${k.session}">Άνοιγμα συνομιλίας</a>` : "";
  const stamp = (k) => k.state === "ok" ? when(k.updated_at) : k.state === "missing" ? "δεν έχει γράψει λίστα" : "η λίστα δεν διαβάζεται";
  const unread = d.desks.filter((k) => k.state !== "ok" && k.state !== "missing");
  const panels = { lists: ["Πότε γράφτηκε κάθε λίστα", () => d.desks.map((k) => line(esc(k.label), k.state === "ok" || k.state === "missing" ? stamp(k) : `<span class="neg">${stamp(k)}</span>`, talk(k))).join("")] };
  // what waits is said for every desk, whatever the filter shows
  const waits = d.desks.flatMap((k) => k.items.filter((i) => i.kind === "yes").map((i) => ({ ...i, desk: k })));
  const draw = () => {
    const pick = d.desks.some((k) => k.key === state.pendingDesk) ? state.pendingDesk : "";
    const items = d.desks.filter((k) => !pick || k.key === pick).flatMap((k) => k.items.map((i) => ({ ...i, desk: k })));
    const of = (kind) => items.filter((i) => i.kind === kind);
    const tab = PENDING_KINDS.some(([k]) => k === state.pendingKind) ? state.pendingKind : "date";
    const rows = of(tab);
    if (tab === "date") rows.sort((a, b) => (a.day || "9999").localeCompare(b.day || "9999"));
    const past = (i) => tab === "date" && i.day && i.day < today;
    app.innerHTML = `<div class="page"><div class="page-head"><h1 class="sr-only">Εκκρεμότητες</h1>
        <p class="home-big ${waits.length ? "home-wait" : ""}">${waits.length === 1 ? "Ένα θέμα περιμένει την απάντησή σου" : waits.length ? `${fmt(waits.length, 0)} θέματα περιμένουν την απάντησή σου` : unread.length ? "Άγνωστο αν κάτι περιμένει την απάντησή σου" : "Τίποτα δεν περιμένει την απάντησή σου"}</p>
        <p class="muted">${waits.length ? "Απαντάς στη συνομιλία του γραφείου, όχι εδώ." : "Από όσα έχουν γράψει τα γραφεία στις λίστες τους."}</p>
        ${unread.length ? `<p class="neg">Δεν διαβάζεται η λίστα: ${unread.map((k) => esc(k.label)).join(", ")}</p>` : ""}</div>
      ${waits.length ? `<div class="lines waits">${waits.map((i) => line(esc(i.desk.label), `<b>${esc(i.title)}</b>${i.note ? `<br><span class="muted">${esc(i.note)}</span>` : ""}`, talk(i.desk))).join("")}</div>` : ""}
      ${countTabs(PENDING_KINDS.map(([k, name]) => [k, of(k).length, name]), tab, "Τι να δείξει")}
      <p class="page-head"><label class="muted">Γραφείο <select id="desk"><option value="">Όλα</option>${d.desks.map((k) => `<option value="${esc(k.key)}" ${k.key === pick ? "selected" : ""}>${esc(k.label)}</option>`).join("")}</select></label></p>
      <div class="lines">${rows.map((i) => line(esc(i.when || i.desk.label), `${esc(i.title)}${past(i) ? ` <span class="muted">(πέρασε)</span>` : ""}`, i.when ? esc(i.desk.label) : "", i.note ? esc(i.note) : "")).join("") || `<p class="muted page-head">Τίποτα εδώ.</p>`}</div>
      ${panelButtons(panels)}</div>`;
    wirePanels(panels, null);
    wireTabs((key) => { state.pendingKind = key; draw(); });
    document.getElementById("desk").addEventListener("change", (e) => { state.pendingDesk = e.target.value; draw(); document.getElementById("desk").focus({ preventScroll: true }); });
  };
  draw();
}

// ------------------------------------------------------------ Σε δοκιμή (shadow)
// Everything measured without touching an order (owner 2026-12-31), from shadow_board.py. Read-only: he answers on
// Jarvis's page. The page adds no judgement of its own: the outcome is each measurement's own verdict.
const SHADOW_ZONES = [["better", "πέρασαν το τεστ τους", "Για να μπουν στην πράξη χρειάζεται η δική σου απόφαση, στη σελίδα Jarvis."],
  ["collecting", "μαζεύουν ακόμα δείγμα", "Οι αριθμοί είναι ενδείξεις ως τώρα, όχι απόδειξη."],
  ["no_gain", "δεν απέδειξαν κέρδος", "Μια θετική διαφορά εδώ μπορεί να είναι τύχη: δεν πέρασε το τεστ."],
  ["no_sample", "τελείωσαν χωρίς αρκετό δείγμα", ""],
  ["unknown", "χωρίς καθαρή εικόνα", "Το αρχείο λείπει, δεν διαβάζεται ή δεν γράφει γνωστή ετυμηγορία."]];
const SHADOW_ANSWER = { open: `<span class="home-wait">περιμένει την απάντησή σου</span>`, later: "είπες: αργότερα", approved: "είπες: ναι", declined: "είπες: όχι" };
async function pageShadow() {
  const d = await api("/api/shadow");
  setActive("shadow");
  const long = (iso) => iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : "";
  const collecting = (x) => x.outcome === "collecting";
  const sample = (x) => !x.readable ? `<span class="neg">δεν διαβάζεται</span>` : x.have == null ? "δείγμα άγνωστο" : x.need && collecting(x) ? `${fmt(x.have, 0)} από ${fmt(x.need, 0)} ${esc(x.unit)}` : `${fmt(x.have, 0)} ${esc(x.unit)}`;
  // a "yes" to a proposal that found no gain means he agreed to close it, not to use it
  const answer = (x) => collecting(x) ? "" : x.outcome === "no_gain" && x.answer === "approved" ? "έκλεισε με το ναι σου" : SHADOW_ANSWER[x.answer] || "";
  const plain = (text) => Object.entries(d.names || {}).reduce((t, [k, v]) => t.split(k).join(v), String(text || ""));  // no raw strategy keys
  const row = (x) => line(esc(x.agent || "—"), esc(plain(x.name)), `${sample(x)}${collecting(x) && x.need && x.have != null ? `<span class="meter run"><div data-w="${Math.min(100, 100 * x.have / x.need).toFixed(1)}"></div></span>` : ""}${answer(x) ? `<br>${answer(x)}` : ""}`,
    [x.question && `<p class="muted">${esc(plain(x.question))}</p>`, x.now && `<p>${esc(plain(x.now))}</p>`, collecting(x) && x.deadline && `<p class="muted">Μαζεύει έως ${long(x.deadline)}.</p>`, !x.readable && `<p class="neg">Δεν διαβάζεται: ${esc(x.file)}</p>`].filter(Boolean).join(""));
  const names = { yankos: "Yankos", periklis: "Periklis", koulis: "Koulis", giannis: "Giannis", position_monitor: "Έλεγχος ανοιχτών θέσεων" };
  const panels = {
    strategies: ["Στρατηγικές χωρίς εντολές", () => !d.strategies ? `<p class="neg">Η λίστα των στρατηγικών δεν διαβάζεται.</p>` : !d.strategies.length ? `<p class="muted">Καμία.</p>` :
      `<p class="muted">Τι θα έκαναν οι ιδέες τους σε κράτηση 5 συνεδριών. Ένας θετικός μέσος όρος δεν αρκεί για να ξαναστείλουν εντολές.</p>` + rowsTable(d.strategies, [
        { label: "Trader", html: (s) => esc(names[s.agent] || s.agent || "άγνωστο") }, { label: "Στρατηγική", html: (s) => `${esc((d.names || {})[s.playbook] || s.playbook)}, ${esc(s.direction)}${s.enough === false ? ` <span class="muted small">λίγο δείγμα</span>` : ""}` },
        { label: "Ιδέες", num: true, html: (s) => orUnknown(s.known) }, { label: "Μέρες", num: true, html: (s) => orUnknown(s.days) },
        { label: "Έναντι SPY, μονάδες", num: true, html: (s) => `<span class="${tone(s.mean_excess_pct)}">${sgn(s.mean_excess_pct, 2, "")}</span>` },
        { label: "Κέρδισαν το SPY", num: true, html: (s) => s.beat_spy_pct == null ? "άγνωστο" : fmt(s.beat_spy_pct, 0) + "%" }])],
    lessons: ["Διδάγματα", () => !d.lessons ? `<p class="neg">Τα διδάγματα δεν διαβάζονται.</p>` : !d.lessons.length ? `<p class="muted">Κανένα.</p>` :
      `<p class="muted">Πόσα παρακολουθούνται για κάθε agent. Κανένα δεν ισχύει στην πράξη χωρίς το δικό σου ναι.</p>` + rowsTable(d.lessons, [{ label: "Για ποιον", html: (l) => esc(names[l.agent] || l.agent) },
        ...[["total", "Σύνολο"], ["collecting", "Μαζεύουν δείγμα"], ["same_direction", "Δείχνουν σωστά, όχι καθαρά"], ["confirmed", "Επιβεβαιώθηκαν"], ["not_confirmed", "Δεν επιβεβαιώθηκαν"]].map(([k, label]) => ({ label, num: true, html: (l) => orUnknown(l[k]) }))])],
  };
  const of = (key) => d.experiments.filter((x) => x.outcome === key);
  const zones = SHADOW_ZONES.filter(([key]) => of(key).length);
  const draw = () => {
    const zone = zones.find(([key]) => key === state.shadowZone) || zones[0];
    app.innerHTML = `<div class="page"><div class="page-head"><h1 class="sr-only">Σε δοκιμή</h1><p class="home-big">${fmt(d.experiments.length, 0)} δοκιμές στο πλάι</p>
        <p class="muted">Καμία δεν αλλάζει εντολή, όριο ή θέση.${d.evaluated_at ? ` Τελευταία μέτρηση ${when(d.evaluated_at)}.` : ""}</p></div>
      ${zone ? `${countTabs(zones.map(([key, name]) => [key, of(key).length, name]), zone[0], "Ποιες δοκιμές")}
      ${zone[2] ? `<p class="page-head muted">${zone[2]}</p>` : ""}<div class="lines">${of(zone[0]).map(row).join("")}</div>` : `<p class="page-head muted">Δεν βρέθηκε καμία δοκιμή.</p>`}
      ${panelButtons(panels)}</div>`;
    wirePanels(panels, null);
    wireTabs((key) => { state.shadowZone = key; draw(); });
    applySizes();
  };
  draw();
}

// ------------------------------------------------------------ router
// The strip at the top of every page (owner 2026-11-18): the nightly, today's session, Ollama; and the menu's counts.
const health = { proposals: 0, review: 0, pending: 0 };
function updateTodayBadge() {
  const kinds = (health.review > 0 ? 1 : 0) + (health.proposals > 0 ? 1 : 0) + (health.pending > 0 ? 1 : 0);
  const b = document.getElementById("today-badge");
  b.textContent = kinds || ""; b.classList.toggle("hidden", !kinds);
  b.title = kinds ? `${kinds} ${kinds === 1 ? "είδος απόφασης περιμένει" : "είδη αποφάσεων περιμένουν"}` : "";
}
async function refreshHealth() {
  try {
    const h = await api("/api/health", { background: true });
    const run = h.run || {}, p = h.progress, s = h.session || {};
    const chips = [];
    health.next = h.next_session;
    if (run.process_alive) {
      // the Babis count only while Babis scans and has started; otherwise the step that runs (owner 2026-12-05: "Babis 0 / 5.655")
      const scanning = h.step === "babis" && p && p.babis_to_scan && p.babis_scanned > 0 && p.babis_scanned < p.babis_to_scan;
      chips.push(`<a class="hchip on" href="#/run"><i></i>Nightly τρέχει${scanning ? ` · Babis ${fmt(p.babis_scanned, 0)} / ${fmt(p.babis_to_scan, 0)}${p.babis_eta_minutes != null ? ` · ~${fmt(p.babis_eta_minutes / 60, 1)} ώρες` : ""}` : h.step ? ` · ${esc(h.step_name || h.step)}` : ""}</a>`);
    } else if (run.stalled) {
      chips.push(`<a class="hchip bad" href="#/run"><i></i>Το nightly σταμάτησε</a>`);
    } else if (run.run_id) {
      const [label, cls] = STATUS_GR[run.status] || [run.status || "άγνωστο", ""];
      chips.push(`<a class="hchip ${cls === "bad" ? "bad" : ""}" href="#/run"><i></i>Nightly: ${esc(label)}${run.finished_at ? ` · ${when(run.finished_at)}` : ""}</a>`);
    }
    if (s.fresh) chips.push(`<a class="hchip on" href="#/live"><i></i>Συνεδρία ζωντανά</a>`);
    else if (s.files_today) chips.push(`<a class="hchip" href="#/live"><i></i>Συνεδρία · τελευταία εγγραφή ${hhmm(s.last_write)}</a>`);
    else chips.push(`<span class="hchip"><i></i>${health.next ? `Συνεδρία ${sessionDayLabel()} · έλεγχος 15:00 · εντολές ${nyToAthens(9, 35)}` : "Επόμενη συνεδρία: άγνωστο"}</span>`);
    chips.push(`<span class="hchip ${h.ollama ? "on" : ""}"><i></i>Ollama · ${h.ollama ? "ανοιχτό" : "κλειστό"}</span>`);
    document.getElementById("health").innerHTML = chips.join("");
    health.review = h.review_open || 0;
    const b = document.getElementById("review-badge");
    b.textContent = h.review_open ? fmt(h.review_open, 0) : ""; b.classList.toggle("hidden", !h.review_open);
    health.pending = h.pending_waiting || 0;
    const w = document.getElementById("pending-badge");
    w.textContent = health.pending || ""; w.classList.toggle("hidden", !health.pending);
    updateTodayBadge();
  } catch (e) { /* the page still works without the strip */ }
}
// ------------------------------------------------------------ Αναφορές
// A small, escape-first Markdown renderer for the reports this project writes itself.
function markdown(text) {
  // links only to the SEC's own pages (the results' press releases); any other stays plain text
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\[([^\]]+)\]\((https:\/\/www\.sec\.gov\/[\w\-./]+)\)/g, `<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>`);
  const out = []; let list = false, table = [];
  const flushTable = () => {
    if (!table.length) return;
    const cells = (row) => row.split("|").slice(1, -1).map((c) => c.trim());
    const [head, , ...body] = table;
    out.push(`<div class="table-wrap"><table><thead><tr>${cells(head).map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>${body.map((r) => `<tr>${cells(r).map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
    table = [];
  };
  for (const line of String(text || "").split(/\r?\n/)) {
    if (line.startsWith("|")) { table.push(line); continue; }
    flushTable();
    const sub = line.match(/^\s+- (.*)$/);  // a second-level point
    if (sub && list) { out.push(`<li class="deeper">${inline(sub[1])}</li>`); continue; }
    if (line.startsWith("- ") || sub) { if (!list) { out.push("<ul>"); list = true; } out.push(`<li>${inline(sub ? sub[1] : line.slice(2))}</li>`); continue; }
    if (list) { out.push("</ul>"); list = false; }
    if (line.startsWith("## ")) out.push(`<h2>${inline(line.slice(3))}</h2>`);
    else if (line.startsWith("# ")) out.push(`<h1>${inline(line.slice(2))}</h1>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  flushTable(); if (list) out.push("</ul>");
  return out.join("");
}
// One day's reports in one screen (owner 2027-01-01): the four reports on top, the open one below
const REPORTS = [["research", "Έρευνα"], ["sokratis", "Sokratis"], ["session", "Συνεδρία"], ["jarvis", "Jarvis"]];
const dayName = (iso) => { const w = new Date(iso + "T12:00:00").toLocaleDateString("el-GR", { weekday: "long" }); return `${w[0].toUpperCase()}${w.slice(1)} ${shortDate(iso)}`; };
function reportResearch(r) {
  return `<div class="agent-rows">${r.agents.map((a, i) => `<div><button class="agent-row" data-agent="${i}" aria-expanded="false" aria-controls="agent-${i}">
      <span class="muted">${esc(a.agent)}</span><span><b>${esc(a.said || "άγνωστο τι άλλαξε")}${a.why ? "." : ""}</b> <span class="muted">${esc(a.why)}</span></span></button>
      <div id="agent-${i}" class="report agent-text hidden"></div></div>`).join("")}</div>
    <p class="home-more"><button class="linklike" id="whole" aria-expanded="false" aria-controls="whole-text">Όλη η αναφορά</button></p>
    <div id="whole-text" class="card report hidden"></div>`;
}
async function pageReports(day) {
  setActive("reports");
  const d = await api("/api/reports" + (day ? "?day=" + encodeURIComponent(day) : ""));
  if (!d.day) { app.innerHTML = `<div class="home"><p class="home-big">Καμία αναφορά ακόμα</p><p class="muted">Γράφεται μόνη της στο τέλος κάθε έρευνας</p></div>`; return; }
  const at = d.days.indexOf(d.day), older = d.days[at + 1], newer = d.days[at - 1];
  const first = REPORTS.find(([key]) => d[key]);
  let kind = d[state.report] ? state.report : first[0];
  app.innerHTML = `<div class="reports"><nav class="day-nav" aria-label="Μέρα">
      <span>${older ? `<a href="#/reports/${older}" aria-label="Προηγούμενη, ${dayName(older)}">‹ ${shortDate(older)}</a>` : ""}</span>
      <h1>${dayName(d.day)}</h1><span>${newer ? `<a href="#/reports/${newer}" aria-label="Επόμενη, ${dayName(newer)}">${shortDate(newer)} ›</a>` : ""}</span></nav>
    <div class="report-tiles">${REPORTS.map(([key, name]) => `<button data-kind="${key}" aria-pressed="false" ${d[key] ? "" : "disabled"}><b>${name}</b>
      <span class="${d[key] && d[key].waits ? "home-wait" : "muted"}">${esc(d[key] ? d[key].said : "Δεν υπάρχει αναφορά")}</span></button>`).join("")}</div>
    <section id="report-body" aria-live="polite"></section></div>`;
  const body = document.getElementById("report-body"), tiles = [...app.querySelectorAll("[data-kind]")];
  const toggle = (button, box, html) => {
    const open = box.classList.toggle("hidden");
    button.setAttribute("aria-expanded", String(!open));
    if (!open && !box.innerHTML) box.innerHTML = html;
  };
  const show = () => {
    tiles.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.kind === kind)));
    const report = d[kind];
    if (kind !== "research") { body.innerHTML = `<div class="card report">${markdown(report.markdown)}</div>`; return; }
    body.innerHTML = reportResearch(report);
    body.querySelectorAll("[data-agent]").forEach((b) => b.addEventListener("click", () => {
      const a = report.agents[+b.dataset.agent];
      toggle(b, document.getElementById(`agent-${b.dataset.agent}`), markdown(a.text) || `<p class="muted">Δεν έγραψε κάτι.</p>`);
    }));
    const whole = document.getElementById("whole");
    whole.addEventListener("click", () => toggle(whole, document.getElementById("whole-text"), markdown(report.markdown)));
  };
  tiles.forEach((b) => b.addEventListener("click", () => { state.report = kind = b.dataset.kind; show(); }));
  show();
}

// ------------------------------------------------------------ Paper trading (μόνο ανάγνωση)
const signed = (v, digits = 2) => (v === null || v === undefined) ? "άγνωστο"
  : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v > 0 ? "+" : ""}${fmt(v, digits)}%</span>`;
const known = (v) => (v === null || v === undefined || v === "") ? "άγνωστο" : esc(v);
const EXIT_GR = { scaled_stop: "stop", market_shock: "σοκ αγοράς", thesis_direction_flip: "αλλαγή κατεύθυνσης",
  thesis_setup_gone: "χάθηκε το στήσιμο", thesis_fundamentals_weaker: "πιο αδύναμα θεμελιώδη", results_ahead: "αποτελέσματα μπροστά",
  owner_close: "κλείσιμο ιδιοκτήτη", horizon_end: "τέλος διάρκειας", stop_loss: "stop ίδιας μέρας", take_profit: "take profit", end_of_day: "τέλος ημέρας" };
const WAIT_GR = { participation: "χαμηλός όγκος", trigger: "χωρίς σπάσιμο", momentum: "λάθος ορμή", holding_now: "η τιμή γύρισε", market_mood: "η αγορά κόντρα" };
function rowsTable(rows, cols, cls = "short") {
  if (!rows || !rows.length) return `<p class="muted small">Καμία εγγραφή.</p>`;
  return `<div class="table-wrap ${cls}"><table><thead><tr>${cols.map((c) => `<th class="${c.num ? "num" : ""}">${c.label}</th>`).join("")}</tr></thead><tbody>
    ${rows.map((r) => `<tr>${cols.map((c) => `<td class="${c.num ? "num" : ""}">${c.html ? c.html(r) : known(r[c.key])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function metricsRow(name, m) {
  return { name, known: m.known, days: m.days, mean_pct: m.mean_pct, win_rate_pct: m.win_rate_pct, status: m.status };
}
const METRIC_COLS = [{ key: "name", label: "Ομάδα" }, { key: "known", label: "Με αποτέλεσμα", num: true }, { key: "days", label: "Μέρες", num: true },
  { label: "Μέσο", num: true, html: (r) => signed(r.mean_pct) },
  { label: "Κέρδισαν", num: true, html: (r) => r.win_rate_pct == null ? "άγνωστο" : fmt(r.win_rate_pct, 0) + "%" },
  { label: "Κατάσταση", html: (r) => r.status === "judged" ? pill("κρίνεται", "good") : pill("λίγα δεδομένα", "warn") }];

const STALE_MINUTES = 10;  // the dot in the menu: a session file rewritten within this many minutes
// ------------------------------------------------------------ Ζωντανά (owner 2027-01-01): how it goes now, and the day in steps
const reasonGr = (r) => {
  const gap = /^Pre-market gap ([+-][\d.]+)%/.exec(r);
  return gap ? `άνοιγμα ${sgn(+gap[1])}, κόντρα στη θέση` : /^New SEC event/.test(r) ? "νέα ανακοίνωση στη SEC που δεν έχει διαβαστεί" : r;
};
function sessionCols(names, day) {
  const athens = (t) => t && /^\d\d:\d\d$/.test(t) ? nyToAthens(...t.split(":").map(Number), day) : "άγνωστο";
  return { athens, stock: { label: "Μετοχή", html: (x) => symbolLink(x.ticker) }, way: { label: "Θέση", html: (x) => known(x.direction || x.trade_direction) },
    plan: { label: "Στρατηγική", html: (x) => known((names || {})[x.playbook] || x.playbook) },
    who: { label: "Trader", html: (x) => { const n = x.agent || x.agent_name; return n ? esc(n[0].toUpperCase() + n.slice(1)) : "άγνωστο"; } },
    time: { label: "Ώρα", num: true, html: (e) => athens(e.entry_time_ny) }, why: { label: "Γιατί", html: (c) => known(EXIT_GR[c.exit_rule] || c.exit_rule) },
    result: { label: "Αποτέλεσμα", num: true, html: (x) => signed(x.result_pct) } };
}
const countList = (o, names = {}) => `<ul class="plain">${Object.entries(o || {}).sort((a, b) => b[1] - a[1]).map(([k, n]) => `<li>${esc(names[k] || k.replaceAll("_", " "))}: <b>${fmt(n, 0)}</b></li>`).join("")}</ul>`;
const worstFirst = (rows) => (rows || []).slice().sort((a, b) => (a.result_pct ?? 1e9) - (b.result_pct ?? 1e9));
function demotedTable(pre, c) {
  return (pre.demoted || []).length ? `<p class="muted">Μπήκαν σε παρακολούθηση πριν το άνοιγμα</p>${rowsTable(pre.demoted, [c.stock, c.way, c.who, { label: "Γιατί", html: (x) => (x.demote_reasons || []).map((t) => esc(reasonGr(t))).join(", ") || "άγνωστο" }])}` : `<p class="muted">Πριν το άνοιγμα πέρασαν όλες.</p>`;
}
function koulisLists(koulis, names) {
  return `<div class="two"><div><p class="muted">Τι ενέκρινε ο Koulis</p>${koulis.approved_by_strategy ? countList(Object.fromEntries(koulis.approved_by_strategy.map((a) => [`${(names || {})[a.playbook] || a.playbook}, ${a.direction}`, a.count]))) : "άγνωστο"}</div>
        <div><p class="muted">Γιατί έκοψε</p>${koulis.blocked_reasons ? countList(koulis.blocked_reasons, KOULIS_GR) : "άγνωστο"}</div></div>`;
}
function newsTable(n) {
  return !n || !n.statuses ? `<p class="muted">Δεν διαβάστηκαν ειδήσεις.</p>` : `<p class="muted">Διαβάστηκαν ${when(n.fetched_at)}. Δεν αλλάζουν καμία εντολή.${n.statuses.no_answer || n.statuses.not_read ? ` Σε ${fmt((n.statuses.no_answer || 0) + (n.statuses.not_read || 0), 0)} μετοχές δεν ξέρουμε αν υπάρχουν.` : ""}${n.material_total > (n.material || []).length ? ` Φαίνονται οι πρώτες ${fmt(n.material.length, 0)} από ${fmt(n.material_total, 0)}.` : ""}</p>
      ${rowsTable(n.material, [{ label: "Μετοχή", html: (x) => symbolLink(x.symbol) }, { label: "Ώρα", html: (x) => when(x.published_at) },
        { label: "Τίτλος", html: (x) => /^https:\/\//.test(x.link || "") ? `<a href="${esc(x.link)}" target="_blank" rel="noopener noreferrer">${esc(x.title)}</a>` : esc(x.title) }])}`;
}
const heldTable = (rows, names) => { const c = sessionCols(names); return rowsTable(worstFirst(rows), [c.stock, c.way, c.plan, c.result,
  { label: "Stop", num: true, html: (h) => h.stop_pct == null ? "άγνωστο" : `${fmt(h.stop_pct, 2)}%` }, { label: "Μέρα", num: true, html: (h) => `${known(h.sessions_held)} από ${known(h.horizon_sessions)}` },
  { label: "Λήγει", num: true, html: (h) => h.expires ? shortDate(h.expires) : "άγνωστο" }]); };
function liveDay(d) {
  const r = d.report || {}, src = Object.fromEntries((d.sources || []).map((s) => [s.key, s.today ? hhmm(s.updated_at) : null]));
  const pre = r.preopen, koulis = r.koulis, m = d.miltos, entries = r.entries || {}, list = entries.list || [];
  const traders = Object.values(r.traders || {}).some(Boolean), checked = Object.keys(d.monitors || {}).length > 0;
  const c = sessionCols(d.names), { athens, stock, way, who } = c;
  const entered = (by) => list.filter((e) => e.entered_by === by), bought = [stock, way, who, c.plan, c.time];
  const first = entered("trader").map((e) => e.entry_time_ny).filter(Boolean).sort()[0];
  const closed = worstFirst(r.closed_positions), day = r.day_result || {};
  const waiting = m && m.still_waiting_count, windowOpen = m && m.entry_window_open && !m.entry_window_finished;
  const one = (n, single, many) => n === 1 ? single : `${many} ${fmt(n, 0)}`;
  const later = { said: "", note: d.phase === "after" ? "καμία εγγραφή σήμερα" : "όχι ακόμα" };
  return [
    { key: "preopen", name: "Έλεγχος πριν το άνοιγμα", ...(!pre ? later : { time: src.preopen, said: `Πέρασαν ${orUnknown((pre.counts || {}).kept)} από ${orUnknown((pre.counts || {}).candidates)}`,
      note: "έλεγχος πριν το άνοιγμα", open: () => demotedTable(pre, c) }) },
    { key: "koulis", name: "Koulis", ...(!koulis ? later : { time: src.koulis, said: `Ο Koulis ενέκρινε ${orUnknown(koulis.approved_count)}`, note: `έκοψε ${orUnknown(koulis.blocked_count)}`,
      open: () => koulisLists(koulis, d.names) }) },
    { key: "entries", name: "Είσοδοι", ...(!traders ? later : { time: first ? athens(first) : src.yankos_trades || src.periklis_trades,
      said: entries.by_trader_at_start ? one(entries.by_trader_at_start, "Μπήκε 1 θέση", "Μπήκαν") + (entries.by_trader_at_start === 1 ? "" : " θέσεις") : "Δεν μπήκε καμία θέση", note: "στο άνοιγμα", open: () => rowsTable(entered("trader"), bought) }) },
    { key: "miltos", name: "Miltos", ...(!m ? later : { time: src.miltos, until: true, said: entries.by_miltos ? `Ο Miltos έβαλε ${entries.by_trader_at_start ? "άλλες " : ""}${fmt(entries.by_miltos, 0)}` : "Ο Miltos δεν έβαλε καμία",
      note: waiting == null ? "άγνωστο πόσες περιμένουν" : waiting ? `${waiting === 1 ? "περιμένει" : "περιμένουν"} ${fmt(waiting, 0)}` : "καμία δεν περιμένει",
      open: () => `${entered("miltos").length ? rowsTable(entered("miltos"), bought) : ""}
        ${(m.still_waiting || []).length ? `<p class="muted">Περιμένουν επιβεβαίωση</p>${rowsTable(m.still_waiting, [stock, way, who])}` : ""}
        ${Object.keys(r.waiting_reasons || {}).length ? `<p class="muted">Τι έλειπε από όσες δεν μπήκαν</p>${countList(r.waiting_reasons, WAIT_GR)}` : ""}<p class="muted">${windowOpen ? "Οι είσοδοι είναι ακόμα ανοιχτές." : "Οι είσοδοι έκλεισαν για σήμερα."}</p>` }) },
    { key: "closed", name: "Έξοδοι", ...(!checked ? later : { time: src.multi_day || src.yankos_monitor || src.periklis_monitor, until: true, said: closed.length ? one(closed.length, "Έκλεισε 1", "Έκλεισαν") : "Δεν έκλεισε καμία",
      note: closed.length ? `μέσο <span class="${tone(day.average_result_pct)}">${sgn(day.average_result_pct)}</span>` : "",
      open: () => rowsTable(closed, [stock, way, c.why, c.result]) }) }];
}
function liveHead(d) {
  const h = d.held, last = (d.sources || []).find((s) => s.key === "multi_day" && s.today);
  const when = d.phase === "after" ? `Η συνεδρία ${shortDate(d.session_date)} τελείωσε` : d.phase === "before" ? "Η αγορά δεν άνοιξε ακόμα" : `Συνεδρία ${shortDate(d.session_date)}`;
  return `${(d.alarms || []).map((a) => `<p class="home-alarm" role="alert">${esc(a)}</p>`).join("")}
    <p class="muted">${when}${last ? `, τελευταίος έλεγχος ${hhmm(last.updated_at)}` : ""}</p>
    ${!h ? `<p class="home-big">Δεν έγινε ακόμα έλεγχος θέσεων</p>` : !h.count ? `<p class="home-big">Δεν κρατάμε καμία θέση</p>`
    : `<p class="home-hero ${tone(h.mean_pct)}">${sgn(h.mean_pct)}</p>
      <p class="muted">μέσο στις ${fmt(h.count, 0)} θέσεις που κρατάμε. ${fmt(h.winners, 0)} κερδίζουν, ${fmt(h.losers, 0)} χάνουν${h.known < h.count ? `, ${fmt(h.count - h.known, 0)} άγνωστες` : ""}.</p>`}`;
}
function liveStops(d) {
  if (!d.held || !d.held.count) return `<p class="muted">${d.held ? "Καμία θέση." : "άγνωστο"}</p>`;
  const rows = d.near_stop || [];
  return (rows.map((p) => `<div class="stop-row"><div>${symbolLink(p.ticker)}<span>${p.room_pct > 0 ? `μένουν ${fmt(p.room_pct, 2)} μον.` : "το έφτασε"}</span></div>
      <div class="meter"><div data-w="${esc(p.used_pct)}"></div></div></div>`).join("") || `<p class="muted">Καμία θέση δεν χάνει.</p>`)
    + (d.stop_unknown ? `<p class="muted">Σε ${fmt(d.stop_unknown, 0)} το stop ή το αποτέλεσμα είναι άγνωστο.</p>` : "");
}
const LIVE_PANELS = {
  held: ["Όλες οι θέσεις", (d) => !d.held ? `<p class="muted">Δεν έγινε ακόμα έλεγχος θέσεων.</p>` : heldTable(d.report.held_positions, d.names)],
  news: ["Ειδήσεις", (d) => newsTable((d.report || {}).news)],
  works: ["Λειτουργία", (d) => rowsTable(d.sources, [{ key: "label", label: "Τι" }, { label: "Τελευταία εγγραφή", html: (s) => !s.updated_at ? "άγνωστο" : s.today ? hhmm(s.updated_at) : `όχι σήμερα, ${when(s.updated_at)}` }])] };
async function pageLive() {
  setActive("live");
  const d = await api("/api/trading/live");
  if (!d.active && !(d.alarms || []).length) {
    const next = d.next_session, label = next && sessionDayLabel(next);
    app.innerHTML = `<div class="home"><h1 class="sr-only">Ζωντανά</h1><div><p class="home-big">${next ? `Η επόμενη συνεδρία είναι ${label}${/^τη/.test(label) ? ` ${shortDate(next.date)}` : ""}` : "Δεν ξέρουμε πότε είναι η επόμενη συνεδρία"}</p>
      <p class="muted">${next ? `Έλεγχος στις 15:00, εντολές στις ${nyToAthens(9, 35)}` : "Το ημερολόγιο της αγοράς δεν διαβάστηκε"}</p></div>
      <p><a href="#/trading">Οι προηγούμενες συνεδρίες</a></p></div>`;
    return;
  }
  // the page refreshes every 30 seconds: what is open, the scroll and the keyboard's place stay as they were
  const open = state.live = state.live && state.live.day === d.session_date ? state.live : { day: d.session_date, steps: new Set(), panel: null };
  const at = app.contains(document.activeElement) ? document.activeElement.id : "", rows = liveDay(d);
  const scrolls = () => [...app.querySelectorAll(".live .table-wrap")], inner = scrolls().map((t) => t.scrollTop), y = window.scrollY;
  app.innerHTML = `<div class="live"><h1 class="sr-only">Ζωντανά</h1><div class="live-head">${liveHead(d)}</div>
    <div class="live-two"><section aria-label="Η μέρα"><h2>Η μέρα</h2><div class="agent-rows">${rows.map((s) => {
      const inside = `<span class="muted">${s.time ? `${s.until ? "ως " : ""}${s.time}` : ""}</span><span>${s.said ? `<b>${s.said}</b> ` : `${s.name} `}<span class="muted">${s.note}</span></span>`;
      return s.open ? `<div><button class="agent-row" id="step-${s.key}" aria-expanded="false" aria-controls="in-${s.key}">${inside}</button><div id="in-${s.key}" class="step-in hidden"></div></div>` : `<div><div class="agent-row still">${inside}</div></div>`; }).join("")}</div></section>
    <section aria-label="Πιο κοντά στο stop"><h2>Πιο κοντά στο stop</h2>${liveStops(d)}</section></div>
    <div class="more-row">${Object.entries(LIVE_PANELS).map(([key, [name]]) => `<button class="linklike" id="panel-${key}" aria-expanded="false" aria-controls="live-panel">${name}</button>`).join("")}</div>
    <section id="live-panel" class="card hidden"></section></div>`;
  const step = (s) => {
    const on = open.steps.has(s.key), box = document.getElementById(`in-${s.key}`);
    document.getElementById(`step-${s.key}`).setAttribute("aria-expanded", String(on));
    box.classList.toggle("hidden", !on); box.innerHTML = on ? s.open() : "";
  };
  const panel = () => {
    const box = document.getElementById("live-panel");
    Object.keys(LIVE_PANELS).forEach((key) => document.getElementById(`panel-${key}`).setAttribute("aria-expanded", String(open.panel === key)));
    box.classList.toggle("hidden", !open.panel); box.innerHTML = open.panel ? LIVE_PANELS[open.panel][1](d) : "";
  };
  rows.filter((s) => s.open).forEach((s) => { step(s); document.getElementById(`step-${s.key}`).addEventListener("click", () => { open.steps.has(s.key) ? open.steps.delete(s.key) : open.steps.add(s.key); step(s); }); });
  Object.keys(LIVE_PANELS).forEach((key) => document.getElementById(`panel-${key}`).addEventListener("click", () => { open.panel = open.panel === key ? null : key; panel(); if (open.panel) document.getElementById("live-panel").scrollIntoView({ block: "nearest" }); }));
  panel(); applySizes();
  scrolls().forEach((t, i) => { t.scrollTop = inner[i] || 0; });
  if (at) document.getElementById(at)?.focus({ preventScroll: true });
  window.scrollTo(0, y);
}
const strategyName = (key, names) => key.split(" · ").map((x) => (names || {})[x] || cap(x)).join(", ").replace(/, (Long|Short)$/, (x) => x.toLowerCase());
const SESSION_PANELS = {
  closed: ["Τι έκλεισε", (d, r, c) => rowsTable(worstFirst(r.closed_positions), [c.stock, c.way, c.who, c.plan, c.why, c.result])],
  strategies: ["Στρατηγικές", (d, r, c) => !r.per_strategy ? `<p class="muted">άγνωστο</p>` : rowsTable(r.per_strategy, [c.plan, c.way, c.who, { key: "closed", label: "Έκλεισαν", num: true }, { key: "winners", label: "Κέρδισαν", num: true }, { label: "Μέσο", num: true, html: (x) => signed(x.average_pct) }])],
  out: ["Γιατί έμειναν έξω", (d, r, c) => `${r.koulis ? koulisLists(r.koulis, d.names) : `<p class="muted">Koulis: άγνωστο</p>`}${r.preopen ? demotedTable(r.preopen, c) : `<p class="muted">Έλεγχος πριν το άνοιγμα: άγνωστο</p>`}
    ${Object.keys(r.waiting_reasons || {}).length ? `<p class="muted">Τι έλειπε από όσες περίμεναν τον Miltos</p>${countList(r.waiting_reasons, WAIT_GR)}` : ""}`],
  market: ["Η αγορά", (d, r) => `${homeMarket(r.market_state)}${r.market_state && r.market_state.paragraph ? `<p>${esc(r.market_state.paragraph)}</p>` : ""}`],
  news: ["Ειδήσεις", (d, r) => newsTable(r.news)],
  all: ["Όλες οι συνεδρίες", (d) => rowsTable(d.history, [{ label: "Συνεδρία", html: (h) => `<a href="#/trading/${esc(h.session)}">${shortDate(h.session_date)}</a>` }, { label: "Μέσο όσων έκλεισαν", num: true, html: (h) => signed(h.average_result_pct) },
    { key: "closed", label: "Έκλεισαν", num: true }, { key: "winners", label: "Κέρδισαν", num: true }, { key: "losers", label: "Έχασαν", num: true }, { key: "entries", label: "Μπήκαν", num: true }, { key: "held", label: "Ανοιχτές", num: true },
    { label: "Μέσο ανοιχτών", num: true, html: (h) => signed(h.held_average_pct) }, { label: "SPY", num: true, html: (h) => signed(h.spy_open_to_close_pct) }])],
  learning: ["Τι μαθαίνουμε", (d) => { const L = d.learning, byKnown = (o) => Object.entries(o || {}).sort((a, b) => (b[1].known || 0) - (a[1].known || 0)), fills = ((d.report || {}).exit_fills || {}).overall;
    return !L ? `<p class="muted">Δεν υπάρχει ακόμα αξιολόγηση.</p>` : `<p class="muted">Από ${fmt(L.sessions, 0)} συνεδρίες, αξιολόγηση ${when(L.generated_at)}. ${orUnknown(L.lesson_candidates)} μαθήματα προτείνονται, ${orUnknown(L.shadow_lessons)} είναι <a href="#/shadow">σε δοκιμή</a>.</p>
      ${rowsTable([metricsRow("Όλες οι θέσεις", L.overall || {}), ...byKnown(L.strategies).map(([k, m]) => metricsRow(strategyName(k, d.names), m))], METRIC_COLS)}
      <p class="muted">Ανά λόγο εξόδου</p>${rowsTable(byKnown(L.exit_reasons).map(([k, m]) => metricsRow(EXIT_GR[k] || k, m)), METRIC_COLS)}
      ${fills ? `<p class="muted">Ως εκείνη τη μέρα, σε ${fmt(fills.exits, 0)} εξόδους: μέσο ${sgn(fills.mean_at_decision_pct)} τη στιγμή της απόφασης, ${sgn(fills.mean_at_fill_pct)} στην πραγματική τιμή.</p>` : ""}`; }],
  entered: [null, (d, r, c) => !(r.entries || {}).list ? `<p class="muted">άγνωστο</p>` : rowsTable(r.entries.list, [c.stock, c.way, c.who, c.plan, c.time])],
  held: [null, (d, r) => !r.held_positions ? `<p class="muted">άγνωστο</p>` : heldTable(r.held_positions, d.names)] };
async function pageTrading(session) {
  const at = app.contains(document.activeElement) ? document.activeElement.id : "";
  setActive("trading");
  const d = await api("/api/trading" + (session ? "?session=" + encodeURIComponent(session) : ""));
  const r = d.report;
  if (!r) { app.innerHTML = `<div class="home"><h1 class="sr-only">Ιστορικό συνεδριών</h1><p class="home-big">Καμία συνεδρία ακόμα</p><p class="muted">Η αναφορά γράφεται μόνη της μετά το κλείσιμο της αγοράς</p></div>`; return; }
  const i = d.sessions.indexOf(d.session), older = d.history[i + 1], newer = d.history[i - 1], row = d.history[i];
  const from = Math.floor(i / 30) * 30, days = d.history.slice(from, from + 30).reverse();
  const c = sessionCols(d.names, r.session_date), arrow = (h, id, text, label) => h ? `<a id="${id}" href="#/trading/${esc(h.session)}" aria-label="${label}, ${dayName(h.session_date)}">${text}</a>` : "";
  const figure = (key, n, label) => `<div><button class="home-n figure" id="panel-${key}" aria-expanded="false" aria-controls="session-panel">${n}</button><span class="muted">${label}</span></div>`;
  app.innerHTML = `<div class="live sessions"><h1 class="sr-only">Ιστορικό συνεδριών</h1>
    <div class="session-bars"><p class="muted">${barsCaption(days)}</p>
      ${resultBars(days, 50, (h, bar) => `<a class="col" tabindex="-1" href="#/trading/${esc(h.session)}" ${h.session === d.session ? `aria-current="true"` : ""} title="${barSays(h)}" aria-label="${barSays(h)}">${bar}</a>`)}
      <p class="ends muted"><span>${shortDate(days[0].session_date)}</span><span>${days.length > 1 ? shortDate(days[days.length - 1].session_date) : ""}</span></p></div>
    <nav class="day-nav" aria-label="Συνεδρία"><span>${arrow(older, "older", older ? `‹ ${shortDate(older.session_date)}` : "", "Προηγούμενη")}</span><h2>${dayName(r.session_date)}</h2><span>${arrow(newer, "newer", newer ? `${shortDate(newer.session_date)} ›` : "", "Επόμενη")}</span></nav>
    <div class="live-head">${closedResult(r.day_result || {})}</div>
    <div class="home-figures">${figure("entered", orUnknown(row.entries), "μπήκαν")}${figure("held", orUnknown(row.held), `έμειναν ανοιχτές${row.held ? `, μέσο ${sgn(row.held_average_pct)}` : ""}`)}
      <div><p class="home-n">${sgn(r.spy_open_to_close_pct)}</p><span class="muted">ο SPY εκείνη τη μέρα</span></div></div>
    <div class="more-row">${Object.entries(SESSION_PANELS).filter(([, [name]]) => name).map(([key, [name]]) => `<button class="linklike" id="panel-${key}" aria-expanded="false" aria-controls="session-panel">${name}</button>`).join("")}</div>
    <section id="session-panel" class="card hidden"></section></div>`;
  const show = () => {
    const box = document.getElementById("session-panel"), open = SESSION_PANELS[state.sessionPanel];
    Object.keys(SESSION_PANELS).forEach((key) => document.getElementById(`panel-${key}`).setAttribute("aria-expanded", String(state.sessionPanel === key)));
    box.classList.toggle("hidden", !open); box.innerHTML = open ? open[1](d, r, c) : "";
  };
  Object.keys(SESSION_PANELS).forEach((key) => document.getElementById(`panel-${key}`).addEventListener("click", () => {
    state.sessionPanel = state.sessionPanel === key ? null : key; show();
    if (state.sessionPanel) document.getElementById("session-panel").scrollIntoView({ block: "nearest" });
  }));
  show(); applySizes();
  if (at) document.getElementById(at)?.focus({ preventScroll: true });  // the arrows keep the keyboard's place from day to day
}

// ------------------------------------------------------------ Ρολόγια και ένδειξη ζωντανής συνεδρίας
function tickClocks() {
  const time = (zone) => new Date().toLocaleTimeString("el-GR", { timeZone: zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  document.getElementById("clock-athens").textContent = "Αθήνα " + time("Europe/Athens");
  document.getElementById("clock-ny").textContent = "Νέα Υόρκη " + time("America/New_York");
}
async function refreshLiveDot() {
  try {
    const d = await api("/api/trading/live", { background: true });
    const fresh = (d.sources || []).some((s) => s.today && s.continuous && (new Date(d.read_at) - new Date(s.updated_at)) / 60000 <= STALE_MINUTES);
    document.getElementById("live-dot").classList.toggle("hidden", !fresh);
  } catch (e) { /* the dot is only a hint */ }
}

// ------------------------------------------------------------ Jarvis (αναφορά, προτάσεις, συζήτηση)
// Read-only except the owner's yes / no / later, recorded in Jarvis's own store; the chat runs on the local Ollama.
const DECISION_GR = { yes: "Ναι", no: "Όχι", later: "Αργότερα" };
function jarvisTurn(t) {
  const warn = (t.unverified_numbers || []).length ? `<div class="small bad-text">Αριθμοί χωρίς πηγή: ${esc(t.unverified_numbers.join(", "))}</div>` : "";
  return `<div class="chat-turn"><div class="chat-q">${esc(t.question)}</div>
    <div class="chat-a">${markdown(t.answer)}</div>${warn}
    <div class="muted small">${t.mode === "facts" ? "Από τα αρχεία, χωρίς μοντέλο" : "Από το τοπικό μοντέλο: έλεγξε τις πηγές"}</div>
    ${(t.passages || []).length ? `<details class="small"><summary>Τι βρήκα στα αρχεία (${t.passages.length})</summary>${t.passages.map((p) => `<div class="chat-passage"><b>${esc(p.path)}</b>${p.heading ? " · " + esc(p.heading) : ""}<div>${esc(p.text)}</div></div>`).join("")}</details>` : ""}
    ${(t.sources || []).length ? `<div class="muted small">Πηγές: ${t.sources.map(esc).join(", ")}</div>` : ""}</div>`;
}
async function pageJarvis(day) {
  setActive("jarvis");
  const d = await api("/api/jarvis" + (day ? "?day=" + encodeURIComponent(day) : ""));
  const shown = d.dates.includes(d.day) ? d.day : d.dates[0];
  const proposals = d.proposals.map((p) => `<div class="card jarvis-proposal" data-id="${esc(p.proposal_id)}">
      <h2>${esc(p.title)}</h2>${p.change ? `<p>${esc(p.change)}</p>` : ""}
      <details class="small"><summary>Τα στοιχεία</summary>${p.rules_review ? `<p class="muted">${esc(p.rules_review)}</p>` : ""}
        ${p.source === "paper_learning_group" ? kv(p.evidence, ["lesson_ids", "action", "criterion_id", "texts"]) + `<p>Τα διδάγματα (${(p.evidence.texts || []).length})</p>${value(p.evidence.texts || [])}` : kv(p.evidence)}</details>
      <textarea class="note" aria-label="Σημείωση" placeholder="Σημείωση (προαιρετική)"></textarea>
      <div class="actions">${Object.entries(DECISION_GR).map(([k, v]) => `<button data-decision="${k}" class="${k === "yes" ? "good" : ""}">${v}</button>`).join("")}</div>
    </div>`).join("");
  const at = d.dates.indexOf(shown), older = d.dates[at + 1], newer = d.dates[at - 1];
  const step = (iso, text, label) => iso ? `<a href="#/jarvis/${iso}" aria-label="${label}, ${dayName(iso)}">${text}</a>` : "";
  const wrong = d.problem_lines;  // null: the last pass was not read
  const panels = {
    wrong: [wrong ? `Τι πήγε στραβά (${wrong.length})` : "Τι πήγε στραβά", () => !wrong ? `<p class="neg">Το τελευταίο πέρασμα δεν διαβάστηκε.</p>` : wrong.length ? `<ul class="plain">${wrong.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p>Τίποτα στο τελευταίο πέρασμα.</p>`],
    report: ["Αναφορά της μέρας", () => !d.report_md ? `<p class="muted">Δεν υπάρχει ακόμα αναφορά. Γράφεται μετά τη συνεδρία, ή μετά το βραδινό όταν δεν έχει συνεδρία.</p>` :
      `${shown ? `<nav class="day-nav" aria-label="Μέρα"><span>${step(older, `‹ ${shortDate(older)}`, "Προηγούμενη")}</span><b>${dayName(shown)}</b><span>${step(newer, `${shortDate(newer)} ›`, "Επόμενη")}</span></nav>` : ""}<div class="report">${markdown(d.report_md)}</div>`],
    results: ["Αποτελέσματα εταιρειών", () => d.results_md ? `<div class="report">${markdown(d.results_md.replace(/^# .*\n+/, ""))}</div>` : `<p class="muted">Δεν έχει γίνει ακόμα ανάγνωση.</p>`],
    chat: ["Παλιότερες ερωτήσεις", () => d.chat.slice().reverse().map(jarvisTurn).join("") || `<p class="muted">Καμία ακόμα.</p>`],
    owner: ["Τι περιμένει, αναλυτικά", () => `<p>${esc(d.owner || "άγνωστο")}</p>`],
    about: ["Τι κάνει ο Jarvis", () => `<p>Ελέγχει το βραδινό και τη συνεδρία, τρέχει τους ελέγχους που έφτασαν και σου φέρνει προτάσεις. Δεν αλλάζει τίποτα μόνος του. Όταν η πρόταση αφορά ένα δίδαγμα, το «Ναι» σου το εφαρμόζει ο ίδιος στο επόμενο πέρασμα. Ό,τι αλλάζει κώδικα γίνεται μαζί με το Claude.</p>`],
  };
  const n = d.proposals.length;
  app.innerHTML = `<div class="page jarvis"><div class="page-head"><h1 class="sr-only">Jarvis</h1>
      <p class="home-big" id="jarvis-says"></p><div>${homeWaits(d.waits || { unknown: ["τι περιμένει"] })}</div></div>
    <div class="proposals">${proposals}</div>
    <div class="ask"><label for="chat-q" class="sr-only">Ερώτηση στον Jarvis</label><textarea id="chat-q" class="chat-box" maxlength="500" placeholder="Ρώτα τον Jarvis, π.χ. Τι πήγε στραβά σήμερα;"></textarea>
      <button id="chat-send" class="primary">Ρώτα</button></div>
    <p id="chat-wait" class="muted page-head hidden" role="status">Σκέφτεται… 1 με 2 λεπτά, η πρώτη ερώτηση λίγο παραπάνω.</p>
    <div id="chat-log" aria-live="polite"></div>
    ${panelButtons(panels)}</div>`;
  const says = (left) => { document.getElementById("jarvis-says").textContent = left === 1 ? "Μία πρόταση περιμένει το ναι ή το όχι σου" : left ? `${fmt(left, 0)} προτάσεις περιμένουν το ναι ή το όχι σου` : "Καμία πρόταση δεν περιμένει απόφαση"; };
  says(n);
  wirePanels(panels, day === "wrong" ? "wrong" : day ? "report" : null);
  document.querySelectorAll(".jarvis-proposal").forEach((card) => {
    card.querySelectorAll("button[data-decision]").forEach((b) => b.addEventListener("click", async () => {
      card.querySelectorAll("button").forEach((x) => (x.disabled = true));
      try {
        await post("/api/actions/jarvis-decision", { proposal_id: card.dataset.id, decision: b.dataset.decision, note: card.querySelector(".note").value.trim() });
        toast(`Καταγράφηκε: ${DECISION_GR[b.dataset.decision]}.`);
        card.remove(); says(app.querySelectorAll(".jarvis-proposal").length); refreshJarvisBadge();
      } catch (e) { toast("Δεν καταγράφηκε: " + e.message, true); card.querySelectorAll("button").forEach((x) => (x.disabled = false)); }
    }));
  });
  const send = document.getElementById("chat-send"), box = document.getElementById("chat-q"), wait = document.getElementById("chat-wait"), log = document.getElementById("chat-log");
  send.addEventListener("click", async () => {
    const question = box.value.trim();
    if (!question) return;
    send.disabled = true; wait.classList.remove("hidden");
    try {
      const res = await post("/api/actions/jarvis-chat", { question });
      log.insertAdjacentHTML("afterbegin", jarvisTurn({ question, ...res }));
      box.value = "";
    } catch (e) { toast("Δεν απάντησε: " + e.message, true); }
    finally { send.disabled = false; wait.classList.add("hidden"); }
  });
}
async function refreshJarvisBadge() {
  try {
    const d = await api("/api/jarvis", { background: true });
    const b = document.getElementById("jarvis-badge");
    b.textContent = d.proposals.length || ""; b.classList.toggle("hidden", !d.proposals.length);
    health.proposals = d.proposals.length; updateTodayBadge();
  } catch (e) { /* the page still works without the badge */ }
}

async function route() {
  const hash = decodeURIComponent(location.hash.slice(1) || "/");
  const [, page, arg] = hash.split("/");
  route.turn = (route.turn || 0) + 1;
  clearInterval(route.timer);
  clearTimeout(route.slow);
  window.scrollTo(0, 0);  // a new page starts at its top (the timed refreshes keep the reader's place)
  // a slow page (the first read of a large table) says it is loading instead of leaving the old page in place
  const slow = route.slow = setTimeout(() => { app.innerHTML = `<p class="muted">Φόρτωση… Η πρώτη ανάγνωση μεγάλων πινάκων μπορεί να πάρει μερικά δευτερόλεπτα.</p>`; }, 600);
  try {
    if (!page) { await pageToday(); route.timer = setInterval(() => (location.hash === "" || location.hash === "#/") && pageToday().catch(homeStale), 60000); }
    else if (page === "run") { await pageStatus(); route.timer = setInterval(() => location.hash === "#/run" && pageStatus().catch(() => {}), 30000); }
    else if (page === "screener") await pageScreener();
    else if (page === "symbol" && arg) await pageSymbol(arg);
    else if (page === "sectors") await pageSectors(arg);
    else if (page === "agents") await pageAgents();
    else if (page === "review") await pageReview(arg);
    else if (page === "pending") await pagePending();
    else if (page === "shadow") await pageShadow();
    else if (page === "reports") await pageReports(arg);
    else if (page === "trading") await pageTrading(arg);
    else if (page === "jarvis") await pageJarvis(arg);
    else if (page === "live") { await pageLive(); route.timer = setInterval(() => location.hash === "#/live" && pageLive().catch(() => {}), 30000); }
    else app.innerHTML = `<p class="muted">Η σελίδα δεν υπάρχει.</p>`;
  } catch (e) {
    app.innerHTML = `<h1>Κάτι δεν πήγε καλά</h1><p class="muted">${esc(e.message)}</p>`;
  } finally {
    clearTimeout(slow);
  }
}
window.addEventListener("hashchange", route);
route();
refreshHealth();
setInterval(refreshHealth, 60000);
refreshJarvisBadge();
tickClocks();
setInterval(tickClocks, 20000);
refreshLiveDot();
setInterval(refreshLiveDot, 120000);
