import kbbot


def test_package_exposes_version() -> None:
    assert kbbot.__version__ == "0.1.0"
