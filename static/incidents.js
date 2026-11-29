"use strict";

const byId = (id) => document.getElementById(id);
const detail = byId("detail");
const feed = document.body.dataset.feed;
const dateFormat = new Intl.DateTimeFormat("es-ES", {
  dateStyle: "short", timeStyle: "short", timeZone: "Europe/Madrid",
});
const timeFormat = new Intl.DateTimeFormat("es-ES", {
  hour: "2-digit", minute: "2-digit", second: "2-digit",
});
const numberFormat = new Intl.NumberFormat("es-ES");
let incidents = [];
let today;
let activeLoad;
let selectedId;
let resolving = false;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderOverview() {
  const counts = new Map();
  let resolved = 0;
  for (const incident of incidents) {
    const day = incident.created_at.slice(0, 10);
    counts.set(day, (counts.get(day) || 0) + 1);
    if (incident.resolved_at) resolved += 1;
  }
  const pending = incidents.length - resolved;
  for (const [id, value] of Object.entries({
    total: incidents.length, pending, resolved, today: counts.get(today) || 0,
    "legend-pending": pending, "legend-resolved": resolved,
  })) {
    byId(id).textContent = numberFormat.format(value);
  }
  const rate = incidents.length ? resolved / incidents.length * 100 : 0;
  byId("rate").textContent = incidents.length ? Math.round(rate) + "%" : "—";
  byId("donut").style.setProperty("--share", rate + "%");
  byId("donut").style.setProperty("--track", pending ? "var(--amber)" : "var(--line)");

  const period = Number(byId("period").value);
  const end = new Date(today + "T00:00:00Z");
  const days = Array.from({length: period}, (_, index) => {
    const date = new Date(end);
    date.setUTCDate(end.getUTCDate() - period + index + 1);
    const key = date.toISOString().slice(0, 10);
    return {label: key.slice(8) + "/" + key.slice(5, 7), count: counts.get(key) || 0};
  });
  const step = Math.ceil(Math.max(1, ...days.map(({count}) => count)) / 4);
  byId("scale").replaceChildren(
    ...[4, 3, 2, 1, 0].map((level) => element("span", numberFormat.format(level * step))),
  );
  const trend = byId("trend");
  trend.classList.toggle("long", period > 7);
  trend.replaceChildren(...days.map(({label, count}) => {
    const column = element("div", undefined, "trend-day");
    column.setAttribute("role", "listitem");
    column.title = label + " · " + count + (count === 1 ? " parte" : " partes");
    const track = element("div", undefined, "bar-track");
    const bar = element("div", undefined, "bar");
    bar.style.setProperty("--height", count / (4 * step) * 100 + "%");
    track.append(bar);
    column.append(
      element("span", column.title, "sr-only"), track,
      element("span", label, "day-label"),
    );
    column.lastChild.setAttribute("aria-hidden", "true");
    return column;
  }));
}

function formatDate(value) {
  return dateFormat.format(new Date(value));
}

function normalize(text) {
  return text.toLocaleLowerCase("es").normalize("NFD").replace(/\p{Diacritic}/gu, "");
}

function renderTable() {
  const search = normalize(byId("search").value.trim());
  const status = byId("status").value;
  const matching = incidents.filter((incident) => {
    const group = incident.resolved_at ? "closed" : "open";
    const haystack = normalize("#" + incident.id + " " + incident.description + " " + incident.location);
    return (status === "all" || status === group) && haystack.includes(search);
  });
  const records = byId("records");
  const focusedId = records.contains(document.activeElement) && document.activeElement.dataset.id;
  records.replaceChildren(...matching.map((incident) => {
    const row = element("tr");
    const state = element("td");
    state.append(element("span", incident.resolved_at ? "Resuelta" : "Pendiente",
      incident.resolved_at ? "pill closed" : "pill open"));
    const action = element("td");
    const button = element("button", "Ver parte", "button");
    button.type = "button";
    button.dataset.id = incident.id;
    button.setAttribute("aria-label", "Ver parte " + incident.id);
    button.addEventListener("click", () => openDetail(incident));
    action.append(button);
    row.append(
      element("td", "#" + incident.id), element("td", incident.description),
      element("td", incident.location), element("td", formatDate(incident.created_at)), state, action,
    );
    return row;
  }));
  if (focusedId) records.querySelector('[data-id="' + focusedId + '"]')?.focus();
  byId("row-count").textContent =
    numberFormat.format(matching.length) + " de " + numberFormat.format(incidents.length) + " partes";
  const empty = byId("empty");
  empty.hidden = matching.length !== 0;
  empty.textContent = incidents.length
    ? "No hay partes que coincidan con los filtros."
    : "Todavía no hay partes. Di «anota una incidencia» dentro de Recordatorios en el reloj.";
}

function showDetail(incident) {
  byId("detail-id").textContent = "PARTE #" + incident.id;
  byId("detail-description").textContent = incident.description;
  byId("detail-location").textContent = incident.location;
  byId("detail-created").textContent = formatDate(incident.created_at);
  byId("detail-status").textContent = incident.resolved_at
    ? "Resuelta · " + formatDate(incident.resolved_at) : "Pendiente";
  const button = byId("resolve");
  if (incident.resolved_at && document.activeElement === button) byId("detail-close").focus();
  button.hidden = Boolean(incident.resolved_at);
}

function openDetail(incident) {
  selectedId = incident.id;
  byId("detail-error").hidden = true;
  showDetail(incident);
  detail.showModal();
}

function load() {
  if (!activeLoad && !resolving) {
    activeLoad = fetchFeed().finally(() => { activeLoad = undefined; });
  }
  return activeLoad;
}

async function fetchFeed() {
  byId("refresh").disabled = true;
  try {
    const response = await fetch(feed, {cache: "no-store", signal: AbortSignal.timeout(8000)});
    if (!response.ok) throw new Error("No se pudieron cargar los partes.");
    const data = await response.json();
    if (today !== data.today || JSON.stringify(incidents) !== JSON.stringify(data.incidents)) {
      incidents = data.incidents;
      today = data.today;
      renderOverview();
      renderTable();
      const selected = incidents.find(({id}) => id === selectedId);
      if (detail.open && selected) showDetail(selected);
    }
    byId("error").hidden = true;
    byId("sync").textContent = "Actualizado " + timeFormat.format(new Date());
  } catch {
    byId("sync").textContent = "Sin conexión";
    const error = byId("error");
    error.textContent = "No se pudo actualizar el panel. Comprueba que el backend esté en marcha.";
    error.hidden = false;
  } finally {
    byId("refresh").disabled = false;
  }
}

async function resolveSelected() {
  if (resolving) return;
  resolving = true;
  const incidentId = selectedId;
  const button = byId("resolve");
  button.disabled = true;
  byId("detail-error").hidden = true;
  try {
    await activeLoad;
    const url = feed.replace(/\/datos$/, "/" + incidentId + "/resolver");
    const response = await fetch(url, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: "{}",
      signal: AbortSignal.timeout(8000),
    });
    if (!response.ok) throw new Error("No se pudo resolver el parte.");
  } catch {
    const error = byId("detail-error");
    error.textContent = "No se pudo confirmar el cambio. Actualiza el panel y vuelve a intentarlo.";
    error.hidden = false;
  } finally {
    resolving = false;
    button.disabled = false;
    await load();
  }
}

byId("refresh").addEventListener("click", load);
byId("period").addEventListener("change", () => { if (today) renderOverview(); });
byId("search").addEventListener("input", () => { if (today) renderTable(); });
byId("status").addEventListener("change", () => { if (today) renderTable(); });
byId("resolve").addEventListener("click", resolveSelected);
document.querySelectorAll("nav a").forEach((link) => link.addEventListener("click", () => {
  document.querySelector(".nav-active").classList.remove("nav-active");
  link.classList.add("nav-active");
}));
load();
setInterval(() => { if (!document.hidden) load(); }, 10000);
