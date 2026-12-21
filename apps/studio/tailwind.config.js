/** @type {import('tailwindcss').Config} */
// Spanstack brand palette. No webfonts are loaded (offline / no external
// assets): font stacks name the brand fonts first and fall back to
// system fonts when they are not installed locally.
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        spanstack: {
          navy: "#101426", // Midnight Navy (background)
          panel: "#161B33",
          panel2: "#1C2242",
          indigo: "#6366F1", // Spanstack Indigo
          violet: "#8B5CF6", // Electric Violet
          cyan: "#06B6D4", // Neon Cyan
          cloud: "#F8FAFC", // Cloud White
          slate: "#64748B", // Slate
          border: "#262D52",
        },
      },
      fontFamily: {
        heading: ["'Space Grotesk'", "Inter", "system-ui", "sans-serif"],
        sans: ["Inter", "system-ui", "-apple-system", "'Segoe UI'", "sans-serif"],
        mono: ["'JetBrains Mono'", "ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
