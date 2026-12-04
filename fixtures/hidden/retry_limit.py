from subject import can_retry


def test_independent_contract():
    assert not can_retry(0, 0, True)


def test_preserves_other_behavior():
    assert can_retry(1, 2, True) and not can_retry(1, 2, False)
