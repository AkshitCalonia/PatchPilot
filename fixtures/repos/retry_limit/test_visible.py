from subject import can_retry


def test_reported_behavior():
    assert not can_retry(3, 3, True)
