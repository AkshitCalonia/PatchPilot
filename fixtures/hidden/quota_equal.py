from subject import admits


def test_independent_contract():
    assert admits(0, 0)


def test_preserves_other_behavior():
    assert not admits(4, 3) and admits(1, 3)
