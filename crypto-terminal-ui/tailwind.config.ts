import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/**/*.{ts,tsx}",
    ,
  ],
  theme: {
    extend: {
      colors: {
        term: {
          bg: "#000000",
          panel: "#0a0c0f",
          panel2: "#0f1318",
          border: "#1c2530",
          grid: "#11161c",
          text: "#c8d6e5",
          dim: "#5b6b7c",
          amber: "#ffb000",
          green: "#00e08a",
          red: "#ff3b5c",
          cyan: "#22d3ee",
          blue: "#3b82f6",
        },
      },
      fontFamily: {
        mono: ["var(--font-mono)", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
