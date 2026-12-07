# V2 evidence, contract `<13269, 0>`

This directory is the public record. It contains no keys. A clean checkout can show this deployment without `contracts/mandate/.deploy-v2/`.

| Field | Value |
| --- | --- |
| Network | Concordium testnet, network id 2 |
| Contract | `<13269, 0>`, name `mandategraph_v2` |
| Module | `bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598` |
| Init | height `51762740`, block `771e2e161977e35213fdbb732ad1f8995ec4bbbceb34f34654759c1470a823e6`, tx `30270d3a3d9cde071c654fc03a3780b3b964da6d69f9fba1a8411d6e76e44031` |
| Replay | `51762740` through `51763247`, reconciled block `1f9ac0068badfa9d1f9706f317e837785a5f73b5857d75f9b9a9841193e06a87` |
| Funded | 100 CCD |
| Delegated | 60 CCD |
| Settled | 25 CCD by `settleWithVoucher` |
| Refunded | 75 CCD |
| Balance | 0 CCD |

Roles. These are distinct account addresses. One identity created all four. They are not CIS-8004 agents.

| Role | Account |
| --- | --- |
| owner | `3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg` |
| orchestrator | `3xeGRMBd3JtS7MXJVz3v4SyxN6ax8mwdcDL4w8pZyKqHuHXa5E` |
| worker | `32YbTAHTmUrm2KcVF9NkweZNHufH6NipYGQMwS49BKHWy8XXgs` |
| evaluator | `396JdNWDzNvxkdrxfkGiVqmD2G2CFqRj8du8zAYFVhpLhmeweF` |

Settlement `5c5a9f618e45abf01d42580388a4d34290a26d0b503ad0a4c2fb9ad962b9ea1d` paid 25 CCD to the worker. `via_voucher` is true. Receipt `13b0b14fbb6f5c3f4bec14b4213a4fa1a83fcbbbe3cfab1445e5cbc7b1917a8b`. Evidence `9acd5510a16e777288e1103726ee8e5c966d325d9b214b1fd0c264bf6f9ac224`. The redemption fee was 23.540263 CCD. That fee is separate from the 25 CCD mandate payment. A 25 CCD settlement at this fee leaves about 1.46 CCD after the worker's transaction cost, so this deployment is not a micropayment system.

Rejected calls: overspend `-18` (`c738d8528312696f201841a2b6e9e9009c74fb7d3c6dcc102b0f1568150ccf14`), evaluator substitution `-4` (`4c23d84addf7241efa2dbd1af9b1ee4c572dadcb64e6a60201b559d38e22f7ac`), voucher replay `-25` (`39f675ebe8e598b6e7470e63bcea711a8065220d031c59b1992ec14ea4775d8c`), close inside grace `-28` (`2c95ac0be229786988a4bc98548cd321485910bfbb70ca6d45a7510f8c326f83`).

The v1 overspend code `-15` belongs to `<13175, 0>` only.

## Registry

Concordium's hosted Agent Registry MCP `contract_info` for testnet reports CIS-8004 `<12802, 0>`, module `0e57473715d1c2a364fa626b8783688db32b7fac9d0e2fc97043da91e1a7d3eb`. `agents_by_owner` for each role above returned no agents. The mandate contract does not call this registry. Registration would require a separate `register` transaction on `<12802, 0>` from each account. That was not part of the recorded settlement.

`registry.json` also records one public agent, token `1852`, retrieved with `agent_of`. Its owner and agent wallet are the same account, `45GYzCjNUQurQEN8TRmWDjdYhfKJgrusZ6jUGs373NamwjmRh6`. That account is not a MandateGraph role. The application treats a holder as registry-bound only when an active agent lists that account as both owner and wallet. `MANDATEGRAPH_REQUIRE_REGISTRY=1` turns that check on for delegation previews. The default is off.

## Verify

```sh
cd indexer && cargo run --release -- replay --contract 13269 --from-height 51762740 --to-height 51763247
cd ../contracts/mandate && ./verify_v2.sh 13269 51762740 51763247
```

Explorer: https://testnet.ccdscan.io/?dcount=1&dentity=contract&dcontractAddressIndex=13269&dcontractAddressSubIndex=0

`live-check.json` is a later finalized-block read, block `3bd5d4b8f62cb3e41b3d4bf14db7576157f4de905ef442a4ab66456b27e53efa`. Balance 0, funded 100 CCD, settled 25 CCD, refunded 75 CCD, same module and holders. The closed child still reports `available` 35000000 from the contract formula, which does not look at `closed`. That remainder cannot be spent. The dashboard reports spendable available 0.

`replay-check.json` is a fresh replay of heights `51762740` through `51763247`. It reconciled at block `1f9ac0068badfa9d1f9706f317e837785a5f73b5857d75f9b9a9841193e06a87` with no mismatches and balance 0. The registered addresses in that replay are aliases of the orchestrator and worker accounts, not additional owners.

The live tree was one child under one root. Deeper delegation is covered by the contract tests and the model checker. It was not the tree that ran on this instance.

`story.json` maps that lifecycle onto the transaction hashes and records a separate git audit of `contracts/mandate/src/*.rs` at commit `9156dfb5011241c0d0d6dece894e16c9cd9df2a2`. The evaluator re-read those git objects. That digest is not the on-chain settlement evidence. `settlement.json` holds the public voucher fields. The evaluator signature stays inside the finalized transaction.

`historical-deliverable.json` is the original repository-inspection report whose canonical JSON hashes to the voucher evidence above. `historical-artifact.json` records that match. Neither file contains a signing key.

`module.json` records two local Wasm hashes. `contracts/mandate/.deploy-v2/mandate.wasm.v1` hashes to `bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598`, the same string as the on-chain module. That file is gitignored. `contracts/mandate/mandate.wasm.v1` hashes to `459f60fc2eee939d79ba773e7dd6329d939c4a994a215c3ae6baa0c700c104c8` and is not the deployed module. A clean checkout does not contain either file.

For the module bytes, hash a rebuilt Wasm and compare it with the module reference above. Do not treat a mismatched local file as the deployed artifact.
