from subject import counter


def test_independent_contract():
    assert counter(['reset', 'add', 'add', 'reset', 'add']) == 1


def test_preserves_other_behavior():
    assert counter(['add', 'unknown', 'add']) == 2
