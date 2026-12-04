def take(queue: list[str]) -> tuple[str, list[str]]:
    copy = queue.copy()
    return copy.pop(), copy
