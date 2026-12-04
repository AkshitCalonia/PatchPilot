from subject import score


def test_independent_contract():
    assert score(-109) == 0


def test_preserves_other_behavior():
    assert score(105) == 100 and score(7) == 7
