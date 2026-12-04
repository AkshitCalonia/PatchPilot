from subject import void


def test_independent_contract():
    assert void({}, 'missing') == {}


def test_preserves_other_behavior():
    assert void({'a': 9, 'b': 2}, 'a') == {'b': 2}
