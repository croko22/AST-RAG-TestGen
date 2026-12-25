"""Turn a model reply into the source of a Java test file."""

from __future__ import annotations

import re

# A fence closes at the start of a line, at the end of one, or at the end of the reply.
_FENCED_BLOCK = re.compile(
    r"^[ \t]*```(?:java\b)?(.*?)(?:^[ \t]*```|```[ \t]*$|\Z)",
    re.DOTALL | re.MULTILINE | re.IGNORECASE,
)
_TYPE_DECLARATION = re.compile(r"\b(?:class|interface|enum|record)\s+\w+[^;{}]*\{")
_PACKAGE_DECLARATION = re.compile(r"^[ \t]*package\s+[\w.]+\s*;", re.MULTILINE)


class GenerationError(RuntimeError):
    """The model answered, but not with a Java class."""


def extract_java_code(reply: str | None) -> str:
    """Return the Java class in a reply, without fences or surrounding text.

    With several fenced blocks, the first one containing tests is used, then the
    first one containing any Java type. A block that is never closed runs to the
    end of the reply.

    Raises:
        GenerationError: If the reply contains no Java type.
    """
    text = (reply or "").strip()
    fenced = [match.group(1).strip() for match in _FENCED_BLOCK.finditer(text)]
    # Unfenced code can still be followed by a stray fence.
    unfenced = re.split(r"```", text, maxsplit=1)[0].strip()

    candidates = [code for code in (*fenced, unfenced) if _TYPE_DECLARATION.search(code)]
    if not candidates:
        raise GenerationError("The model reply contains no Java class")
    return next((code for code in candidates if "@Test" in code), candidates[0])


def ensure_package(code: str, package: str | None) -> str:
    """Declare ``package`` when the code declares none.

    A test outside the package of its class cannot reach package-private members.
    """
    if not package or _PACKAGE_DECLARATION.search(code):
        return code
    return f"package {package};\n\n{code}"
