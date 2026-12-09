"""tools/pii_check.py: packaging manifests get no email exemption (owner, 2026-12-09)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "pii_check", Path(__file__).resolve().parents[1] / "tools" / "pii_check.py")
pii_check = importlib.util.module_from_spec(_spec)
sys.modules["pii_check"] = pii_check
_spec.loader.exec_module(pii_check)


PERSONAL = "someone@" + "gmail.com"   # split so this file passes the check


def _kinds(path, text):
    return [f.kind for f in pii_check.scan_text(path, text)]


def test_a_personal_email_in_pyproject_is_flagged():
    assert _kinds("pyproject.toml", f'authors = [{{name = "x", email = "{PERSONAL}"}}]') == ["email"]


def test_a_github_noreply_email_in_pyproject_is_allowed():
    assert _kinds("pyproject.toml", 'authors = [{name = "x", email = "x@users.noreply.github.com"}]') == []


def test_a_personal_email_elsewhere_is_flagged():
    assert _kinds("docs/README.md", f"contact {PERSONAL}") == ["email"]
