def void(ledger: dict[str, int], identifier: str) -> dict[str, int]:
    result = ledger.copy()
    del result[identifier]
    return result
