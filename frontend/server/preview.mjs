import { execFile } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const exec = promisify(execFile);
const here = path.dirname(fileURLToPath(import.meta.url));
const backend = path.resolve(here, "../../backend");

export async function preview(payload) {
  const { stdout } = await exec(
    path.join(backend, ".venv/bin/python"),
    ["-m", "app.blockchain.simulate", JSON.stringify(payload)],
    { cwd: backend, timeout: 90_000, maxBuffer: 2_000_000 },
  );
  return JSON.parse(stdout);
}
