import re

NAME = re.compile(r"^[a-z0-9_]{3,16}$")


def valid(name: str) -> bool:
    """3 to 16 lowercase letters, digits or underscores, and nothing else."""
    return NAME.match(name) is not None
