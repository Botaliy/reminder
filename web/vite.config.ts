import preact from "@preact/preset-vite";
import { defineConfig } from "vite";

export default defineConfig({
  // Relative URLs: the same build works at /, at /todo/ behind nginx and as a Mini App.
  base: "./",
  plugins: [preact()],
  server: {
    // `npm run dev` talks to the Python server (scripts/dev_web.py).
    proxy: { "/api": "http://localhost:8790" },
  },
});
