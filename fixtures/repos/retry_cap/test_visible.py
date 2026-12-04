from subject import delay


def test_reported_behavior():
    assert delay(3, 3, 10) == 10
