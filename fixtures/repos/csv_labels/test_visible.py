from subject import labels


def test_reported_behavior():
    assert labels('a, b') == ['a', 'b']
