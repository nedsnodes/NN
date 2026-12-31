"""Report on the words of a text file.

Usage: python -m experiments.practice.word_report FILE
Prints one JSON object with words (how many) and longest (the longest word, the first one if several are as long).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def build_report(text: str) -> dict:
    words = text.split()
    return {"words": len(words), "longest": max(words, key=len, default="")}


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="word_report", description="Report on the words of a text file.")
    parser.add_argument("file", type=Path)
    options = parser.parse_args(arguments)
    print(json.dumps(build_report(options.file.read_text(encoding="utf-8"))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
