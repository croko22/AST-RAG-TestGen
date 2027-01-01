"""Tests for scripts/classify_compile_errors.py. Messages come from javac 17."""

from __future__ import annotations

import pytest

from scripts.classify_compile_errors import Knowledge, cohen_kappa, decide, needed_fact

KNOWN = Knowledge(
    cut="org.acme.Foo",
    test="org.acme.FooTest",
    delivered={"Sent"},
    project={"org.acme.Foo", "org.acme.Foo.Part", "org.acme.Sent", "org.acme.Hidden"},
    library={"java.util.List", "org.mockito.Mockito"},
)


@pytest.mark.parametrize(
    ("code", "message", "fact"),
    [
        ("report.access", "reset() has private access in org.acme.Foo", ("method", "org.acme.Foo")),
        ("report.access", "size has private access in org.acme.Foo", ("field", "org.acme.Foo")),
        (
            "report.access",
            "Foo(int) has private access in org.acme.Foo",
            ("constructor", "org.acme.Foo"),
        ),
        (
            "cant.resolve.location.args",
            "cannot find symbol symbol: method go(int) location: variable f of type org.acme.Foo<T>",
            ("method", "org.acme.Foo"),
        ),
        (
            "cant.resolve.location",
            "cannot find symbol symbol: variable RED location: class org.acme.Sent",
            ("field", "org.acme.Sent"),
        ),
        (
            "cant.resolve.location",
            "cannot find symbol symbol: class Hidden location: class org.acme.FooTest",
            ("type", "Hidden"),
        ),
        (
            "cant.resolve.location",
            "cannot find symbol symbol: variable Hidden location: class org.acme.FooTest",
            ("type", "Hidden"),
        ),
        (
            "cant.apply.symbol",
            "constructor Hidden in class org.acme.Hidden cannot be applied to given types; "
            "required: int found: no arguments reason: actual and formal argument lists differ",
            ("constructor", "org.acme.Hidden"),
        ),
        (
            "cant.apply.symbols",
            "no suitable constructor found for Sent(int) constructor org.acme.Sent.Sent() is not "
            "applicable (actual and formal argument lists differ in length)",
            ("constructor", "org.acme.Sent"),
        ),
        (
            "cant.apply.symbols",
            "no suitable method found for put(int) method org.acme.Sent.put(java.lang.String) is "
            "not applicable",
            ("method", "org.acme.Sent"),
        ),
        (
            "abstract.cant.be.instantiated",
            "org.acme.Hidden is abstract; cannot be instantiated",
            ("declaration", "org.acme.Hidden"),
        ),
        ("expected", "';' expected", None),
        (
            "cant.resolve.location",
            "cannot find symbol symbol: class Hidden location: package org.wrong",
            ("type", "Hidden"),
        ),
        ("doesnt.exist", "package Hidden does not exist", ("type", "Hidden")),
        ("doesnt.exist", "package org.wrong does not exist", None),
    ],
)
def test_needed_fact(code, message, fact):
    assert needed_fact("compiler.err." + code, message) == fact


@pytest.mark.parametrize(
    ("fact", "verdict"),
    [
        (("method", "org.acme.Foo"), "in_prompt"),
        (("constructor", "org.acme.Foo.Part"), "in_prompt"),
        (("method", "org.acme.Sent"), "in_prompt"),
        (("constructor", "org.acme.Sent"), "not_in_prompt"),
        (("field", "org.acme.Sent"), "not_in_prompt"),
        (("method", "org.acme.Hidden"), "not_in_prompt"),
        (("type", "Hidden"), "not_in_prompt"),
        (("type", "List"), "library"),
        (("method", "java.util.List"), "library"),
        (("type", "Imagined"), "invented"),
        (("method", "org.acme.FooTest"), "test_code"),
        (None, "undetermined"),
    ],
)
def test_decide(fact, verdict):
    assert decide(fact, KNOWN) == verdict


def test_kappa():
    assert cohen_kappa(["a", "a", "b", "b"], ["a", "a", "b", "b"]) == 1
    assert cohen_kappa(["a", "a", "b", "b"], ["a", "b", "a", "b"]) == 0
