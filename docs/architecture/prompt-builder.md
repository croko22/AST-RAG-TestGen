# Prompt Builder Module - Context Assembly

## Purpose

Assemble the dynamic prompt by combining code under test with extracted dependency context.

## Implementation

`core/prompt_builder.py` — the pure `build_prompt` function and the
`PromptBuilder` adapter.

## Key Method

```python
def build_prompt(
    parsed_class: ParsedJavaClass,
    dependencies: Sequence[ParsedJavaClass] = (),
    max_dependencies: int = 10,
    rag_context: str | None = None,
    max_context_tokens: int = 4000,
    feedback_context: str | None = None,
    context: ContextArm = "ast",
) -> tuple[str, str]:
    """Returns (code_under_test, dependency_context)"""
```

The function reads no files and resolves nothing: the generation pipeline parses
once, resolves dependencies once, and passes both objects in.
`PromptBuilder.build_prompt(java_file_path, ...)` remains as the file-based
adapter for scripts and the context experiment; it parses once and resolves
dependencies only when they are not supplied.

## Context Arms

`context` selects the project information in the prompt:

- `ast` (default): the steps below.
- `none`: only the class and its own public methods. Dependencies are not resolved, and passing
  dependencies, RAG text or compiler feedback raises an error.

To add an arm, extend `ContextArm` and build its text in `GenerationPipeline.prepare_prompt`. The
manifest, run IDs, results and dry run take it from there. See
[context arms](../benchmarks/context-arms/README.md) for the reasons behind `none`.

## Context Assembly Process

### 1. Parsed Class Under Test

```python
code_under_test = parsed_class.content  # FULL file content
```

### 2. Resolve Dependencies

`DependencyResolver.resolve_class_dependencies()` returns the project classes used by the class
under test, then the classes those refer to, up to `max_depth` hops (default 2). The generator
resolves them once and passes them in.

The order is fixed, so the same project always gives the same prompt:

1. Types in the class header, fields and method signatures
2. Types used only inside method bodies
3. Imports that the code does not use by name, such as static imports
4. Types in the header, fields and signatures of the classes above

Within each group, source order is kept.

### 3. Truncate

```python
lines = [format_declarations(d) for d in dependencies[:max_dependencies]]
```

`PromptBuilder.build` renders through its injected resolver's `format_signatures`
when one is given, so a custom resolver keeps control of the declaration text.
The pipeline calls `build_prompt` directly with the default formatter.

The last classes are dropped first, and a final comment says how many were left out.
`GenerationResult.omitted_dependencies` has their names. If the
direct dependencies already fill `max_dependencies`, no second-order class reaches the prompt.

### 4. Write the Declarations

`core/parsing/outline.py` cuts each dependency from the syntax tree and drops the implementation:

```java
// Store
package app;

public class Store<K> extends Base<K> implements AutoCloseable {
    public static final int MAX;
    public Store(int size, String... names) throws IOException;
    public List<K> find(final K key, byte[][] raw) throws NotFound;
    enum Mode {
        FAST, SAFE;
    }
}
```

| Kept | Dropped |
|------|---------|
| Type header: annotations, modifiers, generics, `extends`, `implements`, record components | Comments |
| Constructors, including private ones, so the class does not seem to have a default one | Method bodies and field values |
| Methods, fields and nested types that are not private | Private methods, fields and nested types |
| Names of enum constants | Arguments and bodies of enum constants |

### 5. List the Public Methods Under Test

The context starts with the public methods of the class under test, under their own heading.
"Dependency Context" follows only when there are declarations from other project files. Methods of nested types follow a
`// Outer.Nested` line.

## Design Choice: Signatures vs Full Code

**We send declarations, NOT full dependency code.**

| Approach | Tokens | Pros | Cons |
|----------|--------|------|------|
| Full code | High | Complete context | Expensive, LLM may copy implementations |
| Declarations | Low | Cheap, forces understanding | Missing implementation details |

**Rationale**: For test generation, we only need API contracts (constructors, method signatures, return types) to create and mock objects correctly. Full implementations add noise and increase cost.

## Output Format

```python
code_under_test = """
@Service
public class UsuarioService {
    private final UsuarioRepository usuarioRepository;
    // ... full implementation
}
"""

dependency_context = """
// UsuarioRepository
package com.example.demo.repository;
public interface UsuarioRepository {
    Usuario save(Usuario usuario);
}

// EmailService
public class EmailService {
    public void sendWelcomeEmail(String email);
}
"""
```

## Usage

In the pipeline the class and its dependencies are already in memory:

```python
from core.prompt_builder import build_prompt

code, context = build_prompt(parsed_class, dependencies, max_dependencies=5)
```

File-based callers keep the adapter:

```python
from core.prompt_builder import PromptBuilder
from rag.retriever import DependencyResolver, JavaFileRetriever

retriever = JavaFileRetriever("/path/to/project")
resolver = DependencyResolver(retriever)
builder = PromptBuilder(retriever, resolver)

code, context = builder.build_prompt("MyService.java", max_dependencies=5)
```

## Gotchas

- Dependencies are truncated when exceeding `max_dependencies`
- Types from outside the project are skipped and do not count towards `max_dependencies`
- Retrieved RAG text shares a budget of `max_context_tokens * 4` characters with this context and comes last. With the default budget, 138 of 811 benchmark classes leave no room for it at `max_dependencies=10`, and 216 at 30
- `JavaParser` still skips array and varargs types. This does not affect the prompt, but it affects RAG chunks, the MCP server and `gather_dataset.py`
