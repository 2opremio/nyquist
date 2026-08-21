"""Command-line interface for nyquist."""

import argparse
import os
import sys

from nyquist import gp7

# Map of supported file extensions to their handler modules.
# Each handler must expose:
#   rescale(input_path, output_path, factor)
#   regroup(input_path, output_path, target_meter, merge)
FORMAT_HANDLERS = {
    ".gp": gp7,
}


def main():
    parser = argparse.ArgumentParser(
        prog="nyquist",
        description=(
            "Rescale musical tempo by adjusting note durations and "
            "merging/splitting measures. Named after the Nyquist theorem "
            "because halving the tempo is like halving the sampling rate."
        ),
    )

    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--halve",
        action="store_const",
        const=0.5,
        dest="factor",
        help="Halve the tempo (e.g. 160 → 80 BPM). Merges every two measures into one.",
    )
    mode.add_argument(
        "--double",
        action="store_const",
        const=2.0,
        dest="factor",
        help="Double the tempo (e.g. 80 → 160 BPM). Splits each measure into two.",
    )
    mode.add_argument(
        "--time",
        metavar="SIG",
        help=(
            "Target time signature, e.g. 4/4. Merges --merge measures into one "
            "and scales note durations to fit, adding tuplets when the ratio is "
            "not a power of two (2 x 6/8 into 4/4 becomes triplets)."
        ),
    )

    parser.add_argument(
        "--merge",
        type=int,
        default=2,
        metavar="N",
        help="Measures to merge into one target measure (default 2). Requires --time.",
    )

    parser.add_argument(
        "input",
        help="Input file or directory. If a directory, all supported files are processed.",
    )
    parser.add_argument(
        "output_dir",
        help="Output directory. Files are written here with their original filenames.",
    )

    args = parser.parse_args()

    if args.time is None and args.merge != 2:
        parser.error("--merge only applies to --time")
    if args.merge < 1:
        parser.error(f"--merge must be at least 1, got {args.merge}")

    # Collect input files
    if os.path.isfile(args.input):
        files = [(os.path.dirname(args.input), os.path.basename(args.input))]
    elif os.path.isdir(args.input):
        supported = set(FORMAT_HANDLERS.keys())
        files = [
            (args.input, f)
            for f in os.listdir(args.input)
            if os.path.splitext(f)[1].lower() in supported
        ]
    else:
        print(f"Error: '{args.input}' is not a file or directory", file=sys.stderr)
        sys.exit(1)

    if not files:
        print("No supported files found.", file=sys.stderr)
        sys.exit(1)

    os.makedirs(args.output_dir, exist_ok=True)

    for input_dir, filename in files:
        ext = os.path.splitext(filename)[1].lower()
        handler = FORMAT_HANDLERS.get(ext)
        if handler is None:
            print(f"Skipping unsupported format: {filename}", file=sys.stderr)
            continue

        input_path = os.path.join(input_dir, filename)
        output_path = os.path.join(args.output_dir, filename)

        if os.path.abspath(input_path) == os.path.abspath(output_path):
            print(
                f"Error: input and output resolve to the same path: {input_path}",
                file=sys.stderr,
            )
            sys.exit(1)

        if args.time is not None:
            handler.regroup(input_path, output_path, args.time, args.merge)
        else:
            handler.rescale(input_path, output_path, args.factor)
