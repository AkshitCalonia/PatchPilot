from subject import take


def test_reported_behavior():
    assert take(['a', 'b']) == ('a', ['b'])
