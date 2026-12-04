def count(text: str) -> int:
    return abs(int(text.split(":", 1)[0]))
