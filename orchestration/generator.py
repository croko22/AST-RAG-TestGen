"""
Orchestration layer for test generation.

This module provides the orchestration logic for generating tests,
separating business logic from CLI concerns.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from core.java_output import ensure_package, extract_java_code
from core.prompt_builder import DEFAULT_MAX_DEPTH
from output import get_output


@dataclass(slots=True)
class GenerationResult:
    test_code: str
    output_path: str
    timings: dict[str, int] = field(default_factory=dict)
    retrieval_strategy: str = "ast"
    context_sources: dict[str, Any] = field(default_factory=dict)
    attempt_count: int = 0
    compile_errors: list[str] = field(default_factory=list)
    final_status: str = "unknown"
    output_fixes: list[str] = field(default_factory=list)
    omitted_dependencies: list[str] = field(default_factory=list)


def generate_test_for_file(
    java_file_path: str,
    java_project_path: str,
    output_dir: str,
    max_dependencies: int = 10,
    llm_provider: str = "anthropic",
    llm_model: str = "claude-3-5-sonnet-20241022",
    enable_metainfo_db: bool = False,
    enable_reftest_parity: bool = False,
    rag_enabled: bool = False,
    rag_config: dict[str, Any] | None = None,
    retrieval_strategy: Literal["ast", "rag", "hybrid"] = "ast",
    feedback_config: Any = None,
    feedback_context: str | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    add_missing_package: bool = True,
    # Injectable seams (for testing / DI)
    parser: Any = None,
    retriever: Any = None,
    resolver: Any = None,
    llm_client: Any = None,
) -> GenerationResult:
    output = get_output()
    timings: dict[str, int] = {}

    t0 = time.perf_counter()
    output.print_info("[1/4] 📄 Parsing Java file...")
    parsed_class = _parse_java_file(java_file_path, parser=parser)
    timings["parse_ms"] = int((time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    output.print_info("[2/4] 🔍 Resolving dependencies...")
    dependency_context = _resolve_dependencies(
        parsed_class=parsed_class,
        project_path=Path(java_project_path),
        max_depth=max_depth,
        retriever=retriever,
        resolver=resolver,
    )
    timings["retrieval_ms"] = int((time.perf_counter() - t0) * 1000)

    rag_context: str | None = None
    context_sources: dict[str, Any] = {}

    if rag_enabled:
        t_rag = time.perf_counter()
        output.print_info("    📦 Running RAG retrieval...")
        from rag.pipeline import RAGConfig, RAGPipeline

        rag_pipeline_config = RAGConfig(
            alpha=(rag_config or {}).get("alpha", 0.5),
            retrieval_top_k=(rag_config or {}).get("retrieval_top_k", 10),
            max_context_tokens=(rag_config or {}).get("max_context_tokens", 4000),
            chroma_persist_dir=(rag_config or {}).get("chroma_persist_dir", ".chroma_db"),
            embedding_model=(rag_config or {}).get("embedding_model", "all-MiniLM-L6-v2"),
        )
        pipeline = RAGPipeline(rag_pipeline_config)
        result = pipeline.retrieve(
            parsed_class=parsed_class,
            project_path=java_project_path,
            strategy=retrieval_strategy,
        )
        rag_context = result.context
        context_sources = result.sources
        rag_ms = int((time.perf_counter() - t_rag) * 1000)
        timings["retrieval_ms"] = timings["retrieval_ms"] + rag_ms

    t0 = time.perf_counter()
    output.print_info("[3/4] 📝 Building prompt...")
    max_ctx_tokens = (rag_config or {}).get("max_context_tokens", 4000)
    code_under_test, dependency_signatures = _build_prompt(
        parsed_class=parsed_class,
        project_path=Path(java_project_path),
        dependency_context=dependency_context,
        max_dependencies=max_dependencies,
        rag_context=rag_context,
        max_context_tokens=max_ctx_tokens,
        feedback_context=feedback_context,
    )
    timings["prompt_ms"] = int((time.perf_counter() - t0) * 1000)

    output.print_info(f"    Context length: {len(dependency_signatures)} chars")

    t0 = time.perf_counter()
    output.print_info("[4/4] 🤖 Generating test with LLM...")
    test_code = _generate_test_with_llm(
        code_under_test=code_under_test,
        dependency_context=dependency_signatures,
        provider=llm_provider,
        model=llm_model,
        client=llm_client,
    )
    timings["llm_ms"] = int((time.perf_counter() - t0) * 1000)
    timings["llm_attempt_1_ms"] = timings["llm_ms"]

    cleaned_code = extract_java_code(test_code)
    output_fixes: list[str] = []
    if add_missing_package:
        packaged_code = ensure_package(cleaned_code, parsed_class.package)
        if packaged_code != cleaned_code:
            output_fixes.append("package")
            cleaned_code = packaged_code

    # Retries are owned by the benchmark runner (compile feedback loop), not here.
    attempt = 1
    compile_errors: list[str] = []
    final_status = "success"

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    test_class_name = f"{parsed_class.name}Test.java"
    test_file_path = output_path / test_class_name

    test_file_path.write_text(cleaned_code, encoding="utf-8")
    output.print_success(f"Test generated: {test_file_path}")

    return GenerationResult(
        test_code=cleaned_code,
        output_path=str(test_file_path),
        timings=timings,
        retrieval_strategy=retrieval_strategy,
        context_sources=context_sources,
        attempt_count=attempt,
        compile_errors=compile_errors,
        final_status=final_status,
        output_fixes=output_fixes,
        omitted_dependencies=[dep.name for dep in dependency_context[max_dependencies:]],
    )


def _parse_java_file(java_file_path: str, parser: Any = None):
    """Parse a Java file and extract its structure.

    Args:
        java_file_path: Path to the Java file.
        parser: Optional pre-configured parser instance.

    Returns:
        Parsed Java class.
    """
    if parser is not None:
        return parser.parse_file(java_file_path)
    from core.parsing.parser import JavaParser

    return JavaParser().parse_file(java_file_path)


def _resolve_dependencies(
    parsed_class, project_path: Path, max_depth: int, retriever: Any = None, resolver: Any = None
):
    """Resolve dependencies for a parsed Java class.

    Args:
        parsed_class: Parsed Java class.
        project_path: Root path of the Java project.
        max_depth: Maximum dependency resolution depth.
        retriever: Optional pre-configured retriever.
        resolver: Optional pre-configured resolver.

    Returns:
        Resolved dependencies, nearest first.
    """
    if resolver is None:
        from rag.retriever import DependencyResolver, JavaFileRetriever

        resolver = DependencyResolver(retriever or JavaFileRetriever(project_path))

    return resolver.resolve_class_dependencies(parsed_class, max_depth=max_depth)


def _build_prompt(
    parsed_class,
    project_path,
    dependency_context,
    max_dependencies,
    rag_context=None,
    max_context_tokens=4000,
    feedback_context=None,
):
    from core.prompt_builder import PromptBuilder
    from rag.retriever import DependencyResolver, JavaFileRetriever

    retriever = JavaFileRetriever(project_path)
    dependency_resolver = DependencyResolver(retriever)
    builder = PromptBuilder(retriever, dependency_resolver)

    java_file_path = parsed_class.file_path
    return builder.build_prompt(
        java_file_path=java_file_path,
        max_dependencies=max_dependencies,
        rag_context=rag_context,
        max_context_tokens=max_context_tokens,
        feedback_context=feedback_context,
        dependencies=dependency_context,
    )


def _generate_test_with_llm(
    code_under_test: str,
    dependency_context: str,
    provider: str,
    model: str,
    client: Any = None,
) -> str:
    """Generate test code using LLM.

    Args:
        code_under_test: Code under test.
        dependency_context: Dependency context.
        provider: LLM provider.
        model: LLM model.
        client: Optional pre-configured LLM client.

    Returns:
        Generated test code.
    """
    if client is not None:
        return client.generate_test(code_under_test, dependency_context)

    from llm.client_new import LLMClient, LLMConfig

    llm_config = LLMConfig(
        provider=provider,
        model=model,
        temperature=0.3,
        max_tokens=4096,
    )
    c = LLMClient(llm_config)
    return c.generate_test(code_under_test, dependency_context)
