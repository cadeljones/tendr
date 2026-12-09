import { defineConfig } from "@playwright/test";

export default defineConfig({
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 12_000 },
  use: {
    baseURL: process.env.BASE_URL ?? "http://localhost:8080",
    channel: "chromium",
    launchOptions: {
      args: ["--disable-gpu"],
      ignoreDefaultArgs: ["--disable-dev-shm-usage"],
    },
    trace: "retain-on-failure",
  },
});
