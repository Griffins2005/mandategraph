import { execFile } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const exec = promisify(execFile);
const here = path.dirname(fileURLToPath(import.meta.url));
const backend = path.resolve(here, "../../backend");

export async function loadIdentity() {
  const { stdout } = await exec(path.join(backend, ".venv/bin/python"), ["-m", "app.identity.registry"], {
    cwd: backend,
    timeout: 30_000,
    maxBuffer: 1_000_000,
  });
  return JSON.parse(stdout);
}
