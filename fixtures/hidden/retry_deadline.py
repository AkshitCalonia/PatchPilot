from subject import fits


def test_independent_contract():
    assert not fits(1, 50, 10)


def test_preserves_other_behavior():
    assert fits(4, 6, 10) and fits(2, 1, 10)
