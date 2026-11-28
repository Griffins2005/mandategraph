# Threat model

The contract trusts the Concordium account that signs the transaction. It does not trust a name inside the parameter.

## Enforced on chain

- The owner is the only account that can register an agent or fund a root.
- The parent holder is the only account that can delegate.
- The configured evaluator is the only account that can settle. Naming the evaluator in a parameter is not enough.
- A child cannot widen scope or extend expiry.
- A child budget cannot exceed the parent's available balance, and the reservation is atomic.
- A receipt cannot be reused. A zero receipt or zero evidence is rejected.
- A revoked, closed, or expired ancestor blocks new delegation and settlement.
- Close refuses a mandate that still has reserved children, and refuses an active mandate.
- Integer overflow fails the call. A failed CCD transfer fails the call, so `spent` does not increase.
- Depth is capped at 8.

## Accepted limits

Agents are an allowlist the owner maintains. The contract does not read CIS-8004 registry tokens, so a registered account is not a verified identity.

Evidence is the 32 bytes submitted with `settle`. The contract stores them and does not recompute a hash of an off-chain artifact.

Rejected calls are not written into contract events. The rejection is the chain transaction itself. The page keeps those hashes in a recorded list.

The deployed module was not a verifiable build, and the event schema is not embedded, so explorers show `settle` events as raw bytes. The transaction parameter still contains the receipt, evidence, cost, and mandate id.

The demo uses one account for owner, evaluator, and holder. The rules still check those roles separately. A second account would be required to show them as different parties.

Previews in the API and on the page do not move CCD. Signing remains in `concordium-client`.
