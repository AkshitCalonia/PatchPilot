from subject import void


def test_reported_behavior():
    assert void({'a': 9}, 'b') == {'a': 9}
