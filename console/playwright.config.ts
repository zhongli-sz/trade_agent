import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "tests",
  workers: 1,
  timeout: 30000,
  expect: { timeout: 9000 },
  use: {
    baseURL: "http://127.0.0.1:5180",
    channel: process.env.PW_CHANNEL || "chrome",
    viewport: { width: 1366, height: 870 },
  },
  webServer: {
    command: "npm run dev -- --port 5180 --strictPort",
    url: "http://127.0.0.1:5180/v1/agents",
    env: {
      QTRADE_STUDIO_DIR: "",
      QTRADE_EMPLOYEE_CODEX_MODEL: "",
      QTRADE_EMPLOYEE_JEV_MODEL: "",
      QTRADE_EMPLOYEE_CHAT_MODEL: "",
      QTRADE_EMPLOYEE_OLLAMA_MODEL: "",
      QTRADE_API_URL: "",
      QTRADE_DEMO_TARGET: "",
      QTRADE_DEMO_SECRET: "",
    },
    reuseExistingServer: false,
  },
});
