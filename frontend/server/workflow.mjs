import { execFile } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const exec = promisify(execFile);
const here = path.dirname(fileURLToPath(import.meta.url));
const backend = path.resolve(here, "../../backend");

export async function runWorkflow(objective) {
  const commissioned = objective && Object.keys(objective).length > 0;
  const args = commissioned
    ? ["-m", "app.agents.commission", JSON.stringify(objective)]
    : ["-m", "app.agents.orchestrator"];
  const { stdout } = await exec(path.join(backend, ".venv/bin/python"), args, {
    cwd: backend,
    timeout: 20_000,
    maxBuffer: 1_000_000,
  });
  return JSON.parse(stdout);
}
