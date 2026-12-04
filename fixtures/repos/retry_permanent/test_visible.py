from subject import first_result


def test_reported_behavior():
    assert first_result(['permanent', 'success']) == 'permanent'
