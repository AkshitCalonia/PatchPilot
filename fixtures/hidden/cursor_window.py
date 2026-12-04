from subject import window


def test_independent_contract():
    assert window([1, 2, 3, 4], 2, 8) == [3, 4]


def test_preserves_other_behavior():
    assert window([1, 2, 3], 0, 1) == [1]
