from app.agents.roles import ANALYST, DATA

MICRO = 1_000_000


def plan() -> list[dict]:
    return [
        {
            "name": "data",
            "holder": DATA,
            "scope": ["read"],
            "operation": "read",
            "budget": 25 * MICRO,
        },
        {
            "name": "analysis",
            "holder": ANALYST,
            "scope": ["analyze"],
            "operation": "analyze",
            "budget": 35 * MICRO,
        },
    ]
