"""Prepare one workflow for signature. Nothing in this module is submitted."""

from app.blockchain.signer import signature_request


def prepare(calls: list[dict]) -> list[dict]:
    return [signature_request(call) for call in calls]
