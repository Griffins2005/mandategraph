import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { loadAttacks } from "./server/attacks.mjs";
import { allocate } from "./server/allocate.mjs";
import { loadEvidence } from "./server/evidence.mjs";
import { loadGraph } from "./server/graph.mjs";
import { loadIdentity } from "./server/identity.mjs";
import { loadStory } from "./server/story.mjs";
import { preview } from "./server/preview.mjs";
import { runWorkflow } from "./server/workflow.mjs";

export default defineConfig({
  plugins: [
    react(),
    {
      name: "mandate-api",
      configureServer(server) {
        server.middlewares.use("/api/preview", async (req, res) => {
          if (req.method !== "POST") {
            res.statusCode = 405;
            res.end();
            return;
          }
          try {
            const chunks = [];
            for await (const chunk of req) chunks.push(chunk);
            const payload = JSON.parse(Buffer.concat(chunks).toString() || "{}");
            const body = await preview(payload);
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
        server.middlewares.use("/api/attacks", async (_req, res) => {
          try {
            const body = await loadAttacks();
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
        server.middlewares.use("/api/allocate", async (req, res) => {
          if (req.method !== "POST") {
            res.statusCode = 405;
            res.end();
            return;
          }
          try {
            const chunks = [];
            for await (const chunk of req) chunks.push(chunk);
            const payload = JSON.parse(Buffer.concat(chunks).toString() || "{}");
            const body = await allocate(payload);
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
        server.middlewares.use("/api/evidence", async (_req, res) => {
          try {
            const body = await loadEvidence();
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
        server.middlewares.use("/api/workflow", async (req, res) => {
          if (req.method !== "POST") {
            res.statusCode = 405;
            res.end();
            return;
          }
          try {
            const chunks: Buffer[] = [];
            for await (const chunk of req) chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
            const raw = Buffer.concat(chunks).toString("utf8").trim();
            const objective = raw ? JSON.parse(raw) : undefined;
            const body = await runWorkflow(objective);
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
        server.middlewares.use("/api/story", async (_req, res) => {
          try {
            const body = await loadStory();
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
        server.middlewares.use("/api/identity", async (_req, res) => {
          try {
            const body = await loadIdentity();
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
        server.middlewares.use("/api/graph", async (_req, res) => {
          try {
            const body = await loadGraph();
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify(body));
          } catch (error) {
            res.statusCode = 500;
            res.setHeader("content-type", "application/json");
            res.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
          }
        });
      },
    },
  ],
  server: { port: 5173 },
});
