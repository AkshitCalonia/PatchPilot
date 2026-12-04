from subject import paginate


def test_independent_contract():
    assert paginate([10, 20, 30, 40, 50], 2, 2) == [30, 40]


def test_preserves_other_behavior():
    assert paginate([1, 2, 3], 3, 2) == []
