export type Mandate = {
  id: number;
  parent: number | null;
  issuer: string;
  holder: string;
  scope: number;
  budget: number;
  spent: number;
  allocated: number;
  available: number;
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

export type Graph = {
  contract: { index: number; subindex: number };
  module: string;
  balance: number;
  mandates: Mandate[];
  receipts: Receipt[];
};
