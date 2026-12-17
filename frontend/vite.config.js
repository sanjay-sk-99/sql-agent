import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// No proxy here -- the backend (http://localhost:8000) is called directly,
// cross-origin. FastAPI's CORSMiddleware is what allows that; see api/main.py.
export default defineConfig({
  plugins: [react()],
});
