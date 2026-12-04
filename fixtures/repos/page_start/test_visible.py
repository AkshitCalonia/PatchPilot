from subject import paginate


def test_reported_behavior():
    assert paginate([1, 2, 3, 4], 1, 2) == [1, 2]
