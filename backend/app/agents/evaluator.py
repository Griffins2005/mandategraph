from app.evidence.artifacts import digest

MICRO = 1_000_000


def review(data_text: str, analysis_text: str, data_cost: int, analysis_cost: int) -> tuple[bool, str]:
    data_hash = digest(data_text)
    if digest(analysis_text) == data_hash:
        return False, "analysis repeats the data artifact"
    if "25 CCD" not in data_text or "75 CCD" not in data_text:
        return False, "data brief missing the settlement figures"
    if data_hash not in analysis_text:
        return False, "analysis does not cite the data artifact"
    if data_cost != 25 * MICRO or analysis_cost != 35 * MICRO:
        return False, "cost outside the commissioned reservation"
    return True, "accepted"
