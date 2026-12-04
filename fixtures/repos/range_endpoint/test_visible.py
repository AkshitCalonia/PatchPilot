from subject import labels


def test_reported_behavior():
    assert labels(2, 4) == [2, 3, 4]
