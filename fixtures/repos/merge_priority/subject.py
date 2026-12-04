def settings(defaults: dict[str, int], overrides: dict[str, int]) -> dict[str, int]:
    return {**overrides, **defaults}
