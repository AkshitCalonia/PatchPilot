from subject import next_offset


def test_reported_behavior():
    assert next_offset(2, 2, 4) is None
