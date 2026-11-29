export type Mandate = {
  id: number;
  parent: number | null;
  issuer: string;
  holder: string;
  scope: number;
  budget: string;
  spent: string;
  allocated: string;
  available: string;
  expires: string;
  delegable: boolean;
  revoked: boolean;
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
  signer: string;
  amount: number;
  authorized: boolean;
  reason: string;
  submitted: boolean;
};

export type WorkflowReport = {
  execution: string;
  chain_submitted: boolean;
  identity: string;
  accounts: string[];
  steps: WorkflowStep[];
  calls: WorkflowCall[];
  spent: number;
  refunded: number;
};

export type Graph = {
  contract: { index: number; subindex: number };
  module: string;
  block: string;
  balance: string;
  mandates: Mandate[];
  receipts: Receipt[];
};
