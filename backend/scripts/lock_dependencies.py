"""Freeze the runtime/development dependency closures, without firmware tooling.

Run in the backend environment after installing requirements-dev.txt.
"""
from importlib.metadata import distribution
from pathlib import Path
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

root = Path(__file__).resolve().parents[1]


def closure(specs):
    found, visited, pending = {}, set(), [Requirement(value) for value in specs]
    while pending:
        requirement = pending.pop()
        key = canonicalize_name(requirement.name)
        extra_set = tuple(sorted(requirement.extras))
        if (key, extra_set) in visited:
            continue
        visited.add((key, extra_set))
        package = distribution(requirement.name)
        found[key] = f"{package.metadata['Name']}=={package.version}"
        for value in package.requires or []:
            dependency = Requirement(value)
            if dependency.marker is None or any(dependency.marker.evaluate({"extra": extra}) for extra in ["", *requirement.extras]):
                pending.append(dependency)
    return [found[key] for key in sorted(found)]


runtime = [line.strip() for line in (root / "requirements.txt").read_text().splitlines() if line.strip() and not line.startswith("#")]
for filename, specs in [("requirements.lock.txt", runtime), ("requirements-dev.lock.txt", [*runtime, "httpx2", "packaging"])]:
    (root / filename).write_text("# Resolved on Python 3.14; regenerate with scripts/lock_dependencies.py.\n" + "\n".join(closure(specs)) + "\n")
