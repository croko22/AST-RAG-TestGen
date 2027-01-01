"""
Prompt builder module for assembling the master prompt
with code under test and extracted context.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Literal, get_args

from core.parsing.models import MethodSignature, ParsedJavaClass
from core.parsing.outline import format_declarations, public_methods

# Which project context the prompt has. "none" is the plain-prompt baseline and "random"
# the placebo: unrelated project types, as many and as long as the real dependencies.
ContextArm = Literal["none", "random", "ast"]
DEFAULT_CONTEXT: ContextArm = "ast"

PUBLIC_METHODS_HEADING = "## Public Methods of the Class Under Test"
DEPENDENCY_HEADING = "## Dependency Context"

DEFAULT_MAX_DEPTH = 2
DEFAULT_MAX_CONTEXT_TOKENS = 4000
DependencyFormatter = Callable[[ParsedJavaClass], str]


def build_prompt(
    parsed_class: ParsedJavaClass,
    dependencies: Sequence[ParsedJavaClass] = (),
    max_dependencies: int = 10,
    rag_context: str | None = None,
    max_context_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS,
    feedback_context: str | None = None,
    format_dependency: DependencyFormatter = format_declarations,
    context: ContextArm = DEFAULT_CONTEXT,
) -> tuple[str, str]:
    """Build the prompt from an already parsed class and its resolved dependencies.

    No file is read and no dependency is resolved here: callers pass the parsed
    class and the dependencies they resolved, so prompt assembly stays free of
    I/O and returns the same text for the same objects. ``format_dependency``
    renders each declaration; the default is the source outline.

    With ``context="none"`` the prompt has the class and the list of its own
    public methods, which both arms share. Text that comes from other project
    files is an error there, not something to drop silently.

    The second text has its own headings. "Dependency Context" appears only when
    something from other project files follows it.

    Returns:
        Tuple of (code_under_test, dependency_context)
    """
    if context not in get_args(ContextArm):
        raise ValueError(f"Unknown context arm: {context}")
    if context == "none":
        project_text = {
            "dependencies": dependencies,
            "rag_context": rag_context,
            # Compiler errors quote signatures of other project classes.
            "feedback_context": feedback_context,
        }
        given = [name for name, value in project_text.items() if value]
        if given:
            raise ValueError(f"The none context cannot include {', '.join(given)}")

    declarations = _build_dependency_context(dependencies, max_dependencies, format_dependency)
    public_methods_context = _build_public_methods_context(parsed_class)
    dependency_context = f"{PUBLIC_METHODS_HEADING}\n{public_methods_context}\n"
    if declarations or rag_context:
        dependency_context += f"{DEPENDENCY_HEADING}\n{declarations}"

    if rag_context:
        rag_section = _format_rag_context(rag_context)
        char_budget = max_context_tokens * 4
        remaining = char_budget - len(dependency_context)
        if remaining < len(rag_section):
            rag_section = rag_section[: max(0, remaining)]
        dependency_context = dependency_context + "\n" + rag_section

    if feedback_context:
        feedback_section = _format_feedback_context(feedback_context)
        dependency_context = dependency_context + "\n" + feedback_section

    return parsed_class.content, dependency_context


def _build_dependency_context(
    dependencies: Sequence[ParsedJavaClass],
    max_dependencies: int,
    format_dependency: DependencyFormatter,
) -> str:
    """Render dependency declarations, nearest first, and count the omitted ones."""
    dependencies = list(dependencies)
    lines = [format_dependency(dependency) for dependency in dependencies[:max_dependencies]]
    omitted = len(dependencies) - max_dependencies
    if omitted > 0:
        lines.append(f"\n// ... and {omitted} more dependencies (truncated)")
    return "\n".join(lines)


def _build_public_methods_context(parsed_class: ParsedJavaClass) -> str:
    """List the public methods the model may call in its tests."""
    lines = [f"// MÉTODOS PÚBLICOS DE {parsed_class.name} (usa SOLO estos en los tests):", ""]
    lines.extend(f"    {line}" for line in public_methods(parsed_class.content))
    lines.append("")
    return "\n".join(lines)


def _format_rag_context(rag_context: str) -> str:
    header = "### CONTEXTO ADICIONAL (RAG - Recuperación Semántica)"
    return f"{header}\n{rag_context}"


def _format_feedback_context(feedback_context: str) -> str:
    instruction = (
        "Tu intento anterior NO compilo. Corrige UNICAMENTE los errores del compilador "
        "listados abajo. No inventes clases, metodos, constructores ni firmas que no "
        "aparezcan en el contexto; usa exclusivamente los simbolos disponibles."
    )
    return f"### FEEDBACK DE INTENTO ANTERIOR\n{instruction}\n\n{feedback_context}"


class PromptBuilder:
    """Assemble prompts from a parsed class, or from a file for older callers.

    ``build`` is the in-memory entry point used by the generation pipeline.
    ``build_prompt`` keeps the file-based entry point used by scripts and by the
    context experiment: it parses once, resolves dependencies when they are not
    given, then delegates to ``build``.
    """

    def __init__(self, retriever: Any = None, dependency_resolver: Any = None):
        """
        Initialize the prompt builder.

        Args:
            retriever: JavaFileRetriever instance; required by ``build_prompt``.
            dependency_resolver: DependencyResolver instance; required by
                ``build_prompt`` when dependencies are not passed in.
        """
        self.retriever = retriever
        self.dependency_resolver = dependency_resolver

    def build(
        self,
        parsed_class: ParsedJavaClass,
        dependencies: Sequence[ParsedJavaClass] = (),
        *,
        max_dependencies: int = 10,
        rag_context: str | None = None,
        max_context_tokens: int = 4000,
        feedback_context: str | None = None,
    ) -> tuple[str, str]:
        """Build the prompt for an already parsed class and its dependencies."""
        format_dependency = (
            self.dependency_resolver.format_signatures
            if self.dependency_resolver is not None
            else format_declarations
        )
        return build_prompt(
            parsed_class,
            dependencies,
            max_dependencies=max_dependencies,
            rag_context=rag_context,
            max_context_tokens=max_context_tokens,
            feedback_context=feedback_context,
            format_dependency=format_dependency,
        )

    def build_prompt(
        self,
        java_file_path: str,
        max_dependencies: int = 10,
        rag_context: str | None = None,
        max_context_tokens: int = 4000,
        feedback_context: str | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        dependencies: Sequence[ParsedJavaClass] | None = None,
    ) -> tuple[str, str]:
        """
        Build the complete prompt with code and context from a file path.

        Args:
            java_file_path: Path to the Java file to test
            max_dependencies: Maximum number of dependencies to include
            rag_context: Optional RAG-retrieved context to include
            max_context_tokens: Maximum token budget for combined context
            feedback_context: Optional feedback from a previous attempt to include
            max_depth: How many hops to follow from the class under test
            dependencies: Already resolved dependencies, nearest first. Resolved
                here with max_depth when omitted.

        Returns:
            Tuple of (code_under_test, dependency_context)
        """
        parsed = self.retriever.parse_file(java_file_path)
        if not parsed:
            raise ValueError(f"Could not parse file: {java_file_path}")

        if dependencies is None:
            dependencies = self.dependency_resolver.resolve_class_dependencies(
                parsed, max_depth=max_depth
            )

        return self.build(
            parsed,
            dependencies,
            max_dependencies=max_dependencies,
            rag_context=rag_context,
            max_context_tokens=max_context_tokens,
            feedback_context=feedback_context,
        )

    def format_method_signatures(self, class_name: str, methods: list[MethodSignature]) -> str:
        """
        Format method signatures for a class.

        Args:
            class_name: Name of the class
            methods: List of method signatures

        Returns:
            Formatted string
        """
        lines = [f"// {class_name}"]
        lines.append("")

        for method in methods:
            params = ", ".join(f"{t} {n}" for t, n in method.parameters)
            visibility = method.visibility
            static = "static " if method.is_static else ""
            lines.append(f"    {visibility} {static}{method.return_type} {method.name}({params});")

        lines.append("")
        return "\n".join(lines)


def build_test_prompt(
    java_file_path: str,
    java_project_path: str,
    max_dependencies: int = 10,
    rag_context: str | None = None,
    max_context_tokens: int = 4000,
    feedback_context: str | None = None,
) -> tuple[str, str]:
    """
    Convenience function to build the test prompt.

    Args:
        java_file_path: Path to the Java file to test
        java_project_path: Root path of the Java project
        max_dependencies: Maximum dependencies to include
        rag_context: Optional RAG-retrieved context
        max_context_tokens: Maximum token budget for combined context
        feedback_context: Optional feedback from a previous attempt

    Returns:
        Tuple of (code_under_test, dependency_context)
    """
    from rag.retriever import DependencyResolver, JavaFileRetriever

    retriever = JavaFileRetriever(java_project_path)
    resolver = DependencyResolver(retriever)
    builder = PromptBuilder(retriever, resolver)
    return builder.build_prompt(
        java_file_path,
        max_dependencies,
        rag_context=rag_context,
        max_context_tokens=max_context_tokens,
        feedback_context=feedback_context,
    )


if __name__ == "__main__":
    # Example usage
    import sys

    if len(sys.argv) < 3:
        print("Usage: python prompt_builder.py <java_file> <project_path>")
        sys.exit(1)

    java_file = sys.argv[1]
    project_path = sys.argv[2]

    code, context = build_test_prompt(java_file, project_path)

    print("=" * 50)
    print("CODE UNDER TEST:")
    print("=" * 50)
    print(code)

    print("\n" + "=" * 50)
    print("DEPENDENCY CONTEXT:")
    print("=" * 50)
    print(context)
