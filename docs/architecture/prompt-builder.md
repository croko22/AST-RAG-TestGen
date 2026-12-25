# Prompt Builder Module - Context Assembly

## Purpose

Assemble the dynamic prompt by combining code under test with extracted dependency context.

## Implementation

`core/prompt_builder.py` - `PromptBuilder` class.

## Key Method

```python
def build_prompt(
    self,
    java_file_path: str,
    max_dependencies: int = 10,
    max_depth: int = 2,
    ...
) -> tuple[str, str]:
    """Returns (code_under_test, dependency_context)"""
```

## Context Assembly Process

### 1. Parse File Under Test

```python
parsed = self.retriever.parse_file(java_file_path)
code_under_test = parsed.content  # FULL file content
```

### 2. Resolve Dependencies

`DependencyResolver.resolve_class_dependencies()` returns the project classes named in the
imports, fields and method signatures of the class under test, then the classes those refer to,
up to `max_depth` hops (default 2). The generator resolves them once and passes them in.

The order is fixed: nearest classes first, then source order. The same project always gives the
same prompt.

### 3. Truncate

```python
lines = [format_signatures(d) for d in dependencies[:max_dependencies]]
```

The farthest classes are dropped first, and a final comment says how many were left out. If the
direct dependencies already fill `max_dependencies`, no second-order class reaches the prompt.

### 4. Format Method Signatures

Each dependency is formatted as a skeleton:

```java
// {class_name}
package {package};

public {class_type} {parsed.name} {
    {visibility} {return_type} {method_name}({params});
    ...
}
```

## Design Choice: Signatures vs Full Code

**We send method signatures, NOT full dependency code.**

| Approach | Tokens | Pros | Cons |
|----------|--------|------|------|
| Full code | High | Complete context | Expensive, LLM may copy implementations |
| Signatures | Low | Cheap, forces understanding | Missing implementation details |

**Rationale**: For test generation, we only need API contracts (method signatures, return types) to mock correctly. Full implementations add noise and increase cost.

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

```python
from core import PromptBuilder, JavaFileRetriever, DependencyResolver

retriever = JavaFileRetriever("/path/to/project")
resolver = DependencyResolver(retriever)
builder = PromptBuilder(retriever, resolver)

code, context = builder.build_prompt("MyService.java", max_dependencies=5)
```

## Gotchas

- Dependencies are truncated when exceeding `max_dependencies`
- Types from outside the project are skipped and do not count towards `max_dependencies`
- Array and varargs types are not parsed yet, so methods using them are missing or incomplete
