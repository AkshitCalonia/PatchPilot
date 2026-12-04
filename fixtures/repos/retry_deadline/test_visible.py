from subject import fits


def test_reported_behavior():
    assert not fits(9, 2, 10)
