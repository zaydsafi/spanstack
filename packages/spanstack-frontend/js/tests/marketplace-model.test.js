// Spanstack Studio Marketplace pure model (static/marketplace-model.js).
// Run: node --test packages/spanstack-frontend/js/tests/*.test.js
import assert from "node:assert/strict";
import test from "node:test";

import {
  buildInstallPayload, escapeHtml, filterPackages, formatDownloads,
  formatRating, installBadge, packageCardHtml, sortPackages, updatesHtml,
} from "../../../spanstack-studio/src/spanstack_studio/static/marketplace-model.js";

const PACKAGES = [
  { name: "hello-world", version: "1.0.0", description: "Greets <b>you</b>",
    author: "Hasas Tech", category: "utilities", keywords: ["hello"],
    permissions: [], downloads: 1500, rating: 4.5, reviews: 2, featured: true,
    installed_version: "1.0.0", published_at: "2026-12-01" },
  { name: "audit-logger", version: "2.0.0", description: "Audit trail",
    author: "Hasas Tech", category: "security", keywords: ["audit"],
    permissions: ["database"], downloads: 20, rating: null, reviews: 0,
    installed_version: "1.0.0", published_at: "2026-12-10" },
];

test("formatting helpers", () => {
  assert.equal(formatRating(4.5, 2), "4.5 ★ (2 reviews)");
  assert.equal(formatRating(null, 0), "No ratings yet");
  assert.equal(formatDownloads(1500), "1.5k downloads");
  assert.equal(formatDownloads(1), "1 download");
  assert.equal(escapeHtml('<a href="x">'), "&lt;a href=&quot;x&quot;&gt;");
});

test("filter and sort", () => {
  assert.deepEqual(filterPackages(PACKAGES, "audit").map((p) => p.name), ["audit-logger"]);
  assert.deepEqual(filterPackages(PACKAGES, "", "utilities").map((p) => p.name),
    ["hello-world"]);
  assert.deepEqual(sortPackages(PACKAGES, "recent").map((p) => p.name),
    ["audit-logger", "hello-world"]);
  assert.deepEqual(sortPackages(PACKAGES, "rating").map((p) => p.name),
    ["hello-world", "audit-logger"]);
});

test("badges, payload and card html escape everything", () => {
  assert.equal(installBadge(PACKAGES[0]), "Installed");
  assert.equal(installBadge(PACKAGES[1]), "Update to 2.0.0");
  assert.deepEqual(buildInstallPayload("x", { enable: true }),
    { name: "x", enable: true });
  const card = packageCardHtml(PACKAGES[0]);
  assert.match(card, /hello-world/);
  assert.match(card, /Featured/);
  assert.doesNotMatch(card, /<b>you<\/b>/);
  assert.match(card, /&lt;b&gt;you&lt;\/b&gt;/);
  assert.match(updatesHtml([{ name: "a", installed: "1.0.0", latest: "2.0.0" }]),
    /1\.0\.0 → 2\.0\.0/);
  assert.match(updatesHtml([]), /up to date/);
});
