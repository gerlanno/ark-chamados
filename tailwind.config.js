/** @type {import('tailwindcss').Config} */
// Tokens de cor adaptados do Radix Colors v3 (MIT, https://www.radix-ui.com/colors):
// escalas indigo / indigo-dark (marca e Navy) e slate (neutros puxados para o azul).
// Decisões em docs/superpowers/specs/2026-12-03-redesign-navy-design.md.
module.exports = {
  darkMode: "class",
  content: [
    "./templates/**/*.html",
    "./static/js/**/*.js",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"IBM Plex Sans"', "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        mono: ['"IBM Plex Mono"', "ui-monospace", "Consolas", "monospace"],
      },
      colors: {
        // Navy do logo (#17295E) + indigo-dark do Radix: sidebar, modo escuro.
        navy: {
          200: "#d6e1ff", // indigo-dark-12
          300: "#9eb1ff", // indigo-dark-11
          400: "#5472e4", // indigo-dark-10
          500: "#3a4f97", // indigo-dark-7
          600: "#304384", // indigo-dark-6
          700: "#253974", // indigo-dark-5
          800: "#1d2e62", // indigo-dark-4
          900: "#17295e", // logo ARK
          950: "#0f1b40",
        },
        // Ação primária, foco e seleção (Radix indigo).
        brand: {
          50: "#f7f9ff", // indigo-2
          100: "#edf2fe", // indigo-3
          200: "#e1e9ff", // indigo-4
          300: "#c1d0ff", // indigo-6
          400: "#8da4ef", // indigo-8
          500: "#3e63dd", // indigo-9
          600: "#3358d4", // indigo-10
          700: "#2a47b0", // indigo-10 escurecido (hover/texto)
          800: "#1f2d5c", // indigo-12
        },
        // Neutros (Radix slate). Substitui o slate do Tailwind em todas as telas.
        slate: {
          50: "#f9f9fb", // slate-2
          100: "#f0f0f3", // slate-3
          200: "#e0e1e6", // slate-5
          300: "#cdced6", // slate-7
          400: "#8b8d98", // slate-9 (placeholder/ícones)
          500: "#60646c", // slate-11 (texto secundário, 6:1)
          600: "#4d5058",
          700: "#3b3e45",
          800: "#2a2d33",
          900: "#1c2024", // slate-12
          950: "#111113",
        },
      },
      boxShadow: {
        xs: "0 1px 2px 0 rgb(23 41 94 / 0.06)",
        "2xs": "0 1px 1px 0 rgb(23 41 94 / 0.05)",
        pop: "0 12px 32px -8px rgb(15 27 64 / 0.28), 0 4px 10px -4px rgb(15 27 64 / 0.12)",
      },
      backdropBlur: {
        xs: "2px",
      },
    },
  },
  plugins: [],
};
