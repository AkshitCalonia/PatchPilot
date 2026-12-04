from subject import count


def test_reported_behavior():
    assert count('-2:items') == -2
