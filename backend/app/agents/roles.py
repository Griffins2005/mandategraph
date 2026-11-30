"""Distinct roles for one research workflow.

These ids are separate authorities on the reference ledger. A Concordium
account is bound to a role in blockchain.accounts. These ids are not CIS-8004
identities.
"""

OWNER = "role:owner"
RESEARCH = "role:research"
DATA = "role:data"
ANALYST = "role:analyst"
EVALUATOR = "role:evaluator"

ROLES = (OWNER, RESEARCH, DATA, ANALYST, EVALUATOR)
