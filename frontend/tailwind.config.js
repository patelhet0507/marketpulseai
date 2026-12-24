/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "#060a12",
        panel: "#0b1220",
        panel2: "#0f182a",
        line: "#1c2942",
        muted: "#8b98b3",
        ink: "#e7edf9",
        accent: { DEFAULT: "#4f8cff", soft: "#1e3a6e" },
        bull: "#2fd6a0",
        bear: "#ff5f7e",
        warn: "#f2b544",
        info: "#61b7ff",
      },
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "SFMono-Regular", "Consolas", "monospace"],
      },
      boxShadow: {
        panel: "0 1px 0 rgba(255,255,255,0.03) inset, 0 12px 30px rgba(0,0,0,0.35)",
        glow: "0 0 0 1px rgba(79,140,255,0.25), 0 0 24px rgba(79,140,255,0.12)",
      },
      backgroundImage: {
        "grid-faint":
          "linear-gradient(rgba(255,255,255,0.025) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.025) 1px, transparent 1px)",
      },
      backgroundSize: { grid: "32px 32px" },
      animation: {
        "fade-in": "fadeIn 0.25s ease-out",
        pulse: "pulse 2s cubic-bezier(0.4, 0, 0.6, 1) infinite",
      },
      keyframes: {
        fadeIn: { from: { opacity: "0", transform: "translateY(3px)" }, to: { opacity: "1", transform: "none" } },
      },
    },
  },
  plugins: [],
};
