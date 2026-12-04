def counter(steps: list[str]) -> int:
    value = 0
    for step in steps:
        if step == "reset":
            value = 1
        elif step == "add":
            value += 1
    return value
