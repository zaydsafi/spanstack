// Spanstack Studio — Marketplace view (Milestone 12).
// Lazy-loaded by app.js the first time the Marketplace view is opened, so
// a missing /api/marketplace backend never breaks Studio startup.
// Talks to /api/marketplace/* (see marketplace-model.js for pure helpers).
// The default registry is local/private (<workspace>/.spanstack/registry);
// a hosted public marketplace is PLANNED.
import {
  buildInstallPayload, escapeHtml, formatDownloads, formatRating,
  packageCardHtml, updatesHtml,
} from "./marketplace-model.js";

const $ = (id) => document.getElementById(id);

let api = null;
let note = () => {};
let started = false;

const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });

function banner(message) {
  const el = $("market-banner");
  el.hidden = !message;
  el.textContent = message || "";
}

async function guard(action) {
  try {
    banner("");
    await action();
  } catch (err) {
    banner(err.message);
    note(`marketplace: ${err.message}`);
  }
}

async function loadBrowse() {
  const query = $("market-q").value.trim();
  const category = $("market-category").value;
  const sort = $("market-sort").value;
  const params = new URLSearchParams({ q: query, sort });
  if (category) params.set("category", category);
  const data = await api(`/api/marketplace/browse?${params}`);
  const picker = $("market-category");
  const current = picker.value;
  picker.innerHTML =
    '<option value="">All categories</option>' +
    (data.categories || [])
      .map(
        (entry) =>
          `<option value="${escapeHtml(entry.name)}">${escapeHtml(entry.name)} (${entry.packages})</option>`,
      )
      .join("");
  picker.value = current;
  $("market-packages").innerHTML = data.packages.length
    ? data.packages.map(packageCardHtml).join("")
    : '<p class="muted">No packages found. Publish one to the local registry ' +
      "with <code>spanstack package publish</code>.</p>";
  $("market-trending").innerHTML = (data.trending || [])
    .slice(0, 5)
    .map(
      (pkg) =>
        `<div class="item" data-market-detail="${escapeHtml(pkg.name)}">` +
        `${escapeHtml(pkg.name)} <span class="muted">${escapeHtml(formatDownloads(pkg.downloads))}</span></div>`,
    )
    .join("");
  wireCards();
}

async function loadInstalled() {
  const [{ packages }, { updates }] = await Promise.all([
    api("/api/marketplace/installed"),
    api("/api/marketplace/updates"),
  ]);
  $("market-installed").innerHTML = packages.length
    ? packages
        .map(
          (pkg) =>
            `<div class="item">${escapeHtml(pkg.name)} ` +
            `<span class="muted">v${escapeHtml(pkg.version)}</span></div>`,
        )
        .join("")
    : '<p class="muted">Nothing installed yet.</p>';
  $("market-updates").innerHTML = updatesHtml(updates);
  wireCards();
}

async function showDetail(name) {
  const { package: pkg } = await api(`/api/marketplace/packages/${encodeURIComponent(name)}`);
  const versions = (pkg.versions || [])
    .map(
      (version) =>
        `<div class="item">v${escapeHtml(version.version)}` +
        `${version.yanked ? ' <span class="market-badge">yanked</span>' : ""} ` +
        `<span class="muted">${escapeHtml(formatDownloads(version.downloads))}</span></div>`,
    )
    .join("");
  const reviews = (pkg.reviews_list || [])
    .map(
      (review) =>
        `<div class="item">${escapeHtml(review.user)} — ${review.rating} ★ ` +
        `${escapeHtml(review.text || "")}</div>`,
    )
    .join("");
  // readme_html is server-sanitized (escaped, then a markdown subset).
  $("market-detail").innerHTML = `
    <h2>${escapeHtml(pkg.name)} <span class="muted">v${escapeHtml(pkg.version || "")}</span></h2>
    <p>${escapeHtml(pkg.description || "")}</p>
    <div class="muted">${escapeHtml(pkg.author || "")} · ${escapeHtml(pkg.category || "")} ·
      ${escapeHtml(formatRating(pkg.rating, pkg.reviews))} ·
      ${escapeHtml(formatDownloads(pkg.downloads))}</div>
    <div class="row"><button data-market-install="${escapeHtml(pkg.name)}">${
      pkg.installed_version ? "Update" : "Install"
    }</button></div>
    <div class="market-readme">${pkg.readme_html || ""}</div>
    <h3>Versions</h3>${versions || '<p class="muted">No versions.</p>'}
    <h3>Reviews</h3>${reviews || '<p class="muted">No reviews yet.</p>'}`;
  wireCards();
}

async function install(name) {
  const enable = $("market-enable").checked;
  const result = await post("/api/marketplace/install", buildInstallPayload(name, { enable }));
  note(`installed ${Object.entries(result.installed).map(([n, v]) => `${n}@${v}`).join(", ")}`);
  await Promise.all([loadBrowse(), loadInstalled()]);
}

function wireCards() {
  document.querySelectorAll("[data-market-detail]").forEach((el) => {
    el.onclick = () => guard(() => showDetail(el.dataset.marketDetail));
  });
  document.querySelectorAll("[data-market-install]").forEach((el) => {
    el.onclick = () => guard(() => install(el.dataset.marketInstall));
  });
}

export function initMarketplace(context) {
  api = context.api;
  note = context.note || note;
  if (started) return;
  started = true;
  $("market-search").addEventListener("click", () => guard(loadBrowse));
  $("market-q").addEventListener("keydown", (event) => {
    if (event.key === "Enter") guard(loadBrowse);
  });
  $("market-category").addEventListener("change", () => guard(loadBrowse));
  $("market-sort").addEventListener("change", () => guard(loadBrowse));
  $("market-refresh").addEventListener("click", () =>
    guard(async () => Promise.all([loadBrowse(), loadInstalled()])),
  );
  guard(async () => {
    const info = await api("/api/marketplace/info");
    $("market-registry").textContent = info.available
      ? `Registry: ${info.registry} (hosted public registry: ${info.hosted_public_registry})`
      : "spanstack-registry is not installed; Marketplace unavailable.";
    await Promise.all([loadBrowse(), loadInstalled()]);
  });
}
