#!/usr/bin/env python3

import argparse
from pathlib import Path
import sys


HEADER = b"op_id\tnode_id\tnode_kind\trules\tmember_role\twrite_state_id"
OWNED_KINDS = {b"effect", b"expression", b"indivisible"}
OWNERLESS_KINDS = {b"unscheduled", b"nba"}


def read_ownership_rows(stream):
    """Yield ownership rows in strictly ascending graph operation ID order."""
    if stream.readline().rstrip(b"\r\n") != HEADER:
        raise ValueError(f"{stream.name}: invalid semantic ownership header")
    previous_id = 0
    for line_number, line in enumerate(stream, 2):
        try:
            op, node, kind, rules, role, state = line.rstrip(b"\r\n").split(b"\t")
            op_id, node_id, state_id = int(op), int(node), int(state)
        except ValueError as error:
            raise ValueError(f"{stream.name}:{line_number}: invalid ownership row") from error
        if op_id <= previous_id:
            raise ValueError(f"{stream.name}:{line_number}: operation IDs must be positive and strictly increasing")
        if not ((node_id > 0 and kind in OWNED_KINDS) or (node_id == 0 and kind in OWNERLESS_KINDS)):
            raise ValueError(f"{stream.name}:{line_number}: invalid node ID or kind")
        if state_id < 0:
            raise ValueError(f"{stream.name}:{line_number}: invalid write state ID")
        previous_id = op_id
        yield op_id, node_id, kind, rules, role, state_id


def compare_ownership(left_rows, right_rows, example_limit):
    """Merge by operation ID and compare the owner ID and node kind."""
    left = (row[:3] for row in left_rows)
    right = (row[:3] for row in right_rows)
    before, after = next(left, None), next(right, None)
    compared = mismatches = 0
    examples = []
    while before is not None or after is not None:
        compared += 1
        if before == after:
            before, after = next(left, None), next(right, None)
            continue
        if after is None or (before is not None and before[0] < after[0]):
            example = (before[0], before[1:], None)
            before = next(left, None)
        elif before is None or after[0] < before[0]:
            example = (after[0], None, after[1:])
            after = next(right, None)
        else:
            example = (before[0], before[1:], after[1:])
            before, after = next(left, None), next(right, None)
        mismatches += 1
        if len(examples) < example_limit:
            examples.append(example)
    return compared, mismatches, examples


def format_owner(owner):
    if owner is None:
        return "-\tmissing"
    node, kind = owner
    return f"{node}\t{kind.decode('ascii')}"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare two GRHSIM first-layer semantic ownership sidecars.")
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    parser.add_argument("--examples", type=int, default=5, help="maximum number of differing operations to print")
    args = parser.parse_args(argv)
    if args.examples < 0:
        parser.error("--examples must be nonnegative")
    try:
        with args.left.open("rb") as left, args.right.open("rb") as right:
            compared, mismatches, examples = compare_ownership(
                read_ownership_rows(left), read_ownership_rows(right), args.examples,
            )
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    print(f"compared_operations={compared}")
    print(f"mismatching_operations={mismatches}")
    if examples:
        print("op_id\tleft_node_id\tleft_node_kind\tright_node_id\tright_node_kind")
        for op_id, before, after in examples:
            print(f"{op_id}\t{format_owner(before)}\t{format_owner(after)}")
    return int(mismatches != 0)


if __name__ == "__main__":
    raise SystemExit(main())
