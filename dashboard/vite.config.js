import { defineConfig } from "vite";

const target = "http://127.0.0.1:8000";
export default defineConfig({
  server: {proxy: {"/runs": target}},
  preview: {proxy: {"/runs": target}},
});
