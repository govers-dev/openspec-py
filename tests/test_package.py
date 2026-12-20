import _openspec


def test_private_package_exports_nothing():
    assert _openspec.__all__ == []
