#!/usr/bin/env bash
# Spanstack frontend CI: build one generated template (or run the JS SDK
# test suite) exactly the way a user would.
#
# Usage: scripts/ci-frontend.sh <react|vue|next|nuxt|sdk>
#
# Template legs: generate the app with the Spanstack CLI into a temp dir,
# npm install, typecheck, build. SDK leg: install the JS workspace plus
# react/vue/jsdom (uncommitted, --no-save) so the render tests really run
# instead of skipping, then run the full node test suite.
#
# Works locally and in GitHub Actions (node 22/24). Requires: node, npm,
# and uv with the workspace synced (`uv sync`) for the generator CLI.
# Set KEEP_CI_FRONTEND_TMP=1 to keep the generated project for debugging.
set -euo pipefail

LEG="${1:-}"
case "$LEG" in
  react|vue|next|nuxt|sdk) ;;
  *)
    echo "usage: $0 <react|vue|next|nuxt|sdk>" >&2
    exit 2
    ;;
esac

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SDK_DIR="$REPO_ROOT/packages/spanstack-frontend/js"

step() { echo ""; echo "==> [ci-frontend:$LEG] $*"; }

step "node $(node --version), npm $(npm --version)"

if [ "$LEG" = "sdk" ]; then
  cd "$SDK_DIR"
  step "npm install (JS workspace: @spanstack/* links)"
  npm install --no-audit --no-fund
  step "install render-test frameworks (--no-save; SDKs stay zero-dependency)"
  # Pinned to the versions the templates ship; jsdom pinned per
  # tests/render.test.js header.
  npm install --no-save --no-audit --no-fund \
    react@19.3.1 react-dom@19.3.1 vue@3.5.48 jsdom@31.3.0
  step "node --test tests/*.test.js (render tests must run, not skip)"
  # Capture output so we can fail loudly if the render tests skipped
  # (that would mean the framework install silently did not take).
  TEST_LOG="$(mktemp)"
  trap 'rm -f "$TEST_LOG"' EXIT
  node --test tests/*.test.js 2>&1 | tee "$TEST_LOG"
  if grep -q "react/react-dom/vue/jsdom not installed" "$TEST_LOG"; then
    echo "ERROR: render tests skipped — react/vue/jsdom not resolved" >&2
    exit 1
  fi
  step "sdk leg OK"
  exit 0
fi

# --- Template legs -------------------------------------------------------
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/spanstack-ci-$LEG.XXXXXX")"
cleanup() {
  if [ "${KEEP_CI_FRONTEND_TMP:-}" = "1" ]; then
    echo "==> [ci-frontend:$LEG] keeping generated project at $TMP_DIR"
  else
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT

APP_NAME="ci-$LEG-app"
step "generate $LEG frontend with Spanstack CLI into $TMP_DIR/$APP_NAME"
cd "$REPO_ROOT"
# --sdk-path is embedded in the generated package.json as file: deps, so
# pass an absolute path: the generated app lives outside the repo.
uv run spanstack create frontend "$APP_NAME" \
  --framework "$LEG" \
  --directory "$TMP_DIR" \
  --sdk-path "$SDK_DIR"

cd "$TMP_DIR/$APP_NAME"
if [ -f package-lock.json ]; then
  step "npm ci"
  npm ci --no-audit --no-fund
else
  step "npm install (template ships no lockfile)"
  npm install --no-audit --no-fund
fi

step "npm run typecheck"
npm run typecheck

step "npm run build"
npm run build

step "$LEG leg OK"
