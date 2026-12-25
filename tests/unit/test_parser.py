"""Unit tests for parser module."""

from pathlib import Path

import pytest

from core.parsing.parser import JavaParser


class TestJavaParser:
    def test_parse_simple_class(self, sample_java_file):
        """Test parsing a simple Java class."""
        parser = JavaParser()
        result = parser.parse_file(sample_java_file)

        assert result.name == "TestService"
        assert result.package == "com.example.demo"
        assert len(result.imports) >= 1
        assert "java.util.List" in result.imports

    def test_extract_methods(self, sample_java_file):
        """Test method signature extraction."""
        result = JavaParser().parse_file(sample_java_file)

        assert len(result.methods) >= 1
        method = result.methods[0]
        assert method.name == "getData"
        assert method.return_type == "String"
        assert method.visibility == "public"

    def test_extract_fields(self, sample_java_file):
        """Test field extraction."""
        result = JavaParser().parse_file(sample_java_file)

        assert len(result.fields) >= 1
        field = result.fields[0]
        assert field.type == "Repository"
        assert field.name == "repo"

    def test_parse_nonexistent_file(self):
        """Test that non-existent files raise FileNotFoundError."""
        parser = JavaParser()
        with pytest.raises(FileNotFoundError):
            parser.parse_file("/nonexistent/Path.java")

    @pytest.mark.parametrize(
        "code,expected",
        [
            ("public void test() {}", "public"),
            ("private void test() {}", "private"),
            ("protected void test() {}", "protected"),
            ("void test() {}", "package-private"),
        ],
    )
    def test_visibility_extraction(self, code, expected, tmp_path):
        """Test visibility modifier extraction with different modifiers."""
        file = tmp_path / "Test.java"
        file.write_text(f"class Test {{{code}}}")
        result = JavaParser().parse_file(str(file))
        assert result.methods[0].visibility == expected

    def test_filter_standard_library_imports(self, sample_java_file):
        """Test that standard library imports are filtered from dependencies."""
        result = JavaParser().parse_file(sample_java_file)

        dep_names = [dep.name for dep in result.dependencies]
        assert "List" not in dep_names

    def test_content_is_preserved(self, sample_java_file):
        """Test that full file content is preserved."""
        result = JavaParser().parse_file(sample_java_file)

        original_content = Path(sample_java_file).read_text()
        assert result.content == original_content

    def test_static_method_detection(self, tmp_path):
        """Test detection of static methods."""
        file = tmp_path / "Test.java"
        file.write_text("class Test { public static void main(String[] args) {} }")
        result = JavaParser().parse_file(str(file))

        static_method = [m for m in result.methods if m.name == "main"][0]
        assert static_method.is_static is True

    def test_parse_interface(self, tmp_path):
        """Test parsing Java interface."""
        file = tmp_path / "TestInterface.java"
        file.write_text("""
package com.test;
public interface TestInterface {
    String getData();
    void setData(String data);
}
""")
        result = JavaParser().parse_file(str(file))
        assert result.name == "TestInterface"
        assert len(result.methods) == 2
        method_names = [m.name for m in result.methods]
        assert "getData" in method_names
        assert "setData" in method_names

    def test_parse_with_static_imports(self, tmp_path):
        """Test parsing with static imports."""
        file = tmp_path / "Test.java"
        file.write_text("""
package com.test;
import static java.util.Collections.emptyList;
import java.util.List;
public class Test {}
""")
        result = JavaParser().parse_file(str(file))
        assert "java.util.List" in result.imports
        assert any("Collections" in imp for imp in result.imports)

    def test_parse_with_wildcard_import(self, tmp_path):
        """Test parsing with wildcard imports."""
        file = tmp_path / "Test.java"
        file.write_text("""
package com.test;
import java.util.*;
public class Test {}
""")
        result = JavaParser().parse_file(str(file))
        assert "java.util" in result.imports

    def test_parse_with_spring_imports(self, tmp_path):
        """Test that Spring imports are filtered."""
        file = tmp_path / "Test.java"
        file.write_text("""
package com.test;
import org.springframework.stereotype.Service;
import com.example.Custom;
public class Test {}
""")
        result = JavaParser().parse_file(str(file))
        dep_names = [d.name for d in result.dependencies]
        assert "Service" not in dep_names
        assert "Custom" in dep_names

    def test_parse_with_parameters(self, tmp_path):
        """Test method with parameters."""
        file = tmp_path / "Test.java"
        file.write_text("""
class Test {
    public String process(String input, int count) {
        return input;
    }
}
""")
        result = JavaParser().parse_file(str(file))
        assert len(result.methods) == 1
        method = result.methods[0]
        assert method.name == "process"
        assert method.return_type == "String"

    def test_parse_no_package(self, tmp_path):
        """Test parsing file without package declaration."""
        file = tmp_path / "Test.java"
        file.write_text("public class Test {}")
        result = JavaParser().parse_file(str(file))
        assert result.name == "Test"
        assert result.package is None or result.package == ""

    def test_parse_custom_import(self, tmp_path):
        """Test custom import creates dependency."""
        file = tmp_path / "Test.java"
        file.write_text("""
package com.test;
import com.example.MyClass;
public class Test {}
""")
        result = JavaParser().parse_file(str(file))
        dep_names = [d.name for d in result.dependencies]
        assert "MyClass" in dep_names


def test_single_segment_package_and_wildcard_import_are_parsed():
    from core.parsing.parser import JavaParser

    parsed = JavaParser().parse_content(
        "package app;\nimport dep.*;\nimport java.util.List;\nclass A {}"
    )

    assert parsed.package == "app"
    assert parsed.imports == ["dep", "java.util.List"]


class TestTypeDeclarations:
    """Every kind of top-level type is found under its own name."""

    @pytest.mark.parametrize(
        "declaration",
        [
            "public enum Color { RED, GREEN }",
            "public record Color(int code) {}",
            "public @interface Color {}",
        ],
    )
    def test_name_is_not_taken_from_the_last_import(self, declaration):
        source = f"package app;\nimport dep.Helper;\n{declaration}"

        assert JavaParser().parse_content(source).name == "Color"

    def test_enum_methods_and_fields_are_extracted(self):
        source = (
            "package app;\npublic enum Color {\n  RED(1);\n  private final int code;\n"
            "  Color(int code) { this.code = code; }\n  public int code() { return code; }\n}"
        )

        parsed = JavaParser().parse_content(source)

        assert [method.name for method in parsed.methods] == ["code"]
        assert [field.type for field in parsed.fields] == ["int"]

    def test_unknown_file_is_not_named_after_an_import(self):
        assert JavaParser().parse_content("package app;\nimport dep.Helper;").name == "Unknown"


class TestReferencedTypes:
    SOURCE = """package app;
import dep.Imported;
/** See Documented. */
public class Target extends Base<Item> implements Port {
    private Field field;
    Target(Seed seed) { this.field = seed.build(Local.class); }
    public Output run(Input in) {
        // Commented
        String text = "Quoted";
        Created value = new Created();
        return Factory.make(value).with(Constants.LIMIT, Mapper::map);
    }
}"""

    def test_declared_types_come_from_everything_outside_bodies(self):
        parsed = JavaParser().parse_content(self.SOURCE)

        assert parsed.declared_types == [
            "Base", "Item", "Port", "Field", "Seed", "Output", "Input",
        ]  # fmt: skip

    def test_body_types_exclude_declared_types_comments_and_strings(self):
        parsed = JavaParser().parse_content(self.SOURCE)

        project_like = [name for name in parsed.body_types if name not in ("String", "LIMIT")]
        assert project_like == ["Local", "Created", "Factory", "Constants", "Mapper"]
