"""FastMCP server exposing AST-RAG TestGen pipeline as MCP tools."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any


def _import_fastmcp():
    try:
        from fastmcp import FastMCP

        return FastMCP
    except ImportError:
        pass

    try:
        from mcp.server.fastmcp import FastMCP

        return FastMCP
    except ImportError:
        raise ImportError(
            "fastmcp is not installed. Install with: pip install 'ast-rag-testgen[mcp]'"
        ) from None


class MCPServer:
    def __init__(self, config=None):
        self._config = config
        mcp_class = _import_fastmcp()
        self._mcp = mcp_class(
            name="ast-rag-testgen",
            instructions="Java unit test generation using AST-based RAG pipeline",
        )
        self._register_tools()

    def _register_tools(self):
        @self._mcp.tool()
        def generate_tests(
            java_file: str,
            project_path: str,
            provider: str | None = None,
            model: str | None = None,
            rag_enabled: bool = True,
            alpha: float = 0.7,
        ) -> dict[str, Any]:
            return _handle_generate_tests(
                java_file, project_path, provider, model, rag_enabled, alpha, self._config
            )

        @self._mcp.tool()
        def analyze_code(
            java_file: str,
            project_path: str,
        ) -> dict[str, Any]:
            return _handle_analyze_code(java_file, project_path)

        @self._mcp.tool()
        def coverage_suggestions(
            test_file: str,
            project_path: str,
        ) -> dict[str, Any]:
            return _handle_coverage_suggestions(test_file, project_path, self._config)

    def run_stdio(self):
        self._mcp.run(transport="stdio")

    def run_http(self, host: str = "127.0.0.1", port: int = 8000):
        self._mcp.run(transport="sse", host=host, port=port)

    def get_mcp(self):
        return self._mcp


def _pipeline_handler(handler_fn):
    """Wrap an MCP handler with timing + error envelope.

    Returns a function that captures timing and wraps errors into
    a consistent {status, data, timings} envelope.
    """

    def wrapped(*args, **kwargs):
        t_start = time.perf_counter()
        try:
            result = handler_fn(*args, **kwargs)
            elapsed_ms = int((time.perf_counter() - t_start) * 1000)
            result["timings"] = {"total_ms": elapsed_ms}
            return result
        except Exception as e:
            elapsed_ms = int((time.perf_counter() - t_start) * 1000)
            return {
                "status": "error",
                "error": str(e),
                "timings": {"total_ms": elapsed_ms},
            }

    return wrapped


@_pipeline_handler
def _handle_generate_tests(
    java_file: str,
    project_path: str,
    provider: str | None,
    model: str | None,
    rag_enabled: bool,
    alpha: float,
    config: Any,
) -> dict[str, Any]:
    from config import get_config

    app_config = config or get_config()
    effective_provider = provider or app_config.llm.provider
    effective_model = model or app_config.llm.model

    from orchestration.generator import generate_test_for_file
    from rag.pipeline import RAGConfig

    rag_config = RAGConfig.from_app_config(app_config, alpha=alpha) if rag_enabled else None
    result = generate_test_for_file(
        java_file_path=java_file,
        java_project_path=project_path,
        output_dir=str(app_config.java.test_output_dir),
        max_dependencies=app_config.java.max_dependencies,
        llm_provider=effective_provider,
        llm_model=effective_model,
        rag_config=rag_config,
    )

    return {
        "status": "ok",
        "test_code": result.test_code,
        "output_path": result.output_path,
        "timings": result.timings,
        "retrieval_strategy": result.retrieval_strategy,
        "context_sources": result.context_sources,
    }


@_pipeline_handler
def _handle_analyze_code(java_file: str, project_path: str) -> dict[str, Any]:
    file_path = Path(java_file)
    if not file_path.exists():
        return {
            "status": "error",
            "error": f"File not found: {java_file}",
        }

    from core.parsing.parser import JavaParser

    parser = JavaParser()
    parsed = parser.parse_file(str(file_path))

    from rag.retriever import DependencyResolver, JavaFileRetriever

    retriever = JavaFileRetriever(project_path)
    resolver = DependencyResolver(retriever)

    dep_graph: list[dict[str, str]] = []
    for imp in parsed.imports:
        resolved = resolver.resolve_dependencies(imp, max_depth=2)
        for dep in resolved:
            dep_graph.append(
                {
                    "name": dep.name,
                    "type": dep.type,
                    "package": dep.package or "",
                }
            )

    methods_info = [
        {
            "name": m.name,
            "visibility": m.visibility,
            "return_type": m.return_type,
            "parameters": [{"type": p[0], "name": p[1]} for p in m.parameters],
            "is_static": m.is_static,
            "is_abstract": m.is_abstract,
            "effective_loc": m.effective_loc,
        }
        for m in parsed.methods
    ]

    fields_info = [
        {
            "name": f.name,
            "type": f.type,
            "visibility": f.visibility,
            "is_static": f.is_static,
            "is_final": f.is_final,
        }
        for f in parsed.fields
    ]

    return {
        "status": "ok",
        "class_name": parsed.name,
        "package": parsed.package,
        "is_interface": parsed.is_interface,
        "is_abstract": parsed.is_abstract,
        "imports": parsed.imports,
        "fields": fields_info,
        "methods": methods_info,
        "dependency_count": len(dep_graph),
        "dependencies": dep_graph[:50],
        "file_path": str(parsed.file_path),
    }


@_pipeline_handler
def _handle_coverage_suggestions(
    test_file: str,
    project_path: str,
    config: Any,
) -> dict[str, Any]:
    test_path = Path(test_file)
    if not test_path.exists():
        return {
            "status": "error",
            "error": f"Test file not found: {test_file}",
        }

    from config import get_config

    app_config = config or get_config()

    from benchmark.evaluator import EvaluationCommands, evaluate_test_file

    postproc = app_config.postproc
    test_enabled = bool(postproc.auto_run and postproc.test_cmd)
    commands = EvaluationCommands(
        compile_cmd=postproc.compile_cmd
        if postproc.auto_compile and postproc.compile_cmd
        else None,
        test_cmd=postproc.test_cmd if test_enabled else None,
        coverage_cmd=postproc.coverage_cmd if test_enabled and postproc.coverage_cmd else None,
    )
    evaluation = evaluate_test_file(
        test_path,
        project_path,
        commands,
        quality_threshold=postproc.quality_threshold,
    )
    quality = evaluation.quality

    compile_result = None
    if evaluation.compile is not None:
        compile_result = {
            "success": evaluation.compile.success,
            "errors": evaluation.compile.errors,
            "warnings": evaluation.compile.warnings,
        }

    test_result = None
    if evaluation.test_run is not None:
        test_result = {
            "success": evaluation.test_run.success,
            "passed": evaluation.test_run.passed,
            "failed": evaluation.test_run.failed,
            "errors": evaluation.test_run.errors,
            "test_count": evaluation.test_run.test_count,
        }

    coverage_reason = evaluation.coverage.reason
    if evaluation.coverage.line_pct is None and coverage_reason is None:
        coverage_reason = evaluation.failure_type or "coverage_unavailable"
    coverage_result = {
        "line_pct": evaluation.coverage.line_pct,
        "branch_pct": evaluation.coverage.branch_pct,
        "source": evaluation.coverage.source,
        "reason": coverage_reason,
    }

    suggestions: list[str] = []

    if quality.trivial_flag:
        suggestions.append("Generated tests are below quality threshold — consider re-generating")

    if quality.assertion_count == 0:
        suggestions.append("No assertions found — add meaningful assertions")
    elif quality.assertion_density < 50:
        suggestions.append("Low assertion density — add more assertions per test")

    if quality.test_count == 0:
        suggestions.append("No @Test methods found — verify test class structure")
    elif quality.test_count < 3:
        suggestions.append(f"Only {quality.test_count} test(s) — consider adding more test cases")

    for issue in quality.issues:
        suggestions.append(issue)

    return {
        "status": "ok",
        "quality": {
            "score": quality.score,
            "test_count": quality.test_count,
            "assertion_count": quality.assertion_count,
            "assertion_density": quality.assertion_density,
            "meaningfulness": quality.meaningfulness,
            "diversity": quality.diversity,
            "trivial_flag": quality.trivial_flag,
        },
        "compile": compile_result,
        "test_run": test_result,
        "coverage": coverage_result,
        "suggestions": suggestions,
    }
