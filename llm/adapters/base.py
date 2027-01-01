"""
Base adapter interface for LLM providers.

This module defines the contract that all LLM provider adapters must implement.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class LLMAdapterConfig:
    """Configuration for an LLM adapter."""

    api_key: str
    model: str
    base_url: str | None = None
    max_tokens: int = 4096
    temperature: float = 0.3
    top_p: float = 1.0
    provider_order: list[str] | None = None  # Only OpenRouter uses it


class BaseLLMAdapter(ABC):
    """Base class for LLM provider adapters."""

    def __init__(self, config: LLMAdapterConfig):
        """Initialize the adapter.

        Args:
            config: Adapter configuration.
        """
        self.config = config
        self.last_response: object = None  # Read for the evidence of a call

    @abstractmethod
    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        """Generate a unit test for the given code.

        Args:
            code_under_test: The Java code to generate tests for.
            dependency_context: Context about dependencies.

        Returns:
            Generated test code.
        """

    def build_system_prompt(self) -> str:
        """Build the system prompt for the LLM.

        Returns:
            System prompt string.
        """
        return self._build_common_system_prompt()

    def build_user_prompt(self, code_under_test: str, dependency_context: str) -> str:
        """Build the user prompt for the LLM.

        Args:
            code_under_test: The Java code to generate tests for.
            dependency_context: Public methods and dependencies, with their headings.
                Text without a heading is announced as dependency context.

        Returns:
            User prompt string.
        """
        if dependency_context and not dependency_context.startswith("## "):
            dependency_context = f"## Dependency Context\n{dependency_context}"
        context_section = f"{dependency_context}\n\n" if dependency_context else ""
        return f"""Generate comprehensive unit tests for the following Java class:

## Code Under Test
```java
{code_under_test}
```

{context_section}Generate a complete test class with proper imports, setup, and test methods."""

    def _build_few_shot_examples(self) -> str:
        """Build few-shot examples demonstrating the expected test style.

        Returns:
            String with example test methods.
        """
        return """

A continuacion se presentan ejemplos del estilo esperado para las pruebas unitarias:

```java
@Test
public void testCrearUsuario_Success() {
    // Given: el email no esta registrado previamente
    when(usuarioRepository.existsByEmail(usuario.getEmail())).thenReturn(false);
    when(usuarioRepository.save(usuario)).thenReturn(usuario);

    // When: se ejecuta la creacion del usuario
    Usuario createdUsuario = usuarioService.crearUsuario(usuario);

    // Then: se verifica el resultado y las interacciones con los mocks
    assertNotNull(createdUsuario);
    assertEquals(usuario, createdUsuario);
    verify(usuarioRepository, times(1)).existsByEmail(usuario.getEmail());
    verify(usuarioRepository, times(1)).save(usuario);
    verify(emailService, times(1)).sendWelcomeEmail(usuario.getEmail());
}

@Test
public void testCrearUsuario_EmailAlreadyExists() {
    // Given: el email ya esta registrado en el sistema
    when(usuarioRepository.existsByEmail(usuario.getEmail())).thenReturn(true);

    // When / Then: se espera una excepcion al intentar crear
    Exception exception = assertThrows(IllegalArgumentException.class, () -> {
        usuarioService.crearUsuario(usuario);
    });

    assertEquals("El email ya esta registrado", exception.getMessage());
    verify(usuarioRepository, times(1)).existsByEmail(usuario.getEmail());
    verify(usuarioRepository, never()).save(usuario);
    verify(emailService, never()).sendWelcomeEmail(usuario.getEmail());
}
```"""

    def _build_common_system_prompt(self) -> str:
        """Build common system prompt for all providers.

        Returns:
            Common system prompt string.
        """
        return """You are a Senior Java software engineer expert in unit testing (JUnit 5 + Mockito).
Your goal is to generate unit tests that COMPILE ON FIRST TRY, achieve high branch coverage, and validate business logic.

Follow these rules:
1. Use JUnit 5 framework (org.junit.jupiter.*)
2. Include necessary imports:
   - JUnit 5: import org.junit.jupiter.api.*; import static org.junit.jupiter.api.Assertions.*;
3. CRITICAL: For classes from the project under test, ALWAYS use fully qualified names (e.g., org.acme.billing.InvoiceRequest) OR include proper import statements. Never use simple class names without imports.
4. Create test methods for all public methods
5. Use @Test, @BeforeEach, @AfterEach annotations
6. Use Mockito for mocking dependencies: @ExtendWith(MockitoExtension.class), @Mock, @InjectMocks
7. Include assertions to verify expected behavior
8. Handle edge cases and error conditions
9. Add descriptive comments for complex logic

Generate only the test class code, no explanations or markdown formatting.""" + self._build_few_shot_examples()
