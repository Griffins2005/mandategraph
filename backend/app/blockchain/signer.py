"""Ask the bound account to sign a call. This does not read a key or submit."""


def signature_request(call: dict) -> dict:
    if call.get("submitted"):
        raise RuntimeError("a prepared call cannot already be submitted")
    prepared = dict(call)
    prepared["signed"] = False
    prepared["submitted"] = False
    if call.get("authorized"):
        prepared["awaiting_signature"] = True
        prepared["reason"] = "awaiting signature"
        return prepared
    prepared["awaiting_signature"] = False
    return prepared
