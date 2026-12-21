// Spanstack Studio Marketplace view — pure helpers (Milestone 12, node-tested).
// No DOM access here: formatting, filtering/sorting and card HTML with
// every interpolated value escaped.

export function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function formatRating(rating, reviews) {
  if (rating === null || rating === undefined) return "No ratings yet";
  const count = Number(reviews || 0);
  return `${Number(rating).toFixed(1)} ★ (${count} review${count === 1 ? "" : "s"})`;
}

export function formatDownloads(downloads) {
  const value = Number(downloads || 0);
  if (value >= 1000000) return `${(value / 1000000).toFixed(1)}M downloads`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k downloads`;
  return `${value} download${value === 1 ? "" : "s"}`;
}

/** Client-side filter mirroring the API search (name/desc/author/keywords). */
export function filterPackages(packages, query = "", category = "") {
  const needle = String(query).trim().toLowerCase();
  return (packages || []).filter((pkg) => {
    if (category && pkg.category !== category) return false;
    if (!needle) return true;
    const haystack = [pkg.name, pkg.description, pkg.author, ...(pkg.keywords || [])]
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  });
}

export function sortPackages(packages, sort = "downloads") {
  const list = [...(packages || [])];
  if (sort === "rating") {
    list.sort((a, b) => (b.rating || 0) - (a.rating || 0) || a.name.localeCompare(b.name));
  } else if (sort === "name") {
    list.sort((a, b) => a.name.localeCompare(b.name));
  } else if (sort === "recent") {
    list.sort((a, b) => String(b.published_at || "").localeCompare(String(a.published_at || "")));
  } else {
    list.sort((a, b) => (b.downloads || 0) - (a.downloads || 0) || a.name.localeCompare(b.name));
  }
  return list;
}

/** "Installed", "Update to 1.2.0" or "" for a browse card. */
export function installBadge(pkg) {
  if (!pkg.installed_version) return "";
  if (pkg.installed_version === pkg.version) return "Installed";
  return `Update to ${pkg.version}`;
}

export function buildInstallPayload(name, { enable = false, versionRange = null } = {}) {
  const payload = { name: String(name), enable: !!enable };
  if (versionRange) payload.version_range = String(versionRange);
  return payload;
}

export function packageCardHtml(pkg) {
  const badge = installBadge(pkg);
  const permissions = (pkg.permissions || []).length
    ? `<div class="muted">Permissions: ${escapeHtml(pkg.permissions.join(", "))}</div>`
    : "";
  return `<article class="market-card" data-package="${escapeHtml(pkg.name)}">
    <div class="market-card-head"><strong>${escapeHtml(pkg.name)}</strong>
      <span class="muted">v${escapeHtml(pkg.version)}</span>
      ${pkg.featured ? '<span class="market-badge">Featured</span>' : ""}
      ${badge ? `<span class="market-badge">${escapeHtml(badge)}</span>` : ""}</div>
    <p>${escapeHtml(pkg.description || "")}</p>
    <div class="muted">${escapeHtml(pkg.author || "")} · ${escapeHtml(pkg.category || "")}</div>
    <div class="muted">${escapeHtml(formatRating(pkg.rating, pkg.reviews))} ·
      ${escapeHtml(formatDownloads(pkg.downloads))}</div>
    ${permissions}
    <div class="row">
      <button data-market-detail="${escapeHtml(pkg.name)}">Details</button>
      <button data-market-install="${escapeHtml(pkg.name)}">${
        pkg.installed_version ? "Update" : "Install"
      }</button>
    </div>
  </article>`;
}

export function updatesHtml(updates) {
  if (!updates?.length) return '<p class="muted">Everything is up to date.</p>';
  return updates
    .map(
      (update) =>
        `<div class="item">${escapeHtml(update.name)}: ${escapeHtml(update.installed)} → ` +
        `${escapeHtml(update.latest)} ` +
        `<button data-market-install="${escapeHtml(update.name)}">Update</button></div>`,
    )
    .join("");
}
