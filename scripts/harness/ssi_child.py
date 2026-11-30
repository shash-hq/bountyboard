"""Claim vs cancel with the row locks removed at SERIALIZABLE, with and without a write that runs
outside any serializable transaction in between. Started by scripts/ssi_autocommit.py in a stripped
copy of the tree; prints one JSON document on its last line.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402
from django.db import connections, transaction  # noqa: E402
from django.test.utils import (  # noqa: E402
    setup_databases,
    setup_test_environment,
    teardown_databases,
    teardown_test_environment,
)

from apps.bounties import invariants, services  # noqa: E402
from scripts.harness import matrix_child as matrix  # noqa: E402

VARIANTS = ("no_hide", "hide_in_autocommit", "hide_in_a_transaction")


def run_variant(variant):
    call_command("flush", interactive=False, verbosity=0)
    poster, late, moderator = matrix._user("poster"), matrix._user("late"), matrix._user("mod", is_superuser=True)
    bounty = services.create_bounty(poster, **matrix._fields())

    claim = matrix.Actor(lambda: services.create_claim(bounty.pk, late, "I can do this task."), retry=True,
                         pause_before_write=True)
    claim.start()
    if not claim.paused.wait(matrix.TIMEOUT):
        raise RuntimeError(f"the claim never reached a write: {claim.result}")

    def hide():
        try:
            if variant == "hide_in_autocommit":
                services.hide_bounty(bounty.pk, moderator)
            else:
                with transaction.atomic():
                    services.hide_bounty(bounty.pk, moderator)
        finally:
            connections.close_all()

    def cancel():
        return services.cancel_bounty(bounty.pk, poster)

    steps = ([] if variant == "no_hide" else [hide]) + [cancel]
    results = {}
    for step in steps:
        actor = matrix.Actor(step, retry=True)
        actor.start()
        actor.join(matrix.TIMEOUT)
        if actor.is_alive():
            raise RuntimeError(f"{variant}: {step.__name__} did not finish")
        results[step.__name__] = actor.result
    claim.resume.set()
    claim.join(matrix.TIMEOUT)
    if claim.is_alive():
        raise RuntimeError(f"{variant}: the claim did not finish")
    results["claim"] = claim.result
    return {"variant": variant, "actors": results, "violations": [str(v) for v in invariants.check()]}


def main():
    setup_test_environment()
    databases = setup_databases(verbosity=0, interactive=False)
    try:
        variants = [run_variant(v) for v in VARIANTS]
    finally:
        teardown_databases(databases, verbosity=0)
        teardown_test_environment()
    print(json.dumps({"variants": variants}))


if __name__ == "__main__":
    main()
