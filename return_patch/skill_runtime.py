import hashlib
import runpy
from pathlib import Path
from typing import Any, Callable

import yaml


SKILLS_DIR = Path(__file__).resolve().parent / "skills"
SKILL_NAMES = frozenset({"curriculum-diff", "return-patch"})


def load_skill(name: str) -> tuple[Callable[..., Any], str]:
    if name not in SKILL_NAMES:
        raise ValueError("Unknown Skill")
    directory = SKILLS_DIR / name
    manifest = (directory / "SKILL.md").read_text(encoding="utf-8")
    parts = manifest.split("---", 2)
    if len(parts) != 3 or parts[0].strip() or not parts[2].strip():
        raise ValueError("A Skill needs frontmatter and instructions")
    metadata = yaml.safe_load(parts[1])
    if metadata["name"] != name or not metadata["description"]:
        raise ValueError("Invalid Skill identity")

    settings = metadata["metadata"]
    policy_path = (directory / settings["policy"]).resolve()
    entrypoint = (directory / settings["entrypoint"]).resolve()
    if not all(path.is_relative_to(directory) for path in (policy_path, entrypoint)):
        raise ValueError("Skill files must belong to the Skill package")

    rules = policy_path.read_text(encoding="utf-8")
    policy = yaml.safe_load(rules)
    if not isinstance(policy, dict):
        raise ValueError("A Skill needs a mapping of policy settings")
    run = runpy.run_path(str(entrypoint))["run"]
    revision = hashlib.sha256((manifest + rules).encode()).hexdigest()[:10]

    def invoke(*args):
        return run(*args, policy=policy)

    return invoke, f"v{settings['version']} · {revision} · Python 정책"
