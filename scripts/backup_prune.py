"""Read release tags on stdin, one per line; print the backup tags beyond the newest KEEP."""
import re
import sys

TAG, KEEP = re.compile(r"backup-\d{8}T\d{6}Z"), 14


def to_delete(tags, keep=KEEP):
    """Backup tags carry their UTC time, so name order is age order. Other tags are left alone."""
    backups = sorted((t for t in tags if TAG.fullmatch(t)), reverse=True)
    return backups[keep:]


if __name__ == "__main__":
    print("\n".join(to_delete([line.strip() for line in sys.stdin if line.strip()])))
