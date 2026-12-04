from subject import settings


def test_reported_behavior():
    assert settings({'a': 1}, {'a': 2}) == {'a': 2}
