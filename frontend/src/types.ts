export type Mandate = {
  id: number;
  parent: number | null;
  issuer: string;
  holder: string;
  evaluator?: string;
  scope: number;
  budget: string;
  spent: string;
  refunded?: string;
  allocated: string;
  available: string;
  active_children?: number;
  expires: string;
  claim_grace_ms?: number;
  delegable: boolean;
  revoked: boolean;
  revoked_at?: string;
  closed: boolean;
};

export type Receipt = {
  ok: boolean;
  kind: string;
  hash: string;
  summary: string;
  detail: string;
};

export type AgentVerdict = {
  role: string;
  ok: boolean;
  detail: string;
};

export type EvidenceReport = {
  ok: boolean;
  tx: string;
  error?: string;
  settlement?: {
    mandate_id: number;
    operation: string;
    cost: number;
    paid_to: string;
    receipt: string;
    evidence: string;
  };
  agents: AgentVerdict[];
};

export type Attack = {
  name: string;
  blocked: boolean;
  detail: string;
  kind: "policy" | "testnet";
};

export type AttackReport = {
  ok: boolean;
  attacks: Attack[];
};

export type AllocationRow = {
  name: string;
  budget: number;
  scope: number;
};

export type Allocation = {
  ok: boolean;
  root_budget: number;
  reserved: number;
  available: number;
  accepted: AllocationRow[];
  rejected: (AllocationRow & { reason: string; available: number }) | null;
};

export type WorkflowStep = {
  actor: string;
  action: string;
  ok: boolean;
  detail: string;
};

export type WorkflowCall = {
  entrypoint: string;
  role: string;
  signer: string;
  amount: number;
  authorized: boolean;
  reason: string;
  submitted: boolean;
  signed: boolean;
  awaiting_signature: boolean;
};

export type AccountBinding = {
  role: string;
  id: string;
  address: string | null;
  bound: boolean;
};

export type VoucherRequest = {
  entrypoint: string;
  status: string;
  target_contract_version?: string;
  preview_only?: boolean;
  evaluator: string;
  submitter: string;
  submitted: boolean;
  domain: string;
  signing_bytes_hex: string;
  voucher: {
    network_id: number;
    contract: { index: number; subindex: number };
    mandate_id: number;
    operation: number;
    cost: number;
    claim_deadline: string;
  };
};

export type WorkflowReport = {
  execution: string;
  chain_submitted: boolean;
  identity: string;
  accounts: string[];
  bindings: AccountBinding[];
  steps: WorkflowStep[];
  calls: WorkflowCall[];
  vouchers?: VoucherRequest[];
  spent: number;
  refunded: number;
};

export type Graph = {
  version?: string;
  source?: string;
  contract: { index: number; subindex: number };
  module: string;
  block: string;
  balance: string;
  mandates: Mandate[];
  receipts: Receipt[];
  explorer?: string;
  roles?: Record<string, string>;
  note?: string;
};

export type IdentityRole = {
  role: string;
  account: string;
  ok: boolean;
  cis8004_registered: boolean;
  error?: string;
};

export type RegistrySample = {
  token_id: string;
  owner_account: string;
  agent_wallet: string;
  status?: string;
  owner_matches_wallet: boolean;
  mandategraph_role: boolean;
  binding: string;
  live_query: boolean;
  note: string;
};

export type IdentityReport = {
  ok: boolean;
  registry: { index: number; subindex: number };
  roles: IdentityRole[];
  sample?: RegistrySample;
  note?: string;
};

export type StoryStep = {
  n: number;
  name: string;
  ok: boolean;
  hash: string;
  summary: string;
  detail: string;
};

export type StoryReport = {
  chain_submitted_by_this_report: boolean;
  registry_checked_during_settlement: boolean;
  live_delegation_depth: number;
  deeper_delegation: string;
  steps: StoryStep[];
  settlement: {
    hash: string;
    cost_micro_ccd: number;
    fee_micro_ccd: number;
    evidence: string;
    via_voucher: boolean;
  };
  reference_task: {
    ok: boolean;
    reason: string;
    commit: string;
    file_count?: number;
    evidence_hex: string;
    matches_on_chain_evidence: boolean;
    note: string;
  };
  reconciliation: {
    ok: boolean;
    technical_reclaim: string;
    economic_reclaim: string;
  };
  historical_artifact?: {
    matches_voucher_evidence?: boolean;
    task_id?: string;
    mandate_id?: number;
    artifact_sha256?: string;
    note?: string;
  };
};

export type CommissionReport = {
  ok: boolean;
  status: string;
  execution: string;
  chain_submitted: boolean;
  reason: string;
  plan?: { depth?: number; budget?: number; jobs?: { name: string; budget: number; holder: string }[] };
  artifacts?: { name: string; file_count?: number; evidence_hex: string; accepted: boolean; reason: string }[];
  incorporation?: { sha256: string; worker_evidence: string; subcontractor_evidence: string } | null;
  voucher?: { status: string; reason: string };
  live_submission?: { status: string; reason: string };
};
