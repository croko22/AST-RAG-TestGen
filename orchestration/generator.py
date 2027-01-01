"""
Orchestration layer for test generation.

A generation parses one Java file, resolves its project dependencies, builds
the prompt from those objects and asks the model for a test. Collaborators can
be injected so every step runs on the supplied instances instead of objects
created behind the caller's back.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from core.java_output import ensure_package, extract_java_code
from core.parsing.models import ParsedJavaClass
from core.prompt_builder import (
    DEFAULT_CONTEXT,
    DEFAULT_MAX_CONTEXT_TOKENS,
    DEFAULT_MAX_DEPTH,
    ContextArm,
    build_prompt,
)
from core.random_context import choose_unrelated
from output import get_output
from rag.pipeline import RAGConfig, RAGPipeline, RAGResult

DEFAULT_LLM_TEMPERATURE = 0.3
DEFAULT_LLM_MAX_TOKENS = 4096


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


@dataclass(slots=True)
class PreparedPrompt:
    """Everything known before the model is called."""

    parsed_class: ParsedJavaClass
    code_under_test: str
    dependency_context: str
    timings: dict[str, int] = field(default_factory=dict)
    context_sources: dict[str, Any] = field(default_factory=dict)
    omitted_dependencies: list[str] = field(default_factory=list)


class GenerationPipeline:
    """Generate a unit test for one Java file with injected collaborators.

    Each collaborator is optional. A missing one is created with its default
    only for the step that needs it; a supplied one is used by that step, so a
    generation never builds a second parser, retriever, resolver, RAG pipeline
    or LLM client behind the caller's back.
    """

    def __init__(
        self,
        *,
        parser: Any = None,
        retriever: Any = None,
        resolver: Any = None,
        llm_client: Any = None,
        rag_pipeline: Any = None,
        output: Any = None,
    ) -> None:
        self._parser = parser
        self._retriever = retriever
        self._resolver = resolver
        self._llm_client = llm_client
        self._rag_pipeline = rag_pipeline
        self._output = output
        self._projects: dict[str, list[ParsedJavaClass]] = {}

    def generate(
        self,
        java_file_path: str,
        java_project_path: str,
        output_dir: str,
        *,
        max_dependencies: int = 10,
        llm_provider: str = "anthropic",
        llm_model: str = "claude-3-5-sonnet-20241022",
        rag_config: RAGConfig | None = None,
        feedback_context: str | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        add_missing_package: bool = True,
        context: ContextArm = DEFAULT_CONTEXT,
        context_seed: int = 0,
    ) -> GenerationResult:
        """Run parse, dependency resolution, prompt assembly and generation."""
        output = get_output() if self._output is None else self._output
        prompt = self.prepare_prompt(
            java_file_path,
            java_project_path,
            max_dependencies=max_dependencies,
            rag_config=rag_config,
            feedback_context=feedback_context,
            max_depth=max_depth,
            context=context,
            context_seed=context_seed,
        )
        parsed_class = prompt.parsed_class
        timings = prompt.timings

        t0 = time.perf_counter()
        output.print_info("[4/4] 🤖 Generating test with LLM...")
        test_code = self._generate_with_llm(
            prompt.code_under_test, prompt.dependency_context, llm_provider, llm_model
        )
        timings["llm_ms"] = _elapsed_ms(t0)
        timings["llm_attempt_1_ms"] = timings["llm_ms"]

        cleaned_code = extract_java_code(test_code)
        output_fixes: list[str] = []
        if add_missing_package:
            packaged_code = ensure_package(cleaned_code, parsed_class.package)
            if packaged_code != cleaned_code:
                output_fixes.append("package")
                cleaned_code = packaged_code

        # Retries are owned by the benchmark runner (compile feedback loop), not here.
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        test_file_path = output_path / f"{parsed_class.name}Test.java"
        test_file_path.write_text(cleaned_code, encoding="utf-8")
        output.print_success(f"Test generated: {test_file_path}")

        return GenerationResult(
            test_code=cleaned_code,
            output_path=str(test_file_path),
            timings=timings,
            retrieval_strategy=rag_config.strategy if rag_config else context,
            context_sources=prompt.context_sources,
            attempt_count=1,
            compile_errors=[],
            final_status="success",
            output_fixes=output_fixes,
            omitted_dependencies=prompt.omitted_dependencies,
        )

    def prepare_prompt(
        self,
        java_file_path: str,
        java_project_path: str,
        *,
        max_dependencies: int = 10,
        rag_config: RAGConfig | None = None,
        feedback_context: str | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        context: ContextArm = DEFAULT_CONTEXT,
        context_seed: int = 0,
    ) -> PreparedPrompt:
        """Run every step before the model call, so a dry run sees the real prompt.

        ``context_seed`` only changes which types the random context draws.
        """
        if context != "ast" and rag_config is not None:
            raise ValueError(f"The {context} context cannot use retrieval")
        if context == "random" and feedback_context:
            # Compiler errors quote the signatures that this arm must not show.
            raise ValueError("The random context cannot include feedback_context")
        output = get_output() if self._output is None else self._output
        timings: dict[str, int] = {}

        t0 = time.perf_counter()
        output.print_info("[1/4] 📄 Parsing Java file...")
        parsed_class = self._parse(java_file_path)
        timings["parse_ms"] = _elapsed_ms(t0)

        t0 = time.perf_counter()
        output.print_info("[2/4] 🔍 Resolving dependencies...")
        dependencies = (
            []
            if context == "none"
            else self._resolve_dependencies(parsed_class, java_project_path, max_depth)
        )
        if context == "random" and dependencies:
            dependencies = choose_unrelated(
                parsed_class,
                dependencies,
                self._project_types(java_project_path),
                limit=max_dependencies,
                seed=context_seed,
            )
        timings["retrieval_ms"] = _elapsed_ms(t0)

        rag_context: str | None = None
        context_sources: dict[str, Any] = {}
        if rag_config is not None:
            t_rag = time.perf_counter()
            output.print_info("    📦 Running RAG retrieval...")
            rag_result = self._retrieve_rag(parsed_class, java_project_path, rag_config)
            rag_context = rag_result.context
            context_sources = rag_result.sources
            timings["retrieval_ms"] += _elapsed_ms(t_rag)

        t0 = time.perf_counter()
        output.print_info("[3/4] 📝 Building prompt...")
        max_context_tokens = (
            rag_config.max_context_tokens if rag_config else DEFAULT_MAX_CONTEXT_TOKENS
        )
        code_under_test, dependency_context = build_prompt(
            parsed_class,
            dependencies,
            max_dependencies=max_dependencies,
            rag_context=rag_context,
            max_context_tokens=max_context_tokens,
            feedback_context=feedback_context,
            context=context,
        )
        timings["prompt_ms"] = _elapsed_ms(t0)

        output.print_info(f"    Context length: {len(dependency_context)} chars")

        return PreparedPrompt(
            parsed_class=parsed_class,
            code_under_test=code_under_test,
            dependency_context=dependency_context,
            timings=timings,
            context_sources=context_sources,
            omitted_dependencies=[dep.name for dep in dependencies[max_dependencies:]],
        )

    def _parse(self, java_file_path: str) -> ParsedJavaClass:
        if self._parser is None:
            from core.parsing.parser import JavaParser

            self._parser = JavaParser()
        return cast(ParsedJavaClass, self._parser.parse_file(java_file_path))

    def _resolve_dependencies(
        self, parsed_class: ParsedJavaClass, project_path: str, max_depth: int
    ) -> list[ParsedJavaClass]:
        resolver = self._resolver
        if resolver is None:
            from rag.retriever import DependencyResolver, JavaFileRetriever

            retriever = self._retriever or JavaFileRetriever(project_path)
            resolver = DependencyResolver(retriever)
        return cast(
            "list[ParsedJavaClass]",
            resolver.resolve_class_dependencies(parsed_class, max_depth=max_depth),
        )

    def _project_types(self, project_path: str) -> list[ParsedJavaClass]:
        """Parse the main sources of a project once."""
        if project_path not in self._projects:
            from rag.retriever import JavaFileRetriever

            files = JavaFileRetriever(project_path).get_all_java_files()
            main = [f for f in files if "/src/test/" not in Path(f).as_posix()]
            parsed = [self._parse(file_path) for file_path in main]
            self._projects[project_path] = [p for p in parsed if p and p.name != "Unknown"]
        return self._projects[project_path]

    def _retrieve_rag(
        self, parsed_class: ParsedJavaClass, project_path: str, rag_config: RAGConfig
    ) -> RAGResult:
        pipeline = self._rag_pipeline or RAGPipeline(rag_config)
        return pipeline.retrieve(parsed_class=parsed_class, project_path=project_path)

    def _generate_with_llm(
        self,
        code_under_test: str,
        dependency_context: str,
        provider: str,
        model: str,
    ) -> str:
        client = self._llm_client
        if client is None:
            from llm.client_new import LLMClient, LLMConfig

            config = LLMConfig(
                provider=provider,
                model=model,
                temperature=DEFAULT_LLM_TEMPERATURE,
                max_tokens=DEFAULT_LLM_MAX_TOKENS,
            )
            client = LLMClient(config)
        return cast("str", client.generate_test(code_under_test, dependency_context))


def _elapsed_ms(since: float) -> int:
    return int((time.perf_counter() - since) * 1000)


def generate_test_for_file(
    java_file_path: str,
    java_project_path: str,
    output_dir: str,
    max_dependencies: int = 10,
    llm_provider: str = "anthropic",
    llm_model: str = "claude-3-5-sonnet-20241022",
    rag_config: RAGConfig | None = None,
    feedback_context: str | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    add_missing_package: bool = True,
    feedback_config: Any = None,
    parser: Any = None,
    retriever: Any = None,
    resolver: Any = None,
    llm_client: Any = None,
    rag_pipeline: Any = None,
    context: ContextArm = DEFAULT_CONTEXT,
    context_seed: int = 0,
) -> GenerationResult:
    """Generate a unit test for one Java file.

    Args:
        java_file_path: Java file to generate a test for.
        java_project_path: Root directory of the Java project.
        output_dir: Directory that receives ``{ClassName}Test.java``.
        max_dependencies: Maximum dependency declarations included in the prompt.
        llm_provider: Provider name (anthropic, openai, glm, gemini, nvidia, openrouter).
        llm_model: Model name.
        rag_config: RAG settings; ``None`` disables retrieval.
        feedback_context: Compiler errors from a previous attempt.
        max_depth: How many hops of dependencies to resolve.
        add_missing_package: Declare the class package when the model omits it.
        feedback_config: Accepted for backward compatibility and ignored; retries
            belong to the benchmark runner.
        parser: Optional object with ``parse_file(path)``.
        retriever: Optional ``JavaFileRetriever``-like object.
        resolver: Optional object with ``resolve_class_dependencies(parsed, max_depth)``.
        llm_client: Optional object with ``generate_test(code, context)``.
        rag_pipeline: Optional object with ``retrieve(parsed_class, project_path)``.
        context: Project context in the prompt: ``ast`` (dependency declarations),
            ``random`` (unrelated declarations of the same length) or ``none``
            (nothing from other project files).
        context_seed: Changes which declarations the random context draws.
    """
    _ = feedback_config
    return GenerationPipeline(
        parser=parser,
        retriever=retriever,
        resolver=resolver,
        llm_client=llm_client,
        rag_pipeline=rag_pipeline,
    ).generate(
        java_file_path=java_file_path,
        java_project_path=java_project_path,
        output_dir=output_dir,
        max_dependencies=max_dependencies,
        llm_provider=llm_provider,
        llm_model=llm_model,
        rag_config=rag_config,
        feedback_context=feedback_context,
        max_depth=max_depth,
        add_missing_package=add_missing_package,
        context=context,
        context_seed=context_seed,
    )
