def issue_observed(baseline, observed):
    if "hidden" in baseline:
        return (baseline["hidden"]["status"] == "fail"
                and "test_independent_contract" in {
                    case.rsplit("::", 1)[-1] for case in baseline["hidden"]["failed_cases"]
                }
                and observed.get("hidden", {}).get("status") == "pass")
    return any(
        baseline[name]["status"] == "fail" and observed.get(name, {}).get("status") == "pass"
        for name in ("reproduction", "tests") if name in baseline
    )


def decide(verification, baseline, approved, reason):
    """Apply the deterministic gate to an advisory judgment."""
    policy = verification.get("policy_failure")
    if policy:
        return "fail", policy, True
    checks = verification["checks"]
    failures = [name for name, result in checks.items() if result["status"] == "fail"]
    errors = [name for name, result in checks.items() if result["status"] in {"error", "timeout"}]
    if failures:
        return "fail", "Failed checks: " + ", ".join(failures), True
    if errors:
        return "inconclusive", "Checks unavailable: " + ", ".join(errors), False
    if not issue_observed(baseline, checks):
        return "inconclusive", "No independent failing baseline changed to pass", False
    if not approved:
        return "inconclusive", reason, True
    return "pass", reason, False
