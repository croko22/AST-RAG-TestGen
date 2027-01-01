"""Choose the placebo of the context experiment: unrelated project types of equal length.

If tests improve as much with these types as with the real dependencies, the gain comes
from a longer prompt or from the style of the project, and not from relevant content.
"""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Iterable, Sequence

from core.parsing.models import ParsedJavaClass
from core.parsing.outline import format_declarations

# Draw among the candidates whose length is this close to the real dependency.
TOLERANCE = 0.1

# Rendering parses the source again, and every class of a project compares the whole project.
_LENGTHS: dict[tuple[str, str], int] = {}


def _length(parsed: ParsedJavaClass) -> int:
    key = (parsed.name, parsed.content)
    if key not in _LENGTHS:
        _LENGTHS[key] = len(format_declarations(parsed))
    return _LENGTHS[key]


def choose_unrelated(
    parsed_class: ParsedJavaClass,
    dependencies: Sequence[ParsedJavaClass],
    project: Iterable[ParsedJavaClass],
    *,
    limit: int,
    seed: int,
) -> list[ParsedJavaClass]:
    """Replace each dependency that the prompt would show by an unrelated type.

    A type is unrelated when it is not a dependency, the class under test does not name
    it, and it does not name the class under test. Each replacement is drawn among the
    unused types within ``TOLERANCE`` of the length still to fill, or is the closest one.
    The dependencies over ``limit`` stay at the end, so both arms hide the same number.

    The draw depends only on the class and the seed.

    Raises:
        ValueError: If the project has fewer unrelated types than the prompt needs.
    """
    shown = list(dependencies[:limit])
    related = {dependency.name for dependency in dependencies} | {parsed_class.name}
    related |= set(re.findall(r"\b[A-Z]\w*", parsed_class.content))
    mentions = re.compile(rf"\b{re.escape(parsed_class.name)}\b")
    pool = {
        candidate.name: (candidate, _length(candidate))
        for candidate in sorted(project, key=lambda c: (c.package or "", c.name))
        if candidate.name not in related and not mentions.search(candidate.content)
    }
    if len(pool) < len(shown):
        raise ValueError(
            f"{parsed_class.name} needs {len(shown)} unrelated types and the project has {len(pool)}"
        )

    key = f"{parsed_class.package}.{parsed_class.name}:{seed}"
    rng = random.Random(hashlib.sha256(key.encode("utf-8")).digest())
    chosen, missing = [], 0
    for dependency in shown:
        # Carry the difference, so that short and long replacements cancel out.
        target = _length(dependency) + missing
        distance = {name: abs(length - target) for name, (_, length) in pool.items()}
        near = [name for name, gap in distance.items() if gap <= TOLERANCE * target]
        name = rng.choice(near) if near else min(distance, key=lambda n: (distance[n], n))
        replacement, length = pool.pop(name)
        chosen.append(replacement)
        missing = target - length
    return chosen + list(dependencies[limit:])
