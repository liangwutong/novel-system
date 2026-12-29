"""Read-only editorial check. Export edits need separate explicit review."""

import argparse
import json
import sys

from .author import verify


def main():
    parser = argparse.ArgumentParser(prog="python -m ops.prompts")
    parser.add_argument("command", choices=["check"])
    parser.parse_args()
    try:
        report = verify()
    except (OSError, ValueError, KeyError, TypeError):
        print("提示词资源或岗位配置校验失败。", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
