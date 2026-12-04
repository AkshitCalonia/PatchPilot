from subject import delay


def test_independent_contract():
    assert delay(10, 0, 4) == 4


def test_preserves_other_behavior():
    assert delay(2, 2, 20) == 8
