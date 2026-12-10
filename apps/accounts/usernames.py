"""What a NEW username may be. Accounts made before the rule keep theirs and work as before."""
import re

USERNAME = re.compile(r"[a-z0-9_]{3,30}")
RULE = "3 to 30 characters: lowercase letters, numbers and underscores."


def follows_the_rule(username: str) -> bool:
    # fullmatch: "$" would let a trailing newline through
    return USERNAME.fullmatch(username) is not None
