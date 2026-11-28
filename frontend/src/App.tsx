import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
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
import type { Allocation, AttackReport, EvidenceReport, Graph, Mandate } from "./types";

const CONTRACT_URL =
  "https://testnet.ccdscan.io/?dcount=1&dentity=contract&dcontractAddressIndex=13175&dcontractAddressSubIndex=0";

function ccd(micro: number) {
  return `${(micro / 1_000_000).toLocaleString("en-US", { maximumFractionDigits: 6 })} CCD`;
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
          <dd>{ccd(mandate.closed ? 0 : mandate.available)}</dd>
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

  return (
    <section className="sandbox">
      <h2>Allocation sandbox</h2>
      <p className="hashes">Root budget 100 CCD. Scope read and analyze.</p>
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
        <button type="button" onClick={() => check(rows)}>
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
      {problem ? <p className="blocked">{problem}</p> : null}
      {result ? (
        <p className={result.ok ? "ok" : "blocked"}>
          <strong>
            {result.ok
              ? `Within authorized budget. ${ccd(result.reserved)} reserved and ${ccd(result.available)} available.`
              : `Blocked: ${result.rejected?.name} ${result.rejected?.reason}. ${ccd(result.available)} still available.`}
          </strong>
        </p>
      ) : (
        <p className="hashes">Checking the reservation…</p>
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

function Entrypoints() {
  const [pending, setPending] = useState<string | null>(null);
  const [decision, setDecision] = useState<{ name: string; allowed: boolean; reason: string } | null>(null);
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
        setDecision({ name: action.name, allowed: Boolean(result.allowed), reason: String(result.reason) });
      })
      .catch((reason: unknown) => setProblem(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setPending(null));
  };

  return (
    <section className="sandbox">
      <h2>Entrypoint preview</h2>
      <p className="hashes">Runs the live contract rules. Nothing is submitted.</p>
      <div className="sandbox-actions">
        {PREVIEWS.map((action) => (
          <button key={action.name} type="button" onClick={() => run(action)} disabled={pending !== null}>
            {pending === action.name ? "Reading…" : action.name}
          </button>
        ))}
      </div>
      {problem ? <p className="blocked">{problem}</p> : null}
      {decision ? (
        <p className={decision.allowed ? "ok" : "blocked"}>
          <strong>
            {decision.name}: {decision.allowed ? "authorized" : decision.reason}
          </strong>
        </p>
      ) : null}
    </section>
  );
}

function GraphCanvas({ nodes, edges }: { nodes: Node[]; edges: Edge[] }) {
  const { fitView } = useReactFlow();

  useEffect(() => {
    if (nodes.length === 0) return;
    const fit = () => fitView({ padding: 0.18, duration: 0 });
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
      fitViewOptions={{ padding: 0.18 }}
      nodesDraggable={false}
      nodesConnectable={false}
      elementsSelectable={false}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={18} color="#d9d3c7" />
      <Controls showInteractive={false} />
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
        position: { x: stacked ? 24 : 24 + depth * 390, y: here },
        data: mandate,
        draggable: false,
      });
      if (mandate.parent !== null) {
        edges.push({
          id: `${mandate.parent}-${mandate.id}`,
          source: String(mandate.parent),
          target: String(mandate.id),
          label: mandate.closed ? "closed" : `${ccd(mandate.budget)} reserved`,
        });
      }
      const next = place(mandate.id, depth + 1, stacked ? here + 220 : here);
      cursor = Math.max(next, here + 210);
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
  const [stacked, setStacked] = useState(() => window.matchMedia("(max-width: 860px)").matches);

  useEffect(() => {
    const query = window.matchMedia("(max-width: 860px)");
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
          <a href={CONTRACT_URL}>Contract 13175,0</a>
          <strong>{graph ? ccd(graph.balance) : "—"}</strong>
          <span>held by the contract</span>
          <button type="button" onClick={refresh} disabled={loading}>
            {loading ? "Reading chain…" : "Refresh"}
          </button>
        </div>
      </header>
      {error ? <p className="banner">{error}</p> : null}
      <section className="workspace">
        <div className="canvas">
          <ReactFlowProvider>
            <GraphCanvas nodes={flow.nodes} edges={flow.edges} />
          </ReactFlowProvider>
        </div>
        <aside>
          <Sandbox />
          <Entrypoints />
          <section className="evidence">
            <h2>Adversarial checks</h2>
            {(attacks?.attacks ?? []).map((attack) => (
              <p key={attack.name} className={attack.blocked ? "ok" : "blocked"}>
                <strong>
                  {attack.name} {attack.blocked ? "blocked" : "got through"}
                </strong>
                <span>{attack.detail}</span>
              </p>
            ))}
            {attacks ? null : <p className="hashes">Running the checks…</p>}
          </section>
          <section className="evidence">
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
              <p className="hashes">Reading the settlement transaction…</p>
            )}
          </section>
          <h2>Recorded transactions</h2>
          <ol>
            {(graph?.receipts ?? []).map((receipt) => (
              <li key={receipt.hash} className={receipt.ok ? "ok" : "blocked"}>
                <a href={txUrl(receipt.hash)}>{receipt.summary}</a>
                <span>{receipt.detail}</span>
                <code>{receipt.hash.slice(0, 16)}…</code>
              </li>
            ))}
          </ol>
        </aside>
      </section>
    </main>
  );
}
