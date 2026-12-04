def can_retry(used: int, maximum: int, transient: bool) -> bool:
    return transient and used <= maximum
