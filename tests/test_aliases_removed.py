"""The pre-0.4.0 aliases were removed in 0.7.0, as promised since 0.6.1.

`franklinwh_local` (import package), `franklinwh-local` (console script) and the
`LocalClient`/`LocalTransport` class names. These tests keep them from coming back
by accident, e.g. through a stale packaging `include`.
"""
import importlib
import re
from pathlib import Path

import pytest

import franklinwh_direct_connect_api as pkg
from franklinwh_direct_connect_api import client, transport

# Plain text, not tomllib: CI still runs Python 3.10.
PYPROJECT = (Path(__file__).parent.parent / "pyproject.toml").read_text()
LIVE = "\n".join(l for l in PYPROJECT.splitlines() if not l.lstrip().startswith("#"))


def test_old_import_package_is_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("franklinwh_local")


@pytest.mark.parametrize("name", ["LocalClient", "LocalTransport"])
def test_old_class_names_are_gone(name):
    assert not hasattr(pkg, name)
    assert name not in pkg.__all__
    assert not hasattr(client, name) and not hasattr(transport, name)


def test_old_console_script_is_gone():
    assert not re.search(r"^franklinwh-local\s*=", LIVE, re.M)
    assert re.search(r'^franklinwh-direct-connect = "franklinwh_direct_connect_api.cli:main"$',
                     LIVE, re.M)


def test_only_the_real_package_is_shipped():
    assert re.search(r'^include = \["franklinwh_direct_connect_api\*"\]$', LIVE, re.M)
