from subject import enabled


def test_independent_contract():
    assert enabled('\tTRUE\n')


def test_preserves_other_behavior():
    assert not enabled('false')
