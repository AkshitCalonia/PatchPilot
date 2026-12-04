from subject import entry


def test_reported_behavior():
    assert entry('format=a=b') == ('format', 'a=b')
