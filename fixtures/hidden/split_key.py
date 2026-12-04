from subject import entry


def test_independent_contract():
    assert entry('note=x=y=z') == ('note', 'x=y=z')


def test_preserves_other_behavior():
    assert entry('name=') == ('name', '')
