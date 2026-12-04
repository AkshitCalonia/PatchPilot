from subject import count


def test_independent_contract():
    assert count('-19:packed:units') == -19


def test_preserves_other_behavior():
    assert count('8') == 8
