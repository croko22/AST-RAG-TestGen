"""Which project classes reach the prompt, and in what order."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from core.prompt_builder import PromptBuilder
from orchestration.generator import generate_test_for_file
from rag.retriever import DependencyResolver, JavaFileRetriever


def _write(root: Path, qualified_name: str, body: str) -> Path:
    package, _, name = qualified_name.rpartition(".")
    path = root / "src/main/java" / package.replace(".", "/") / f"{name}.java"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"package {package};\n{body}", encoding="utf-8")
    return path


def _headers(context: str) -> list[str]:
    """Names of the dependency blocks, in prompt order."""
    return re.findall(r"^// (\w+)$", context, flags=re.MULTILINE)


class _RecordingClient:
    def __init__(self, reply: str = "public class ServiceTest {}"):
        self.reply = reply
        self.context = ""

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        self.context = dependency_context
        return self.reply


@pytest.fixture
def chain(tmp_path):
    """Service -> Repository -> Entity -> Address, one hop each."""
    service = _write(
        tmp_path,
        "app.Service",
        "import data.Repository;\npublic class Service { private Repository repo; }",
    )
    _write(
        tmp_path,
        "data.Repository",
        "import model.Entity;\npublic class Repository { public Entity load(int id) { return null; } }",
    )
    _write(
        tmp_path,
        "model.Entity",
        "public class Entity { private Address home; public String label() { return null; } }",
    )
    _write(
        tmp_path, "model.Address", "public class Address { public String city() { return null; } }"
    )
    return service


def _generate(service: Path, root: Path, client: _RecordingClient, **kwargs):
    return generate_test_for_file(
        java_file_path=str(service),
        java_project_path=str(root),
        output_dir=str(root / "out"),
        llm_client=client,
        **kwargs,
    )


class TestRecursiveContextReachesTheModel:
    def test_second_order_dependency_is_in_the_prompt(self, chain, tmp_path):
        client = _RecordingClient()
        _generate(chain, tmp_path, client)

        assert _headers(client.context) == ["Repository", "Entity"]
        assert "String label()" in client.context

    @pytest.mark.parametrize(
        ("max_depth", "expected"),
        [
            (0, []),
            (1, ["Repository"]),
            (2, ["Repository", "Entity"]),
            (3, ["Repository", "Entity", "Address"]),
        ],
    )
    def test_max_depth_controls_how_far_resolution_goes(self, chain, tmp_path, max_depth, expected):
        client = _RecordingClient()
        _generate(chain, tmp_path, client, max_depth=max_depth)

        assert _headers(client.context) == expected

    def test_dependency_count_does_not_change_the_depth(self, chain, tmp_path):
        client = _RecordingClient()
        _generate(chain, tmp_path, client, max_dependencies=50)

        assert "Address" not in _headers(client.context)

    def test_the_cap_drops_the_farthest_classes_first(self, chain, tmp_path):
        client = _RecordingClient()
        _generate(chain, tmp_path, client, max_dependencies=1)

        assert _headers(client.context) == ["Repository"]
        assert "and 1 more dependencies (truncated)" in client.context

    def test_prompt_builder_alone_gives_the_same_context(self, chain, tmp_path):
        client = _RecordingClient()
        _generate(chain, tmp_path, client)

        retriever = JavaFileRetriever(str(tmp_path))
        builder = PromptBuilder(retriever, DependencyResolver(retriever))
        _, context = builder.build_prompt(str(chain))

        assert context == client.context


class TestSelection:
    def _context(self, root: Path, target: Path, **kwargs) -> str:
        retriever = JavaFileRetriever(str(root))
        return PromptBuilder(retriever, DependencyResolver(retriever)).build_prompt(
            str(target), **kwargs
        )[1]

    def test_truncation_keeps_source_order(self, tmp_path):
        names = ["Hotel", "Alpha", "Golf", "Bravo", "Foxtrot", "Charlie", "Echo", "Delta"]
        for name in names:
            _write(tmp_path, f"dep.{name}", f"public class {name} {{}}")
        imports = "\n".join(f"import dep.{name};" for name in names)
        target = _write(tmp_path, "app.Target", f"{imports}\npublic class Target {{}}")

        assert _headers(self._context(tmp_path, target, max_dependencies=4)) == names[:4]

    def test_same_package_parameter_and_return_types_are_included(self, tmp_path):
        _write(tmp_path, "app.Input", "public class Input {}")
        _write(tmp_path, "app.Output", "public class Output {}")
        target = _write(
            tmp_path,
            "app.Target",
            "import java.util.List;\n"
            "public class Target { public List<Output> run(Input in) { return null; } }",
        )

        assert _headers(self._context(tmp_path, target)) == ["Output", "Input"]

    def test_imported_package_decides_between_equal_names(self, tmp_path):
        _write(tmp_path, "aaa.Token", "public class Token { public int wrong() { return 0; } }")
        _write(tmp_path, "zzz.Token", "public class Token { public int right() { return 0; } }")
        target = _write(
            tmp_path, "app.Target", "import zzz.Token;\npublic class Target { Token token; }"
        )
        context = self._context(tmp_path, target)

        assert "int right()" in context
        assert "int wrong()" not in context

    def test_library_type_is_not_confused_with_a_project_class(self, tmp_path):
        _write(tmp_path, "other.List", "public class List {}")
        target = _write(
            tmp_path, "app.Target", "import java.util.List;\npublic class Target { List items; }"
        )

        assert _headers(self._context(tmp_path, target)) == []

    def test_wildcard_import_is_resolved(self, tmp_path):
        _write(tmp_path, "dep.Helper", "public class Helper {}")
        target = _write(
            tmp_path, "app.Target", "import dep.*;\npublic class Target { Helper helper; }"
        )

        assert _headers(self._context(tmp_path, target)) == ["Helper"]

    def test_unknown_types_do_not_use_up_the_cap(self, tmp_path):
        _write(tmp_path, "dep.Helper", "public class Helper {}")
        target = _write(
            tmp_path,
            "app.Target",
            "import com.lib.Missing;\nimport dep.Helper;\npublic class Target { int count; }",
        )
        context = self._context(tmp_path, target, max_dependencies=1)

        assert _headers(context) == ["Helper"]
        assert "not found" not in context

    def test_circular_dependencies_list_each_class_once(self, tmp_path):
        target = _write(tmp_path, "app.Left", "public class Left { Right right; }")
        _write(tmp_path, "app.Right", "public class Right { Left left; }")

        assert _headers(self._context(tmp_path, target, max_depth=5)) == ["Right"]
