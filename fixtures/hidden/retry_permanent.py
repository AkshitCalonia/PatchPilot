from subject import first_result


def test_independent_contract():
    assert first_result(['transient', 'permanent', 'transient']) == 'permanent'


def test_preserves_other_behavior():
    assert first_result(['transient', 'success']) == 'success' and first_result([]) == 'exhausted'
