"""Turning a model reply into a Java test file."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.java_output import GenerationError, ensure_package, extract_java_code
from orchestration.generator import generate_test_for_file

CODE = "import org.junit.jupiter.api.Test;\n\npublic class FooTest {\n    @Test\n    void a() {}\n}"


class TestExtractJavaCode:
    @pytest.mark.parametrize(
        "reply",
        [
            CODE,
            f"\n{CODE}\n",
            f"```java\n{CODE}\n```",
            f"```\n{CODE}\n```",
            f"```java\n{CODE}```",
            f"{CODE}\n```",
            f"Here is a class for the `Foo` class:\n```java\n{CODE}\n```",
            f"```java\n{CODE}\n```\nThis class covers every method.",
            f"Sure!\n\n```java\n{CODE}\n```\n\nNote: run it with Maven.",
        ],
    )
    def test_returns_only_the_code(self, reply):
        assert extract_java_code(reply) == CODE

    def test_unclosed_block_runs_to_the_end(self):
        assert extract_java_code(f"Here it is:\n```java\n{CODE}") == CODE

    def test_the_block_with_tests_wins_over_other_blocks(self):
        helper = "public class Helper {}"
        reply = f"```xml\n<dependency/>\n```\n```java\n{helper}\n```\n```java\n{CODE}\n```"
        assert extract_java_code(reply) == CODE

    def test_first_java_block_is_used_when_none_has_tests(self):
        reply = "```java\npublic class A {}\n```\n```java\npublic class B {}\n```"
        assert extract_java_code(reply) == "public class A {}"

    @pytest.mark.parametrize(
        "reply", [None, "", "I cannot test this class.", "```xml\n<project/>\n```"]
    )
    def test_reply_without_java_is_an_error(self, reply):
        with pytest.raises(GenerationError, match="no Java"):
            extract_java_code(reply)


class TestEnsurePackage:
    def test_adds_the_missing_package(self):
        assert ensure_package(CODE, "com.foo") == f"package com.foo;\n\n{CODE}"

    def test_keeps_an_existing_package(self):
        code = f"// generated\npackage com.other;\n\n{CODE}"
        assert ensure_package(code, "com.foo") == code

    def test_a_comment_about_packages_is_not_a_declaration(self):
        code = f"/* the package com.foo; is tested here */\n{CODE}"
        assert ensure_package(code, "com.foo").startswith("package com.foo;\n")

    def test_default_package_is_left_alone(self):
        assert ensure_package(CODE, None) == CODE


class _Client:
    def __init__(self, reply):
        self.reply = reply

    def generate_test(self, code_under_test, dependency_context):
        return self.reply


class TestGeneratedFile:
    def _run(self, tmp_path, reply, **kwargs):
        source = tmp_path / "src/main/java/com/foo/Foo.java"
        source.parent.mkdir(parents=True)
        source.write_text("package com.foo;\npublic class Foo {}", encoding="utf-8")
        return generate_test_for_file(
            java_file_path=str(source),
            java_project_path=str(tmp_path),
            output_dir=str(tmp_path / "out"),
            llm_client=_Client(reply),
            **kwargs,
        )

    def test_saved_file_has_package_and_no_chat_text(self, tmp_path):
        result = self._run(tmp_path, f"Here is the test:\n```java\n{CODE}\n```")

        assert result.test_code == f"package com.foo;\n\n{CODE}"
        assert Path(result.output_path).read_text(encoding="utf-8") == result.test_code
        assert result.output_fixes == ["package"]

    def test_the_package_fix_can_be_turned_off(self, tmp_path):
        result = self._run(tmp_path, CODE, add_missing_package=False)

        assert result.test_code == CODE
        assert result.output_fixes == []

    def test_no_file_is_saved_without_java(self, tmp_path):
        with pytest.raises(GenerationError):
            self._run(tmp_path, "I cannot do that.")

        assert not list(tmp_path.glob("out/*.java"))
