# Icons

Generated from the Connected-S logo (`assets/spanstack-logo.svg` at the
repo root) with the Tauri CLI, and committed so desktop bundles build
without a manual icon step:

```sh
# rasterize logo to 1024x1024 PNG, then from apps/studio/:
npm run tauri -- icon /path/to/spanstack-1024.png
```

Committed set: `32x32.png`, `64x64.png`, `128x128.png`,
`128x128@2x.png`, `icon.png` (512), `icon.icns` (macOS),
`icon.ico` (Windows), plus Windows Store `Square*Logo.png` /
`StoreLogo.png`. iOS/Android icon folders from the generator are not
committed (desktop-only app).
