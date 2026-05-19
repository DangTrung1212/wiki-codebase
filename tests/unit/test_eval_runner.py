"""Test the eval runner's pure-Python helpers."""

from __future__ import annotations

from pathlib import Path

import pytest


def test_load_eval_set_handles_empty_file(tmp_path: Path) -> None:
    """An empty YAML file yields empty question lists."""
    from tests.eval.run_eval import _load_eval_set

    p = tmp_path / "eval_empty.yml"
    p.write_text("")
    result = _load_eval_set(p)
    assert result == {"wiki_questions": [], "implementation_questions": []}


def test_load_eval_set_handles_missing_keys(tmp_path: Path) -> None:
    """A YAML file with only one section fills the other with []."""
    from tests.eval.run_eval import _load_eval_set

    p = tmp_path / "eval_partial.yml"
    p.write_text(
        """
wiki_questions:
  - question: foo
    expected_wiki_path: docs/foo.md
"""
    )
    result = _load_eval_set(p)
    assert len(result["wiki_questions"]) == 1
    assert result["implementation_questions"] == []


def test_load_eval_set_raises_on_missing_file(tmp_path: Path) -> None:
    from tests.eval.run_eval import _load_eval_set

    with pytest.raises(FileNotFoundError):
        _load_eval_set(tmp_path / "does-not-exist.yml")


def test_check_wiki_hit_path_match() -> None:
    from tests.eval.run_eval import _check_wiki_hit

    item = {"question": "x", "expected_wiki_path": "checkout.md"}
    results = [{"wiki_path": "docs/checkout.md", "section": "Anything"}]
    assert _check_wiki_hit(item, results) is True


def test_check_wiki_hit_section_required_and_matches() -> None:
    from tests.eval.run_eval import _check_wiki_hit

    item = {
        "question": "x",
        "expected_wiki_path": "checkout.md",
        "expected_section": "Stacking Rules",
    }
    results = [
        {"wiki_path": "docs/checkout.md", "section": "Other Section"},
        {"wiki_path": "docs/checkout.md", "section": "Stacking Rules"},
    ]
    assert _check_wiki_hit(item, results) is True


def test_check_wiki_hit_section_required_but_no_match() -> None:
    from tests.eval.run_eval import _check_wiki_hit

    item = {
        "question": "x",
        "expected_wiki_path": "checkout.md",
        "expected_section": "Missing Section",
    }
    results = [{"wiki_path": "docs/checkout.md", "section": "Other Section"}]
    assert _check_wiki_hit(item, results) is False


def test_check_impl_hit_symbol_match_no_kind() -> None:
    from tests.eval.run_eval import _check_impl_hit

    item = {"question": "x", "expected_symbol": "UserService"}
    results = [
        {"symbol_name": "UserService", "qualified_name": None, "kind": "class"},
    ]
    assert _check_impl_hit(item, results) is True


def test_check_impl_hit_qualified_name_match() -> None:
    from tests.eval.run_eval import _check_impl_hit

    item = {"question": "x", "expected_symbol": "UserService.login"}
    results = [
        {
            "symbol_name": "login",
            "qualified_name": "UserService.login",
            "kind": "method",
        },
    ]
    assert _check_impl_hit(item, results) is True


def test_check_impl_hit_kind_mismatch() -> None:
    from tests.eval.run_eval import _check_impl_hit

    item = {"question": "x", "expected_symbol": "foo", "expected_kind": "class"}
    results = [
        {"symbol_name": "foo", "qualified_name": None, "kind": "function"},
    ]
    assert _check_impl_hit(item, results) is False
