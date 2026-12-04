from subject import window


def test_reported_behavior():
    assert window([1, 2, 3, 4], 1, 2) == [2, 3]
