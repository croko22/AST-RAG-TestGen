"""Tests for the generation pipeline's collaborators, RAG wiring and config."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from core.parsing.models import ParsedJavaClass
from orchestration.generator import (
    GenerationPipeline,
    GenerationResult,
    generate_test_for_file,
)
from rag.pipeline import RAGConfig, RAGResult

REPLY = "public class ServiceTest {}"
PACKAGED_REPLY = "package app;\n\npublic class ServiceTest {}"


class FakeOutput:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def print_info(self, message: str) -> None:
        self.messages.append(message)

    def print_success(self, message: str) -> None:
        self.messages.append(message)


class FakeParser:
    def __init__(self, parsed: ParsedJavaClass) -> None:
        self.parsed = parsed
        self.paths: list[str] = []

    def parse_file(self, path: str) -> ParsedJavaClass:
        self.paths.append(path)
        return self.parsed


class FakeResolver:
    def __init__(self, dependencies: list[ParsedJavaClass] | None = None) -> None:
        self.dependencies = dependencies or []
        self.calls: list[tuple[ParsedJavaClass, int]] = []

    def resolve_class_dependencies(self, parsed_class, max_depth=2):
        self.calls.append((parsed_class, max_depth))
        return list(self.dependencies)


class FakeRetriever:
    def __init__(self, files: dict[str, ParsedJavaClass]) -> None:
        self.files = files
        self.lookups: list[str] = []

    def find_file_by_class_name(self, class_name: str) -> str | None:
        self.lookups.append(class_name)
        if class_name in self.files:
            return f"/mock/{class_name}.java"
        return None

    def parse_file(self, path: str) -> ParsedJavaClass | None:
        key = path.removeprefix("/mock/").removesuffix(".java")
        return self.files.get(key)


class RecordingLLM:
    def __init__(self, reply: str = REPLY) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        self.calls.append((code_under_test, dependency_context))
        return self.reply


class FakeRagPipeline:
    def __init__(self, result: RAGResult) -> None:
        self.result = result
        self.calls: list[tuple[ParsedJavaClass, str]] = []

    def retrieve(self, parsed_class, project_path):
        self.calls.append((parsed_class, project_path))
        return self.result


def _parsed(name: str = "Service", package: str = "app") -> ParsedJavaClass:
    content = (
        f"package {package};\npublic class {name} {{ public String getData() {{ return null; }} }}"
    )
    return ParsedJavaClass(
        name=name,
        package=package,
        content=content,
        file_path=f"/mock/{name}.java",
    )


def _dependency(name: str = "Repository", package: str = "app") -> ParsedJavaClass:
    return ParsedJavaClass(
        name=name,
        package=package,
        content=f"package {package};\npublic interface {name} {{ String load(); }}",
        file_path=f"/mock/{name}.java",
    )


def _pipeline(
    *,
    parsed: ParsedJavaClass | None = None,
    dependencies: list[ParsedJavaClass] | None = None,
    llm: RecordingLLM | None = None,
    rag: FakeRagPipeline | None = None,
    resolver: FakeResolver | None = None,
    retriever: FakeRetriever | None = None,
) -> GenerationPipeline:
    return GenerationPipeline(
        parser=FakeParser(parsed or _parsed()),
        retriever=retriever,
        resolver=resolver if resolver is not None else FakeResolver(dependencies),
        llm_client=llm or RecordingLLM(),
        rag_pipeline=rag,
        output=FakeOutput(),
    )


class TestAstOnlyPipeline:
    def test_generates_and_writes_the_test_file(self, tmp_path):
        llm = RecordingLLM()
        result = _pipeline(llm=llm).generate(
            "/mock/Service.java", str(tmp_path), str(tmp_path / "out")
        )

        assert isinstance(result, GenerationResult)
        assert result.test_code == PACKAGED_REPLY
        assert result.retrieval_strategy == "ast"
        assert result.context_sources == {}
        assert result.attempt_count == 1
        assert result.final_status == "success"
        assert (tmp_path / "out" / "ServiceTest.java").read_text(encoding="utf-8") == PACKAGED_REPLY
        assert set(result.timings) >= {"parse_ms", "retrieval_ms", "prompt_ms", "llm_ms"}

    def test_parses_the_file_once(self, tmp_path):
        parser = FakeParser(_parsed())
        pipeline = GenerationPipeline(
            parser=parser,
            resolver=FakeResolver(),
            llm_client=RecordingLLM(),
            output=FakeOutput(),
        )

        pipeline.generate("/mock/Service.java", str(tmp_path), str(tmp_path / "out"))

        assert parser.paths == ["/mock/Service.java"]

    def test_missing_package_is_added(self, tmp_path):
        llm = RecordingLLM("public class ServiceTest { }")
        result = _pipeline(llm=llm).generate(
            "/mock/Service.java", str(tmp_path), str(tmp_path / "out")
        )

        assert result.test_code.startswith("package app;")
        assert result.output_fixes == ["package"]


class TestCollaboratorsAreHonoured:
    def test_resolver_receives_the_parsed_class_and_depth(self, tmp_path):
        parsed = _parsed()
        resolver = FakeResolver([_dependency()])
        llm = RecordingLLM()

        result = _pipeline(parsed=parsed, resolver=resolver, llm=llm).generate(
            "/mock/Service.java", str(tmp_path), str(tmp_path / "out"), max_depth=3
        )

        assert resolver.calls == [(parsed, 3)]
        context = llm.calls[0][1]
        assert "// Repository" in context
        assert "String load();" in context
        assert result.omitted_dependencies == []

    def test_dependency_cap_and_omitted_names(self, tmp_path):
        dependencies = [_dependency("First"), _dependency("Second")]
        llm = RecordingLLM()

        result = _pipeline(dependencies=dependencies, llm=llm).generate(
            "/mock/Service.java", str(tmp_path), str(tmp_path / "out"), max_dependencies=1
        )

        context = llm.calls[0][1]
        assert "// First" in context
        assert "// Second" not in context
        assert "and 1 more dependencies (truncated)" in context
        assert result.omitted_dependencies == ["Second"]

    def test_retriever_resolves_dependencies_when_no_resolver_is_given(self, tmp_path):
        parsed = _parsed()
        parsed.declared_types = ["Repository"]
        retriever = FakeRetriever({"app.Repository": _dependency()})
        llm = RecordingLLM()

        GenerationPipeline(
            parser=FakeParser(parsed),
            retriever=retriever,
            resolver=None,
            llm_client=llm,
            output=FakeOutput(),
        ).generate("/mock/Service.java", str(tmp_path), str(tmp_path / "out"))

        assert "app.Repository" in retriever.lookups
        assert "// Repository" in llm.calls[0][1]

    def test_prompt_contains_the_code_and_public_methods(self, tmp_path):
        llm = RecordingLLM()
        parsed = _parsed()

        _pipeline(parsed=parsed, llm=llm).generate(
            "/mock/Service.java", str(tmp_path), str(tmp_path / "out")
        )

        code_under_test, context = llm.calls[0]
        assert code_under_test == parsed.content
        assert "// MÉTODOS PÚBLICOS DE Service" in context
        assert "public String getData();" in context

    def test_feedback_context_reaches_the_prompt(self, tmp_path):
        llm = RecordingLLM()

        _pipeline(llm=llm).generate(
            "/mock/Service.java",
            str(tmp_path),
            str(tmp_path / "out"),
            feedback_context="- Service.java:3: error: x",
        )

        assert "FEEDBACK DE INTENTO ANTERIOR" in llm.calls[0][1]
        assert "Service.java:3: error: x" in llm.calls[0][1]


class TestRagWiring:
    def test_rag_config_enables_retrieval_and_reaches_the_prompt(self, tmp_path):
        parsed = _parsed()
        rag = FakeRagPipeline(
            RAGResult(
                context="// chunk from retriever",
                sources={"strategy": "hybrid", "chunks_indexed": 3},
            )
        )
        llm = RecordingLLM()

        result = _pipeline(parsed=parsed, llm=llm, rag=rag).generate(
            "/mock/Service.java",
            str(tmp_path),
            str(tmp_path / "out"),
            rag_config=RAGConfig(alpha=0.7, strategy="hybrid"),
        )

        assert rag.calls == [(parsed, str(tmp_path))]
        assert result.retrieval_strategy == "hybrid"
        assert result.context_sources == {"strategy": "hybrid", "chunks_indexed": 3}
        assert "### CONTEXTO ADICIONAL (RAG" in llm.calls[0][1]
        assert "// chunk from retriever" in llm.calls[0][1]

    def test_no_rag_config_skips_retrieval(self, tmp_path):
        rag = FakeRagPipeline(RAGResult(context="unused", sources={}))
        llm = RecordingLLM()

        result = _pipeline(llm=llm, rag=rag).generate(
            "/mock/Service.java", str(tmp_path), str(tmp_path / "out")
        )

        assert rag.calls == []
        assert result.retrieval_strategy == "ast"
        assert "CONTEXTO ADICIONAL" not in llm.calls[0][1]

    @pytest.mark.parametrize("strategy", ["ast", "rag", "hybrid"])
    def test_result_reports_the_configured_strategy(self, tmp_path, strategy):
        rag = FakeRagPipeline(RAGResult(context="ctx", sources={}))
        result = _pipeline(rag=rag).generate(
            "/mock/Service.java",
            str(tmp_path),
            str(tmp_path / "out"),
            rag_config=RAGConfig(strategy=strategy),
        )

        assert result.retrieval_strategy == strategy

    def test_empty_rag_context_leaves_the_prompt_unchanged(self, tmp_path):
        rag = FakeRagPipeline(RAGResult(context=None, sources={"results_retrieved": 0}))
        llm = RecordingLLM()

        result = _pipeline(llm=llm, rag=rag).generate(
            "/mock/Service.java",
            str(tmp_path),
            str(tmp_path / "out"),
            rag_config=RAGConfig(),
        )

        assert "CONTEXTO ADICIONAL" not in llm.calls[0][1]
        assert result.context_sources == {"results_retrieved": 0}

    def test_rag_config_context_budget_is_honoured(self, tmp_path):
        rag = FakeRagPipeline(RAGResult(context="x" * 5000, sources={}))
        llm = RecordingLLM()

        _pipeline(llm=llm, rag=rag).generate(
            "/mock/Service.java",
            str(tmp_path),
            str(tmp_path / "out"),
            rag_config=RAGConfig(max_context_tokens=10),
        )

        assert len(llm.calls[0][1]) < 400


class TestPublicInterface:
    def test_facade_accepts_injected_collaborators(self, tmp_path, monkeypatch):
        monkeypatch.setattr("orchestration.generator.get_output", lambda: FakeOutput())
        llm = RecordingLLM()

        result = generate_test_for_file(
            java_file_path="/mock/Service.java",
            java_project_path=str(tmp_path),
            output_dir=str(tmp_path / "out"),
            llm_client=llm,
            parser=FakeParser(_parsed()),
            resolver=FakeResolver([_dependency()]),
        )

        assert result.test_code == PACKAGED_REPLY
        assert "// Repository" in llm.calls[0][1]

    def test_dead_flags_are_gone_from_the_interface(self):
        parameters = inspect.signature(generate_test_for_file).parameters

        for removed in (
            "enable_metainfo_db",
            "enable_reftest_parity",
            "rag_enabled",
            "retrieval_strategy",
        ):
            assert removed not in parameters
        assert "rag_config" in parameters

    def test_generation_result_defaults(self):
        result = GenerationResult(test_code="code", output_path="/out/Test.java")

        assert result.timings == {}
        assert result.retrieval_strategy == "ast"
        assert result.context_sources == {}
        assert result.omitted_dependencies == []

    def test_rag_config_comes_from_the_app_config(self):
        app_config = SimpleNamespace(
            rag=SimpleNamespace(
                alpha=0.5,
                retrieval_top_k=12,
                max_context_tokens=2048,
                chroma_persist_dir="/tmp/chroma",
                embedding_model="model-x",
                retrieval_strategy="rag",
            )
        )

        config = RAGConfig.from_app_config(app_config)

        assert config == RAGConfig(
            alpha=0.5,
            retrieval_top_k=12,
            max_context_tokens=2048,
            chroma_persist_dir="/tmp/chroma",
            embedding_model="model-x",
            strategy="rag",
        )

    def test_rag_config_accepts_an_alpha_override(self):
        app_config = SimpleNamespace(
            rag=SimpleNamespace(
                alpha=0.5,
                retrieval_top_k=10,
                max_context_tokens=4096,
                chroma_persist_dir=".chroma_db",
                embedding_model="m",
                retrieval_strategy="hybrid",
            )
        )

        config = RAGConfig.from_app_config(app_config, alpha=0.7)

        assert config.alpha == 0.7
