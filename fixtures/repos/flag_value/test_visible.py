from subject import enabled


def test_reported_behavior():
    assert enabled(' true ')
