import { defineConfig, type ProxyOptions } from "vite";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig(async ({ command }) => {
  const live = process.env.QTRADE_API_URL;
  const demo = command === "serve" && !live;
  const key = process.env.QTRADE_DEMO_SECRET || randomBytes(32).toString("hex");
  let target = live || process.env.QTRADE_DEMO_TARGET;
  if (demo && !target) {
    const proc = spawn(
      "uv",
      ["run", "--frozen", "--extra", "ocr", "python", "examples/console_demo.py"],
      {
        cwd: "..",
        env: { ...process.env, DEMO_KEY: key },
        stdio: ["ignore", "pipe", "inherit"],
      },
    );
    process.on("exit", () => proc.kill());
    proc.on("exit", () => process.exit(1));
    const [data] = await once(proc.stdout, "data");
    target = "http://127.0.0.1:" + data.toString().trim();
    process.env.QTRADE_DEMO_TARGET = target;
    process.env.QTRADE_DEMO_SECRET = key;
  }
  return {
    plugins: [react(), tailwindcss()],
    build: {
      rollupOptions: { output: { manualChunks: { charts: ["recharts"] } } },
    },
    base: "./",
    define: { __DEMO__: JSON.stringify(demo) },
    server: {
      host: "127.0.0.1",
      proxy: target
        ? {
            "/v1/": {
              target,
              configure(
                proxy: Parameters<NonNullable<ProxyOptions["configure"]>>[0],
              ) {
                if (demo)
                  proxy.on("proxyReq", (outgoing, request) => {
                    if (
                      !request.headers.authorization &&
                      !request.url?.split("?")[0].endsWith("/invoke")
                    )
                      outgoing.setHeader("Authorization", "Bearer " + key);
                  });
              },
            },
          }
        : undefined,
    },
  };
});
