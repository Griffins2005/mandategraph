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
};
