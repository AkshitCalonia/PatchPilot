from subject import pages


def test_independent_contract():
    assert pages(1, 10) == 1


def test_preserves_other_behavior():
    assert pages(0, 6) == 0 and pages(12, 3) == 4
