from subject import settings


def test_independent_contract():
    assert settings({'a': 1, 'b': 4}, {'b': 0, 'c': 5}) == {'a': 1, 'b': 0, 'c': 5}


def test_preserves_other_behavior():
    assert settings({'a': 1}, {}) == {'a': 1}
