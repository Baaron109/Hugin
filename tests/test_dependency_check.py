import dependency_check


def test_find_missing_dependencies_reports_missing_imports(monkeypatch):
    available = {"requests", "rapidfuzz"}
    monkeypatch.setattr(
        dependency_check.importlib.util,
        "find_spec",
        lambda name: object() if name in available else None,
    )

    missing = dependency_check.find_missing_dependencies()

    assert [item.distribution for item in missing] == ["rivescript"]


def test_find_missing_dependencies_returns_empty_when_all_are_available(monkeypatch):
    monkeypatch.setattr(dependency_check.importlib.util, "find_spec", lambda _name: object())

    assert dependency_check.find_missing_dependencies() == ()


def test_ensure_dependencies_does_not_show_error_when_all_are_available(monkeypatch):
    monkeypatch.setattr(dependency_check, "find_missing_dependencies", lambda: ())
    monkeypatch.setattr(
        dependency_check,
        "_show_error",
        lambda _message: (_ for _ in ()).throw(AssertionError("unexpected error dialog")),
    )

    assert dependency_check.ensure_dependencies() is True


def test_ensure_dependencies_reports_missing_packages_without_installing(monkeypatch):
    missing = (dependency_check.Dependency("rapidfuzz", "rapidfuzz"),)
    shown_messages = []
    monkeypatch.setattr(dependency_check, "find_missing_dependencies", lambda: missing)
    monkeypatch.setattr(dependency_check, "_show_error", shown_messages.append)

    assert dependency_check.ensure_dependencies() is False
    assert len(shown_messages) == 1
    assert "rapidfuzz" in shown_messages[0]
    assert "python -m pip install -r requirements.txt" in shown_messages[0]
    assert "No packages have been installed" in shown_messages[0]
