def next_offset(offset: int, batch: int, total: int) -> int | None:
    end = offset + batch
    return end if end <= total else None
