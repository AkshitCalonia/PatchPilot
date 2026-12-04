from subject import counter


def test_reported_behavior():
    assert counter(['add', 'reset']) == 0
