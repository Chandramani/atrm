"""Validate the authored inventory only. No agent execution or model connection."""

import argparse
import json

from ..cases import fingerprint
from .cases import PROTOCOL, cases, rubric
from .scoring import summarize


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    inventory = cases()
    report = summarize([])
    print(
        json.dumps(
            {
                "protocol": PROTOCOL,
                "task_set_artifact": fingerprint(inventory),
                "rubric_artifact": rubric()["artifact"],
                "development_cases": len(inventory),
                "scenario_groups": len({c["group_id"] for c in inventory}),
                "counts": report["counts"],
                "execution": "not_run",
                "semantic_review": "authored_pending_independent_review",
                "reserved_cases": "not_authored_or_claimed",
                "model_calls": 0,
                "promote": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
