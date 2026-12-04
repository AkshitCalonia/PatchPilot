def first_result(events: list[str]) -> str:
    for event in events:
        if event == "success":
            return event
    return "exhausted"
