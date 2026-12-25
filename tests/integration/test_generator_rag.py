"""Integration tests: generation pipeline over a real Java project."""

from __future__ import annotations

from pathlib import Path

from core.parsing.parser import JavaParser
from orchestration.generator import GenerationPipeline, generate_test_for_file
from rag.pipeline import RAGConfig, RAGResult
from rag.retriever import DependencyResolver, JavaFileRetriever

JAVA_REPLY = "package app;\n\npublic class ServiceTest {}"


class FakeOutput:
    def print_info(self, message: str) -> None:
        pass

    def print_success(self, message: str) -> None:
        pass


class RecordingLLM:
    def __init__(self, reply: str = JAVA_REPLY) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        self.calls.append((code_under_test, dependency_context))
        return self.reply


class FakeRagPipeline:
    def __init__(self, result: RAGResult) -> None:
        self.result = result
        self.calls: list[tuple[object, str]] = []

    def retrieve(self, parsed_class, project_path):
        self.calls.append((parsed_class, project_path))
        return self.result


def _write(root: Path, qualified_name: str, body: str) -> Path:
    package, _, name = qualified_name.rpartition(".")
    path = root / "src/main/java" / package.replace(".", "/") / f"{name}.java"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"package {package};\n{body}", encoding="utf-8")
    return path


def _project(tmp_path: Path) -> Path:
    _write(tmp_path, "app.Repository", "public interface Repository { String findAll(); }")
    return _write(
        tmp_path,
        "app.Service",
        "public class Service {\n"
        "    private Repository repo;\n"
        "    public String getData() { return repo.findAll(); }\n"
        "}",
    )


def _pipeline(llm=None, rag=None, parser=None, retriever=None, resolver=None):
    return GenerationPipeline(
        parser=parser,
        retriever=retriever,
        resolver=resolver,
        llm_client=llm or RecordingLLM(),
        rag_pipeline=rag,
        output=FakeOutput(),
    )


class TestPipelineOverRealProject:
    def test_ast_only_resolves_project_context(self, tmp_path):
        service = _project(tmp_path)
        llm = RecordingLLM()

        result = _pipeline(llm=llm).generate(str(service), str(tmp_path), str(tmp_path / "out"))

        code_under_test, context = llm.calls[0]
        assert "class Service" in code_under_test
        assert "// Repository" in context
        assert "String findAll();" in context
        assert "// MÉTODOS PÚBLICOS DE Service" in context
        assert result.retrieval_strategy == "ast"
        assert result.context_sources == {}
        assert (tmp_path / "out" / "ServiceTest.java").read_text(encoding="utf-8") == JAVA_REPLY
        assert set(result.timings) >= {"parse_ms", "retrieval_ms", "prompt_ms", "llm_ms"}

    def test_rag_config_adds_retrieved_context(self, tmp_path):
        service = _project(tmp_path)
        llm = RecordingLLM()
        rag = FakeRagPipeline(
            RAGResult(
                context="// retrieved chunk",
                sources={"strategy": "hybrid", "chunks_indexed": 7, "results_retrieved": 2},
            )
        )

        result = _pipeline(llm=llm, rag=rag).generate(
            str(service),
            str(tmp_path),
            str(tmp_path / "out"),
            rag_config=RAGConfig(alpha=0.7, retrieval_top_k=5, strategy="hybrid"),
        )

        assert rag.calls and rag.calls[0][0].name == "Service"
        assert rag.calls[0][1] == str(tmp_path)
        _, context = llm.calls[0]
        assert "### CONTEXTO ADICIONAL (RAG" in context
        assert "// retrieved chunk" in context
        assert result.retrieval_strategy == "hybrid"
        assert result.context_sources == {
            "strategy": "hybrid",
            "chunks_indexed": 7,
            "results_retrieved": 2,
        }

    def test_parser_is_called_once_and_resolver_is_injected(self, tmp_path):
        service = _project(tmp_path)
        real_parse = JavaParser().parse_file
        paths: list[str] = []

        class CountingParser:
            def parse_file(self, path: str):
                paths.append(path)
                return real_parse(path)

        retriever = JavaFileRetriever(str(tmp_path))
        resolver = DependencyResolver(retriever)
        llm = RecordingLLM()

        _pipeline(
            llm=llm, parser=CountingParser(), retriever=retriever, resolver=resolver
        ).generate(str(service), str(tmp_path), str(tmp_path / "out"))

        assert paths == [str(service)]
        assert "// Repository" in llm.calls[0][1]

    def test_default_collaborators_run_the_same_pipeline(self, tmp_path, monkeypatch):
        service = _project(tmp_path)
        llm = RecordingLLM()
        monkeypatch.setattr("orchestration.generator.get_output", lambda: FakeOutput())

        result = generate_test_for_file(
            java_file_path=str(service),
            java_project_path=str(tmp_path),
            output_dir=str(tmp_path / "out"),
            llm_client=llm,
        )

        assert "// Repository" in llm.calls[0][1]
        assert result.retrieval_strategy == "ast"
