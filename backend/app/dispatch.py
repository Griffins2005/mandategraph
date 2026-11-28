import json
import sys

from fastapi.testclient import TestClient

from app.main import app


def dispatch(method: str, path: str, body: dict | None) -> tuple[int, dict]:
    client = TestClient(app)
    response = client.request(method, path, json=body)
    try:
        payload = response.json()
    except ValueError:
        payload = {"error": response.text}
    return response.status_code, payload


def main() -> None:
    request = json.loads(sys.argv[1])
    status, payload = dispatch(request["method"], request["path"], request.get("body"))
    print(json.dumps({"status": status, "body": payload}))


if __name__ == "__main__":
    main()
