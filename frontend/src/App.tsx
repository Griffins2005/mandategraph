import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Controls,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { Allocation, AttackReport, EvidenceReport, Graph, Mandate, WorkflowReport } from "./types";

const CONTRACT_URL =
  "https://testnet.ccdscan.io/?dcount=1&dentity=contract&dcontractAddressIndex=13175&dcontractAddressSubIndex=0";

function ccd(micro: string | number) {
  const value = BigInt(micro);
  const sign = value < 0n ? "-" : "";
  const abs = value < 0n ? -value : value;
  const whole = (abs / 1_000_000n).toString();
  const fraction = (abs % 1_000_000n).toString().padStart(6, "0").replace(/0+$/, "");
  return `${sign}${fraction ? `${whole}.${fraction}` : whole} CCD`;
}

function percent(part: string, total: string) {
  const whole = BigInt(total);
  if (whole <= 0n) return 0;
  return Math.min(100, Number((BigInt(part) * 10_000n) / whole) / 100);
}

function short(address: string) {
  return `${address.slice(0, 6)}…${address.slice(-4)}`;
}

function scopeLabel(scope: number) {
  const names = [];
  if (scope & 1) names.push("read");
  if (scope & 2) names.push("analyze");
  const rest = scope & ~3;
  if (rest) names.push(`0x${rest.toString(16)}`);
  return names.length ? names.join(" · ") : "none";
}

function txUrl(hash: string) {
  return `https://testnet.ccdscan.io/?dcount=1&dentity=transaction&dhash=${hash}`;
}

function statusLabel(mandate: Mandate) {
  if (mandate.closed) return "Closed";
  if (mandate.revoked) return "Revoked";
  return null;
}

function MandateNode({ data }: NodeProps) {
  const mandate = data as Mandate & { label: string };
  const status = statusLabel(mandate);
  const className = [
    "mandate",
    mandate.parent === null ? "root" : "",
    mandate.closed ? "closed" : "",
    mandate.revoked && !mandate.closed ? "revoked" : "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <article className={className}>
      <Handle type="target" position={Position.Left} />
      <p className="eyebrow">
        {mandate.parent === null ? "Root" : "Child"} · id {mandate.id}
        {status ? ` · ${status}` : ""}
      </p>
      <h2>{short(mandate.holder)}</h2>
      <p className="scope">{scopeLabel(mandate.scope)}</p>
      <div className="track" aria-hidden="true">
        <span style={{ width: `${percent(mandate.spent, mandate.budget)}%` }} />
      </div>
      <dl>
        <div>
          <dt>Budget</dt>
          <dd>{ccd(mandate.budget)}</dd>
        </div>
        <div>
          <dt>Reserved</dt>
          <dd>{ccd(mandate.allocated)}</dd>
        </div>
        <div>
          <dt>Spent</dt>
          <dd>{ccd(mandate.spent)}</dd>
        </div>
        <div>
          <dt>Available</dt>
          <dd>{ccd(mandate.closed ? "0" : mandate.available)}</dd>
        </div>
      </dl>
      <Handle type="source" position={Position.Right} />
    </article>
  );
}

const nodeTypes = { mandate: MandateNode };

type Draft = { name: string; ccd: string; scope: number };

const STARTER_ROWS: Draft[] = [
  { name: "data", ccd: "25", scope: 1 },
  { name: "analysis", ccd: "35", scope: 2 },
  { name: "validation", ccd: "15", scope: 1 },
];

function microFromCcd(value: string) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed < 0) return 0;
  return Math.round(parsed * 1_000_000);
}

function Sandbox() {
  const [rows, setRows] = useState<Draft[]>(STARTER_ROWS);
  const [result, setResult] = useState<Allocation | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const check = useCallback((next: Draft[]) => {
    setProblem(null);
    fetch("/api/allocate", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        root_budget: 100_000_000,
        parent_scope: 3,
        requests: next.map((row) => ({
          name: row.name.trim() || "request",
          budget: microFromCcd(row.ccd),
          scope: row.scope,
        })),
      }),
    })
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body.error ?? response.statusText);
        setResult(body as Allocation);
      })
      .catch((reason: unknown) => setProblem(reason instanceof Error ? reason.message : String(reason)));
  }, []);

  useEffect(() => {
    check(STARTER_ROWS);
  }, [check]);

  const edit = (index: number, patch: Partial<Draft>) => {
    setRows(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, ...patch } : row)));
  };

  const reservedShare =
    result && result.root_budget > 0 ? Math.min(100, (result.reserved / result.root_budget) * 100) : 0;

  return (
    <section className="sandbox panel">
      <h2>Allocation sandbox</h2>
      <p className="lede">Root budget 100 CCD. Scope read and analyze.</p>
      <div className="columns" aria-hidden="true">
        <span>Name</span>
        <span>CCD</span>
        <span>Scope</span>
      </div>
      {rows.map((row, index) => (
        <div className="row" key={index}>
          <input
            aria-label={`${row.name || "request"} name`}
            value={row.name}
            onChange={(event) => edit(index, { name: event.target.value })}
          />
          <input
            aria-label={`${row.name || "request"} CCD`}
            inputMode="decimal"
            value={row.ccd}
            onChange={(event) => edit(index, { ccd: event.target.value })}
          />
          <select
            aria-label={`${row.name || "request"} scope`}
            value={row.scope}
            onChange={(event) => edit(index, { scope: Number(event.target.value) })}
          >
            <option value={1}>read</option>
            <option value={2}>analyze</option>
          </select>
        </div>
      ))}
      <div className="sandbox-actions">
        <button className="solid" type="button" onClick={() => check(rows)}>
          Check
        </button>
        <button
          type="button"
          onClick={() => {
            const next = [...rows, { name: "extra", ccd: "50", scope: 1 }];
            setRows(next);
            check(next);
          }}
        >
          Request 50 CCD more
        </button>
        <button
          type="button"
          onClick={() => {
            setRows(STARTER_ROWS);
            check(STARTER_ROWS);
          }}
        >
          Reset
        </button>
      </div>
      {result ? (
        <div className="meter" aria-hidden="true">
          <span style={{ width: `${reservedShare}%` }} />
        </div>
      ) : null}
      {problem ? <p className="verdict blocked">{problem}</p> : null}
      {result ? (
        <p className={result.ok ? "verdict ok" : "verdict blocked"}>
          <strong>
            {result.ok
              ? `Within authorized budget. ${ccd(result.reserved)} reserved and ${ccd(result.available)} available.`
              : `Blocked: ${result.rejected?.name} ${result.rejected?.reason}. ${ccd(result.available)} still available.`}
          </strong>
        </p>
      ) : (
        <p className="lede">Checking the reservation…</p>
      )}
    </section>
  );
}

const OWNER = "3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg";
const FUTURE = "2027-01-01T00:00:00Z";
const FRESH_RECEIPT = [9, ...Array.from({ length: 31 }, () => 0)];

const PREVIEWS: { name: string; path: string; body: Record<string, unknown> }[] = [
  {
    name: "Delegate",
    path: "/delegations",
    body: { sender: OWNER, parent: 1, holder: OWNER, scope: 1, budget: 1_000_000, expires: FUTURE },
  },
  {
    name: "Settle",
    path: "/settlements",
    body: { sender: OWNER, mandate_id: 2, operation: 1, cost: 1_000_000, receipt: FRESH_RECEIPT },
  },
  { name: "Revoke", path: "/revocations", body: { sender: OWNER, mandate_id: 1 } },
  { name: "Close", path: "/closures", body: { sender: OWNER, mandate_id: 2 } },
  { name: "Register", path: "/register", body: { sender: OWNER, agent: "new-agent" } },
  {
    name: "Create root",
    path: "/roots",
    body: { sender: OWNER, holder: OWNER, scope: 3, budget: 1_000_000, expires: FUTURE },
  },
];

function WorkflowRun() {
  const [report, setReport] = useState<WorkflowReport | null>(null);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const run = () => {
    setPending(true);
    setProblem(null);
    fetch("/api/workflow", { method: "POST" })
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body.error ?? response.statusText);
        setReport(body as WorkflowReport);
      })
      .catch((reason: unknown) => setProblem(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setPending(false));
  };

  return (
    <section className="evidence panel">
      <h2>Agent workflow</h2>
      <p className="lede">Five roles on the reference ledger. A bound account can sign its own call. Nothing is submitted.</p>
      <button className="solid" type="button" onClick={run} disabled={pending}>
        {pending ? "Running…" : "Run research"}
      </button>
      {problem ? <p className="verdict blocked">{problem}</p> : null}
      {report ? (
        <>
          <p className="verdict ok">
            <strong>
              {ccd(report.spent)} settled and {ccd(report.refunded)} refunded on the reference ledger.
            </strong>
            <span>
              {report.bindings.filter((item) => item.bound).length} of 5 roles are bound to accounts.{" "}
              {report.calls.filter((call) => call.awaiting_signature).length} calls are awaiting a signature. Nothing
              was submitted.
            </span>
          </p>
          {report.calls.map((call, index) => (
            <p key={`${call.entrypoint}-${index}`} className={call.authorized ? "ok" : "blocked"}>
              <strong>
                {call.role} {call.authorized ? call.entrypoint : "blocked"}
              </strong>
              <span>
                {call.awaiting_signature ? "Awaiting a signature from this account. Nothing was submitted." : call.reason}
              </span>
            </p>
          ))}
          {(report.vouchers ?? []).map((item) => (
            <p key={`voucher-${item.voucher.mandate_id}`} className="ok">
              <strong>
                v2 voucher{item.preview_only ? " (preview)" : ""} · mandate {item.voucher.mandate_id} ·{" "}
                {ccd(item.voucher.cost)}
              </strong>
              <span>
                Evaluator {item.evaluator} signs 132 B payload ({item.signing_bytes_hex.slice(0, 20)}…) for submitter{" "}
                {item.submitter}. Status: {item.status}
                {item.preview_only ? " Preview only: this voucher comes from the reference ledger and is not submittable." : "."}
              </span>
            </p>
          ))}
          {report.steps.map((step, index) => (
            <p key={`${step.actor}-${step.action}-${index}`} className={step.ok ? "ok" : "blocked"}>
              <strong>
                {step.actor} {step.ok ? step.action : "blocked"}
              </strong>
              <span>{step.detail}</span>
            </p>
          ))}
        </>
      ) : null}
    </section>
  );
}

function Entrypoints() {
  const [pending, setPending] = useState<string | null>(null);
  const [decision, setDecision] = useState<{
    name: string;
    allowed: boolean;
    reason: string;
    cached: boolean;
    simulated: boolean;
    block: string;
    reachedNode: boolean;
  } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const run = (action: (typeof PREVIEWS)[number]) => {
    setPending(action.name);
    setProblem(null);
    fetch("/api/preview", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ method: "POST", path: action.path, body: action.body }),
    })
      .then(async (response) => {
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error ?? response.statusText);
        const result = payload.body ?? payload;
        if (payload.status && payload.status >= 400) throw new Error(result.detail ?? result.error ?? "preview failed");
        setDecision({
          name: action.name,
          allowed: Boolean(result.allowed),
          reason: String(result.reason),
          cached: Boolean(result.cached),
          simulated: Boolean(result.simulated),
          block: typeof result.block === "string" ? result.block : "",
          reachedNode: result.reached_node !== false,
        });
      })
      .catch((reason: unknown) => setProblem(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setPending(null));
  };

  return (
    <section className="sandbox panel">
      <h2>Entrypoint preview</h2>
      <p className="lede">Simulates the contract on a finalized block. Nothing is submitted.</p>
      <div className="sandbox-actions entry-grid">
        {PREVIEWS.map((action) => (
          <button key={action.name} type="button" onClick={() => run(action)} disabled={pending !== null}>
            {pending === action.name ? "Reading…" : action.name}
          </button>
        ))}
      </div>
      {problem ? <p className="verdict blocked">{problem}</p> : null}
      {decision ? (
        <p className={decision.allowed ? "verdict ok" : "verdict blocked"}>
          <strong>
            {decision.name}: {decision.allowed && !decision.simulated ? "preview" : decision.reason}
          </strong>
          <span>
            {decision.simulated
              ? decision.reachedNode
                ? `Simulated on the contract${decision.block ? ` at block ${decision.block.slice(0, 8)}` : ""}. Nothing was submitted.`
                : "The client rejected the parameter. Nothing was submitted."
              : decision.cached
                ? "Preview against a cached contract read. A signed transaction is the authorization."
                : "Preview against the current contract read. A signed transaction is the authorization."}
          </span>
        </p>
      ) : null}
    </section>
  );
}

function GraphCanvas({ nodes, edges }: { nodes: Node[]; edges: Edge[] }) {
  const { fitView } = useReactFlow();

  useEffect(() => {
    if (nodes.length === 0) return;
    const fit = () => fitView({ padding: 0.28, duration: 0 });
    const frame = requestAnimationFrame(fit);
    window.addEventListener("resize", fit);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", fit);
    };
  }, [nodes, edges, fitView]);

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      fitView
      fitViewOptions={{ padding: 0.28 }}
      nodesDraggable={false}
      nodesConnectable={false}
      elementsSelectable={false}
      proOptions={{ hideAttribution: true }}
    >
      <Controls showInteractive={false} position="top-right" />
    </ReactFlow>
  );
}

function layout(mandates: Mandate[], stacked: boolean): { nodes: Node[]; edges: Edge[] } {
  const children = new Map<number | null, Mandate[]>();
  for (const mandate of mandates) {
    const key = mandate.parent;
    children.set(key, [...(children.get(key) ?? []), mandate]);
  }
  const nodes: Node[] = [];
  const edges: Edge[] = [];
  const place = (parent: number | null, depth: number, top: number): number => {
    let cursor = top;
    for (const mandate of children.get(parent) ?? []) {
      const here = cursor;
      nodes.push({
        id: String(mandate.id),
        type: "mandate",
        position: { x: stacked ? 48 : 48 + depth * 520, y: here },
        data: mandate,
        draggable: false,
      });
      if (mandate.parent !== null) {
        edges.push({
          id: `${mandate.parent}-${mandate.id}`,
          source: String(mandate.parent),
          target: String(mandate.id),
          label: mandate.closed ? "closed" : `${ccd(mandate.budget)} reserved`,
          style: { stroke: "#1a1a1a", strokeWidth: 1.5 },
          labelStyle: { fill: "#1a1a1a", fontSize: 12 },
          labelBgStyle: { fill: "#f6f5f1", fillOpacity: 1 },
          labelBgPadding: [8, 4],
          labelBgBorderRadius: 0,
        });
      }
      const next = place(mandate.id, depth + 1, stacked ? here + 300 : here);
      cursor = Math.max(next, here + (stacked ? 300 : 48));
    }
    return cursor;
  };
  place(null, 0, 24);
  return { nodes, edges };
}

export function App() {
  const [graph, setGraph] = useState<Graph | null>(null);
  const [evidence, setEvidence] = useState<EvidenceReport | null>(null);
  const [attacks, setAttacks] = useState<AttackReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [stacked, setStacked] = useState(() => window.matchMedia("(max-width: 980px)").matches);

  useEffect(() => {
    const query = window.matchMedia("(max-width: 980px)");
    const apply = () => setStacked(query.matches);
    query.addEventListener("change", apply);
    return () => query.removeEventListener("change", apply);
  }, []);

  const refresh = useCallback(() => {
    setLoading(true);
    setError(null);
    fetch("/api/graph")
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body.error ?? response.statusText);
        setGraph(body as Graph);
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setLoading(false));
    fetch("/api/attacks")
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body.error ?? response.statusText);
        setAttacks(body as AttackReport);
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)));
    fetch("/api/evidence")
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body.error ?? response.statusText);
        setEvidence(body as EvidenceReport);
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)));
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const flow = useMemo(
    () => (graph ? layout(graph.mandates, stacked) : { nodes: [], edges: [] }),
    [graph, stacked],
  );

  return (
    <main>
      <header>
        <div>
          <p className="eyebrow">Concordium testnet</p>
          <h1>MandateGraph</h1>
        </div>
        <div className="header-meta">
          <div className="holding">
            <span>held by the contract</span>
            <strong>{graph ? ccd(graph.balance) : "—"}</strong>
          </div>
          <div className="header-actions">
            <a href={CONTRACT_URL}>Contract 13175,0</a>
            {graph ? (
              <span className="pill">{graph.mandates.every((mandate) => mandate.closed) ? "Tree closed" : "Tree open"}</span>
            ) : null}
            {graph?.source ? (
              <span className="pill">
                {graph.source === "grpc-v2-indexer" ? "gRPC v2 indexer" : graph.source}
                {graph.version ? ` · ${graph.version}` : ""}
              </span>
            ) : null}
            <button className="solid" type="button" onClick={refresh} disabled={loading}>
              {loading ? "Reading chain…" : "Refresh"}
            </button>
          </div>
        </div>
      </header>
      {error ? <p className="banner">{error}</p> : null}
      <section className="workspace">
        <div className="stage">
          <p className="canvas-note">
            {graph
              ? `${graph.mandates.length} mandates on contract 13175,0 (${graph.version ?? "v1"} via ${
                  graph.source === "grpc-v2-indexer" ? "gRPC v2 indexer" : graph.source ?? "concordium-client"
                }). ${ccd(graph.balance)} still held. Block ${graph.block.slice(0, 8)}.`
              : loading
                ? "Reading the contract…"
                : "No mandates loaded."}
          </p>
          <div className="canvas">
            <ReactFlowProvider>
              <GraphCanvas nodes={flow.nodes} edges={flow.edges} />
            </ReactFlowProvider>
          </div>
        </div>
        <aside>
          <Sandbox />
          <WorkflowRun />
          <Entrypoints />
          <section className="evidence panel">
            <h2>Adversarial checks</h2>
            {(attacks?.attacks ?? []).map((attack) => (
              <p key={attack.name} className={attack.blocked ? "ok" : "blocked"}>
                <strong>
                  {attack.name} {attack.blocked ? "blocked" : "got through"}
                </strong>
                <span>
                  {attack.kind === "testnet" ? "Recorded testnet. " : "Policy check. "}
                  {attack.detail}
                </span>
              </p>
            ))}
            {attacks ? null : <p className="lede">Running the checks…</p>}
          </section>
          <section className="evidence panel">
            <h2>Execution evidence</h2>
            {evidence?.error ? <p className="blocked">{evidence.error}</p> : null}
            {(evidence?.agents ?? []).map((agent) => (
              <p key={agent.role} className={agent.ok ? "ok" : "blocked"}>
                <strong>
                  {agent.role} {agent.ok ? "accepted" : "rejected"}
                </strong>
                <span>{agent.detail}</span>
              </p>
            ))}
            {evidence?.settlement ? (
              <p className="hashes">
                <code>receipt {evidence.settlement.receipt.slice(0, 4)}…</code>
                <code>evidence {evidence.settlement.evidence.slice(0, 4)}…</code>
              </p>
            ) : (
              <p className="lede">Reading the settlement transaction…</p>
            )}
          </section>
          <section className="panel">
            <h2>Recorded transactions</h2>
            <ol>
              {(graph?.receipts ?? []).map((receipt) => (
                <li key={receipt.hash} className={receipt.ok ? "ok" : "blocked"}>
                  <span className="mark" aria-hidden="true" />
                  <div className="tx">
                    <a href={txUrl(receipt.hash)}>{receipt.summary}</a>
                    <span>{receipt.detail}</span>
                    <code>{receipt.hash.slice(0, 16)}…</code>
                  </div>
                </li>
              ))}
            </ol>
          </section>
        </aside>
      </section>
    </main>
  );
}
