"""WP0 environment checks for FinAgent Studio."""
import importlib
import shutil


def test_core_packages_import():
    for name in ["openai", "dotenv", "pydantic", "streamlit"]:
        importlib.import_module(name)


def test_plantuml_available():
    assert shutil.which("plantuml") is not None


def test_runner_venv_exists():
    import pathlib
    assert pathlib.Path(".runner-venv/bin/python").exists()


def test_finagent_package_importable():
    import finagent  # noqa: F401
