def entry(text: str) -> tuple[str, str]:
    key, value = text.rsplit("=", 1)
    return key, value
