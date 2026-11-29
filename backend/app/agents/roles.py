"""Distinct roles for one research workflow.

These are separate authorities on the reference ledger. They are not Concordium
accounts, and they are not CIS-8004 identities.
"""

OWNER = "role:owner"
RESEARCH = "role:research"
DATA = "role:data"
ANALYST = "role:analyst"
EVALUATOR = "role:evaluator"

ROLES = (OWNER, RESEARCH, DATA, ANALYST, EVALUATOR)
