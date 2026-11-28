import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The built interface is served by the Python server, from inside the package.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/son_of_anton/web", emptyOutDir: true, chunkSizeWarningLimit: 4000 },
});
