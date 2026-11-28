import { execFile } from "node:child_process";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const exec = promisify(execFile);
const here = path.dirname(fileURLToPath(import.meta.url));
const contractDir = path.resolve(here, "../../contracts/mandate");
const schema = path.join(contractDir, ".deploy/schema.bin");
const grpc = ["--grpc-ip", "grpc.testnet.concordium.com", "--grpc-port", "20000", "--secure"];

const receipts = [
  {
    ok: true,
    kind: "deploy",
    hash: "1dfcd53081e5e8b06b456e66fe97584127f03ccb00e3d421966b7c71fa63be0e",
    summary: "Module deployed",
    detail: "420.75 CCD",
  },
  {
    ok: true,
    kind: "init",
    hash: "632cc22323be04fca1b532c9f0a30b0207938a0d9a045e4744c975276203f0ae",
    summary: "Contract 13175,0 initialized",
    detail: "8.82 CCD",
  },
  {
    ok: true,
    kind: "registerAgent",
    hash: "1abfe0896f01a84dc1b1b024751020d08b992009f5e1a42915c0f5839feeae50",
    summary: "Owner registered as an agent",
    detail: "8.19 CCD",
  },
  {
    ok: true,
    kind: "createRoot",
    hash: "2316876cc05dbc8dadcaea852486f4af18c8ab381599ed6cab6f174eb5847bf0",
    summary: "Root funded with 100 CCD",
    detail: "9.30 CCD",
  },
  {
    ok: true,
    kind: "delegate",
    hash: "7fb0dd750dcb640fc2a154f41481712a410eb7ae0177ce20a508b9fa91d95e5e",
    summary: "Child reserved 60 CCD",
    detail: "11.19 CCD",
  },
  {
    ok: false,
    kind: "delegate",
    hash: "a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4",
    summary: "50 CCD overspend rejected",
    detail: "BudgetExceeded · code -15 · 5.61 CCD",
  },
  {
    ok: true,
    kind: "settle",
    hash: "90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821",
    summary: "Paid 25 CCD on mandate 2",
    detail: "13.84 CCD",
  },
  {
    ok: true,
    kind: "revoke",
    hash: "ba83c4956cf9529b56353f02198b99fc2f9e6161a611329eb5f0725e9249c8ab",
    summary: "Root revoked",
    detail: "8.73 CCD",
  },
  {
    ok: true,
    kind: "close",
    hash: "2c69df9a3d77f00a82582bd15dfd9e25f64f53efa65ac4fd3d53377f756b2b6d",
    summary: "Child closed, 35 CCD released",
    detail: "10.06 CCD",
  },
  {
    ok: true,
    kind: "close",
    hash: "45f9d52ff8950e0387935fb08d49bea0f7d8fd23ac06bde1208e09f4f20025ff",
    summary: "Root closed, 75 CCD refunded",
    detail: "11.10 CCD",
  },
];

function stripAnsi(text) {
  return text.replace(/\u001b\[[0-9;]*m/g, "");
}

function extractJson(text) {
  const start = text.indexOf("{");
  if (start < 0) return null;
  let depth = 0;
  for (let i = start; i < text.length; i += 1) {
    if (text[i] === "{") depth += 1;
    else if (text[i] === "}") {
      depth -= 1;
      if (depth === 0) return JSON.parse(text.slice(start, i + 1));
    }
  }
  return null;
}

function parentId(parent) {
  if (parent && Array.isArray(parent.Some)) return Number(parent.Some[0]);
  return null;
}

async function invoke(id) {
  const dir = await mkdtemp(path.join(tmpdir(), "mandategraph-"));
  const parameter = path.join(dir, "id.json");
  await writeFile(parameter, `${id}\n`);
  try {
    const { stdout, stderr } = await exec(
      "concordium-client",
      [
        ...grpc,
        "contract",
        "invoke",
        "mandategraph",
        "--entrypoint",
        "getMandate",
        "--parameter-json",
        parameter,
        "--schema",
        schema,
        "--energy",
        "10000",
      ],
      { timeout: 60000, maxBuffer: 2_000_000 },
    );
    return stripAnsi(`${stdout}\n${stderr}`);
  } catch (error) {
    const stdout = error.stdout ?? "";
    const stderr = error.stderr ?? "";
    return stripAnsi(`${stdout}\n${stderr}\n${error.message}`);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

function normalize(id, raw) {
  const budget = Number(raw.budget);
  const spent = Number(raw.spent);
  const allocated = Number(raw.allocated);
  return {
    id,
    parent: parentId(raw.parent),
    issuer: raw.issuer,
    holder: raw.holder,
    scope: Number(raw.scope),
    budget,
    spent,
    allocated,
    available: budget - spent - allocated,
    expires: raw.expires,
    delegable: Boolean(raw.delegable),
    revoked: Boolean(raw.revoked),
    closed: Boolean(raw.closed),
  };
}

let cached = null;
let cachedAt = 0;

export async function loadGraph() {
  if (cached && Date.now() - cachedAt < 20_000) return cached;
  const mandates = [];
  for (let id = 1; id <= 16; id += 1) {
    const text = await invoke(id);
    if (text.includes("UnknownMandate")) break;
    const raw = extractJson(text);
    if (!raw || raw.budget === undefined) {
      throw new Error(`Could not read mandate ${id}.\n${text.slice(0, 500)}`);
    }
    mandates.push(normalize(id, raw));
  }
  // A closed child's spend is already rolled into its parent, so counting
  // both would understate the CCD still held by the contract.
  const balance = mandates.reduce((sum, mandate) => {
    if (mandate.parent === null) return sum + mandate.budget - mandate.spent;
    if (mandate.closed) return sum;
    return sum - mandate.spent;
  }, 0);
  cached = {
    contract: { index: 13175, subindex: 0 },
    module: "68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749",
    balance,
    mandates,
    receipts,
  };
  cachedAt = Date.now();
  return cached;
}
