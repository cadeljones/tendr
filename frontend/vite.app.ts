import tailwind from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export function appConfig(app: "provider" | "triage", port: number) {
  return defineConfig({
    base: `/${app}/`,
    plugins: [react(), tailwind()],
    server: {
      host: "0.0.0.0",
      port,
      strictPort: true,
      ws: { path: "hmr" },
    },
  });
}
