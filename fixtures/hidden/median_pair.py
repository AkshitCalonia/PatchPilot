from subject import middle


def test_independent_contract():
    assert middle([-2, 0, 3, 7]) == 1.5


def test_preserves_other_behavior():
    assert middle([1, 2, 9]) == 2.0
