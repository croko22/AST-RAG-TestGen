# AST-RAG TestGen

AI-powered Java unit test generation using AST-based context retrieval and RAG pipeline.

## Overview

AST-RAG TestGen generates JUnit 5 + Mockito tests through a 4-step pipeline:

- **Parsing**: Tree-sitter parses Java files, extracts package, imports, class/interface names, fields, method signatures
- **Extraction**: DependencyResolver finds and resolves dependency files in the Java project
- **RAG Retrieval**: Optional semantic retrieval for large codebases
- **LLM Generation**: Sends context to LLM via adapter pattern, receives generated test

### Status

This is a research prototype. In the June 2026 benchmark, the model returned a file in 98.0% of the runs, but only **23.6% of the saved tests compile** (196 of 829, six projects). Review and compile every generated test before using it.

- [Compile rate](docs/benchmarks/compile-rate/README.md) and how to reproduce it
- [Effectiveness](docs/benchmarks/effectiveness/README.md): pass rate, coverage and mutation score of the tests that compile
- [Project context that reaches the prompt](docs/benchmarks/context-coverage/README.md), a likely cause
- [Format fixes and missing context](docs/benchmarks/format-fixes-and-context/README.md): two fixes without a model raise the compile rate to 35.8%
- [Research plan 2027](docs/research/plan-2027.md) and the [roadmap issue](https://github.com/croko22/AST-RAG-TestGen/issues/20)

### Features

- **Multiple LLM Providers**: Anthropic, OpenAI, Google Gemini, NVIDIA, GLM, OpenRouter
- **MCP Server**: Editor/IDE integration via Model Context Protocol
- **Post-Processing**: Compilation validation, test execution, coverage analysis, quality scoring
- **Feedback Loop**: Optional retry on compile errors
- **Benchmark Mode**: Evaluate on real Java projects with metrics

1. **Parsing** (`core/parsing/`): Tree-sitter parses Java files, extracts package, imports, class/interface names, fields, method signatures
2. **Extraction** (`core/extraction/`): DependencyResolver finds and resolves dependency files in the Java project with depth limit
3. **Prompt Building** (`core/prompt_builder.py` or `llm/adapters/`): Assembles code + dependency context for LLM consumption
4. **LLM Generation** (`llm/client_new.py`): Sends prompt to LLM via adapter pattern, receives generated test

## Installation

### Prerequisites

- Python 3.11 or later
- pip or conda
- **Java 11+ JDK** — required for compilation validation and coverage analysis of generated tests. Verify with `javac -version`

### Installation Methods

#### Using pip (recommended)

```bash
# Install from source
pip install -e .

# For development (includes linting, testing tools)
pip install -e .[dev]
```

Use `pip install -e .[dev]` as the canonical local setup before running lint and type checks.

#### Using conda

```bash
conda env create -f environment.yml
conda activate ast-rag-testgen
```

### Configuration

Configure API keys in `.env`:

```bash
cp .env.template .env
# Edit .env with your API keys
```

### Required API Keys

At least one of the following LLM provider keys must be configured in `.env`:

| Provider | Environment Variable |
|----------|---------------------|
| Anthropic | `ANTHROPIC_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| GLM (Zhipu AI) | `GLM_API_KEY` |
| Gemini (Google) | `GEMINI_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |
| NVIDIA | `NVIDIA_API_KEY` |

### Optional Dependencies

**Rich Terminal Output** (Recommended for better UX):

The project includes `rich` for beautiful terminal output:
- Progress bars for benchmarks
- Formatted tables for results
- Syntax highlighting for generated code
- Color-coded success/error messages

Rich is automatically installed with the main package. If you prefer plain output, you can uninstall it:

```bash
pip uninstall rich
```

The application will automatically fall back to plain text output.

## Usage

### Modern CLI (Recommended)

AST-RAG TestGen now includes a modern CLI powered by Typer with auto-completion:

```bash
# Generate test for a Java file
python main.py generate <java_file> <java_project_path> [options]

# Run benchmarks
python main.py benchmark <manifest> [options]

# List available providers
python main.py providers

# Enable shell completion
python main.py --install-completion
```

#### Generate Command

```bash
# Basic usage
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/

# Use different provider
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --provider nvidia --model meta/llama-3.3-70b-instruct

# Custom output directory
python main.py generate service.java project/ --output ./my_tests

# Limit dependencies
python main.py generate service.java project/ --max-deps 5

# Print to stdout
python main.py generate service.java project/ --print
```

#### Benchmark Command

```bash
# Run benchmark with manifest
python main.py benchmark benchmark.yaml --output ./results

# Dry run: write the prompts and estimate calls and tokens, without calling a model
python main.py benchmark benchmark.yaml --dry-run
```

Set `matrix.contexts` in the manifest to `["none", "ast"]` to compare a plain prompt with the AST
context. See [context arms](docs/benchmarks/context-arms/README.md).

#### Providers Command

```bash
# List all available providers and their default models
python main.py providers
```

### Legacy CLI (Backward Compatible)

The legacy argparse-based CLI is still available for compatibility:

```bash
python main.py <java_file> <java_project_path> [options]
```

### Arguments

| Argument | Description |
|----------|-------------|
| `java_file` | Path to the Java file to generate tests for |
| `project_path` | Root path of the Java project (for dependency resolution) |

### Options

| Option | Default | Description |
|--------|---------|-------------|
| `--provider`, `-p` | `anthropic` | LLM provider: `anthropic`, `openai`, `glm`, `gemini`, `nvidia`, `openrouter` |
| `--model`, `-m` | `claude-3-5-sonnet-20241022` | LLM model to use |
| `--output`, `-o` | `./tests_generados` | Output directory for generated tests |
| `--max-deps`, `-d` | `10` | Maximum number of dependencies to include |
| `--print` | `false` | Print generated test to stdout |

### Quickstart

The repository includes a minimal Java project under `examples/` that works on a fresh clone — no additional setup required:

```bash
# Generate a test using the built-in example project (first run)
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/

# Print the generated test to stdout
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --print
```

### Examples

```bash
# Generate test for the example CalculatorService
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/

# Use OpenAI
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --provider openai --model gpt-4-turbo

# Use GLM (Zhipu AI)
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --provider glm --model glm-5-turbo

# Use Gemini
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --provider gemini --model gemini-2.0-flash-exp

# Use OpenRouter
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --provider openrouter --model anthropic/claude-3.5-sonnet

# Use NVIDIA
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --provider nvidia --model meta/llama-3.3-70b-instruct

# Custom output directory
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --output ./my_tests

# Limit dependencies
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --max-deps 5

# Print to stdout
python main.py generate examples/src/main/java/com/example/CalculatorService.java examples/ --print
```

## LLM Providers

| Provider | Default Model |
|----------|---------------|
| Anthropic | `claude-3-5-sonnet-20241022` |
| OpenAI | `gpt-4-turbo` |
| GLM (Zhipu AI) | `glm-5-turbo` |
| Gemini | `gemini-2.0-flash-exp` |
| NVIDIA | `meta/llama-3.3-70b-instruct` |
| OpenRouter | `anthropic/claude-3.5-sonnet` |

> **Note:** The previous NVIDIA default `meta/llama-3.1-405b-instruct` is deprecated and slow. The current default is `meta/llama-3.3-70b-instruct`.

## Project Structure

```
AST-RAG-TestGen/
├── cli/                      # Command-line interfaces
│   ├── modern.py            # Modern Typer-based CLI
│   ├── legacy.py            # Legacy argparse-based CLI
│   └── parser.py            # Argument parsing logic
├── core/                    # Core parsing and retrieval
│   ├── parsing/             # AST parsing layer
│   │   ├── models.py        # Data models (ParsedJavaClass, etc.)
│   │   └── parser.py        # Tree-sitter parser
│   ├── extraction/          # Dependency extraction
│   │   └── extractor.py     # Dependency resolver
│   ├── retriever.py         # Legacy retriever (deprecated)
│   └── prompt_builder.py    # Dynamic prompt assembly
├── llm/                     # LLM provider adapters
│   ├── adapters/            # Provider-specific adapters
│   │   ├── base.py          # Base adapter interface
│   │   ├── anthropic.py     # Anthropic adapter
│   │   ├── openai.py        # OpenAI adapter
│   │   ├── glm.py           # GLM (Zhipu AI) adapter
│   │   ├── gemini.py        # Gemini adapter
│   │   ├── nvidia.py        # NVIDIA adapter
│   │   └── openrouter.py    # OpenRouter adapter
│   ├── client.py            # Legacy client (deprecated)
│   └── client_new.py        # New client using adapters
├── orchestration/           # Pipeline orchestration
│   ├── generator.py         # Test generation orchestration
│   └── benchmark.py         # Benchmark orchestration
├── output/                  # Output handling
│   └── console.py           # Rich console wrapper
├── config/                  # Configuration management
│   └── settings.py          # Pydantic settings
├── examples/                # Minimal Java project for testing (committed to repo)
│   └── src/main/java/com/example/
│       ├── Calculator.java          # Basic arithmetic operations
│       ├── StringUtils.java        # String utility methods
│       └── CalculatorService.java   # Service combining Calculator + StringUtils
├── main.py                  # Main entry point (46 lines)
├── pyproject.toml           # Project configuration + dependencies
├── uv.lock                  # Locked dependency versions
├── environment.yml          # Conda environment (installs from pyproject.toml)
├── .env.template            # API key template
└── tests_generados/         # Output directory
```

## Development

### Running Tests

```bash
# Run all tests
pytest

# Run only benchmark tests
pytest tests/benchmark/
```

### Linting

```bash
python -m ruff check core llm main.py
python -m ruff format --check core llm main.py
```

### Type Checking

```bash
python -m mypy core llm main.py
```

### Coverage

```bash
pytest --cov=core --cov=llm --cov-report=html
```

## Documentation

Detailed architecture and design documentation is available in `docs/`:

- `docs/architecture/overview.md` - Complete pipeline overview
- `docs/architecture/parser-module.md` - Tree-sitter AST parsing
- `docs/architecture/retriever-module.md` - Dependency resolution
- `docs/architecture/prompt-builder.md` - Context assembly
- `docs/architecture/llm-client.md` - Multi-provider LLM interface
- `docs/decisions/` - Architecture decision records
- `docs/api-contracts/` - API contracts and data types
- `docs/benchmarks/` - Measured results and how to reproduce them
- `docs/research/plan-2027.md` - Research question, experiment design and phases

## Dependencies

Dependencies are declared in `pyproject.toml` (single source of truth) and
locked in `uv.lock` for reproducible runs. See `pyproject.toml` for the exact
version ranges.

### Runtime

- Python >= 3.11
- tree-sitter (>=0.27,<0.28)
- tree-sitter-java (>=0.23,<0.24)
- openai (>=3.76,<4)
- anthropic (>=2.25,<3)
- google-genai (>=3.12,<4)
- pydantic (>=2.14,<3)
- pydantic-settings (>=2.16,<3)
- python-dotenv (>=1.2,<2)
- pathspec (>=1.1,<2)
- rich (>=15,<16)
- typer (>=0.29,<1)

GLM (Zhipu AI) uses the `openai` SDK against Zhipu's OpenAI-compatible
endpoint — no vendor-specific SDK is needed. Optional extras: `[rag]`
(chromadb, sentence-transformers) and `[mcp]` (fastmcp).

### Development

- mypy (>=2.5,<3)
- ruff (>=0.17,<0.18)
- pytest (>=9.2,<10)
- pytest-cov (>=7.1,<8)
- pytest-mock (>=3.17,<4)
- pre-commit (>=4.7,<5)

## Known Limitations

### Generated Tests

- **Compile rate**: Most generated tests do not compile without changes. See [Status](#status).
- **Large classes**: With the default `--max-deps 10`, 76.5% of the project types a class uses reach the prompt. A limit of 30 sends 95.7%. See [context coverage](docs/benchmarks/context-coverage/README.md).

### Benchmark Mode

- **Coverage Parsing**: Coverage command output parsing supports Maven text output. JaCoCo XML support may require additional configuration.
- **Token/Cost Fields**: Provider token usage and cost estimates are not available from all SDKs and are recorded as nullable fields when unavailable.
- **Provider Variability**: LLM outputs may vary between runs even with fixed seeds due to provider-side non-determinism. Use multiple trials for statistically meaningful comparisons.
- **Sequential Default**: Default concurrency is 1 (sequential). Higher concurrency may cause rate limiting with some providers.

## Replication

For full replication instructions including benchmark dataset setup, see [docs/replication.md](docs/replication.md).

## License

MIT
