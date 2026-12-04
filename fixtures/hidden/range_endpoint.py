from subject import labels


def test_independent_contract():
    assert labels(-2, -2) == [-2]


def test_preserves_other_behavior():
    assert labels(3, 2) == []
