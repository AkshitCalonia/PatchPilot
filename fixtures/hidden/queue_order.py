from subject import take


def test_independent_contract():
    assert take(['first', 'second', 'third']) == ('first', ['second', 'third'])


def test_preserves_other_behavior():
    assert take(['only']) == ('only', [])
