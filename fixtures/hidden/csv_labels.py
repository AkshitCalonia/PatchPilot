from subject import labels


def test_independent_contract():
    assert labels(' x , ,z ') == ['x', '', 'z']


def test_preserves_other_behavior():
    assert labels('a,,b') == ['a', '', 'b']
