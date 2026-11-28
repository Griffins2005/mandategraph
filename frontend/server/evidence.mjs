import { execFile } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const exec = promisify(execFile);
const here = path.dirname(fileURLToPath(import.meta.url));
const backend = path.resolve(here, "../../backend");

let cached = null;
let cachedAt = 0;

export async function loadEvidence() {
  if (cached && Date.now() - cachedAt < 20_000) return cached;
  const { stdout } = await exec(path.join(backend, ".venv/bin/python"), ["-m", "app.report"], {
    cwd: backend,
    timeout: 60_000,
    maxBuffer: 2_000_000,
  });
  cached = JSON.parse(stdout);
  cachedAt = Date.now();
  return cached;
}
