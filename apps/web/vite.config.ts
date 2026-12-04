import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the browser talks to one origin and Vite plays the role of the production gateway:
// each /api path goes to the service that owns it.
const IDENTITY = "http://127.0.0.1:6811";
const MONITORS = "http://127.0.0.1:6812";
const NOTIFIER = "http://127.0.0.1:6814";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 6173,
    strictPort: true,
    proxy: {
      "/api/auth": IDENTITY,
      "/api/me": IDENTITY,
      "/api/monitors": MONITORS,
      "/api/health": MONITORS,
      // service-to-service calls use the same routing table as production
      "/internal/identity": IDENTITY,
      "/internal/monitors": MONITORS,
      "/internal/notifier": NOTIFIER,
    },
  },
});
