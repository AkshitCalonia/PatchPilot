from subject import next_offset


def test_independent_contract():
    assert next_offset(0, 1, 1) is None


def test_preserves_other_behavior():
    assert next_offset(2, 2, 5) == 4
