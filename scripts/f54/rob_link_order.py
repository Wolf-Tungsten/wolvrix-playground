"""Write standalone ROB linker response files for original and seeded orders."""

import argparse
from pathlib import Path
import random
import shlex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("orders", nargs="+", choices=("original", "shuffle-43", "shuffle-44"))
    args = parser.parse_args()
    if args.root.name == "empty":
        objects = []
    else:
        objects = (args.root / "objects.rsp").read_text().splitlines()
        if not objects or len(set(objects)) != len(objects) or any(
                not Path(obj).is_absolute() or not Path(obj).is_file() for obj in objects):
            raise ValueError(f"{args.root}: invalid model object list")
    for order in args.orders:
        entries = objects.copy()
        if order != "original":
            random.Random(int(order.removeprefix("shuffle-"))).shuffle(entries)
        output = args.root / "bin" / order
        output.mkdir(parents=True, exist_ok=True)
        (output / "objects.rsp").write_text("".join(shlex.quote(obj) + "\n" for obj in entries))


if __name__ == "__main__":
    main()
