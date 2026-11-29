"""Account allowlist check. This is not CIS-8004 registry verification."""


def lookup(account: str, allowlist: frozenset[str]) -> dict:
    registered = account in allowlist
    return {
        "account": account,
        "registered": registered,
        "mechanism": "account allowlist",
        "cis8004": False,
        "reason": "registered" if registered else "agent not allowlisted",
    }
