# Icons — generation required before bundling

Status: **no binary icons are committed yet.** `tauri.conf.json` already
references the standard generated set:

- `32x32.png`
- `128x128.png`
- `128x128@2x.png`
- `icon.icns` (macOS)
- `icon.ico` (Windows)

Generate them from the Connected-S logo (repo root: `assets/spanstack-logo.svg`,
copied for the frontend at `../src/assets/spanstack-logo.svg`) with the Tauri
CLI on a desktop machine. The CLI wants a square PNG of at least 1024×1024
as input, so first rasterize the SVG, then run the icon command:

```sh
# from apps/studio/, after `npm install`
# 1. Rasterize the logo to a 1024x1024 PNG with any SVG tool, e.g.:
#      rsvg-convert -w 1024 -h 1024 ../../assets/spanstack-logo.svg -o /tmp/spanstack-1024.png
#    (or Inkscape / ImageMagick / a browser export)
# 2. Generate the full icon set into src-tauri/icons/:
npm run tauri -- icon /tmp/spanstack-1024.png
```

`npm run tauri build` will fail at the bundling step until these files
exist — that is expected for this source-only foundation milestone
(DESKTOP-BUILD-NOT-VERIFIED, see `../../README.md`).
