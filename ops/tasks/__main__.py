"""Local resource and disk checks. Run from the project root."""

import argparse
import json
import sys


def _gb(value):
    from decimal import Decimal
    from re import fullmatch

    if not fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9})?", value):
        raise argparse.ArgumentTypeError("请填写非负十进制 GB，最多九位小数")
    from .resources import GB

    return int(Decimal(value) * GB)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m ops.tasks")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", allow_abbrev=False, help="只读核对本地资源和磁盘余量")
    check.add_argument("--site", action="store_true", help="先只读核对项目内作品测试服务")
    check.add_argument("--encoder", action="store_true", help="核对本地编码器并禁网实算")
    check.add_argument("--reranker", action="store_true", help="核对本地重排算法并禁网实算")
    check.add_argument("--deepseek", action="store_true", help="只读查看双模型接入条件，不发请求")
    check.add_argument(
        "--machine", action="store_true", help="核本机运行条件，不代替实际负载和恢复"
    )
    check.add_argument(
        "--retain-gb", type=_gb, metavar="GB", help="大型任务长期新增占用，配合 --peak-gb"
    )
    check.add_argument(
        "--peak-gb", type=_gb, metavar="GB", help="除长期新增占用外的临时峰值，配合 --retain-gb"
    )
    check.add_argument(
        "--guest-retain-gb",
        type=_gb,
        metavar="GB",
        help="--site 虚机长期新增量，配合 --guest-peak-gb",
    )
    check.add_argument(
        "--guest-peak-gb",
        type=_gb,
        metavar="GB",
        help="--site 虚机额外临时峰值，配合 --guest-retain-gb",
    )
    check.add_argument("--study", action="store_true", help="只读核验首批长篇和获准原段")
    check.add_argument("--full", action="store_true", help="输出资源明细")
    args = parser.parse_args(argv)
    try:
        from ops.site import probe_port

        from .resources import (
            deepseek_port,
            disk_preflight,
            encoder_port,
            machine_port,
            probe,
            rank_port,
        )

        disk = disk_preflight(
            retain_bytes=args.retain_gb,
            peak_bytes=args.peak_gb,
            site=args.site,
            guest_retain_bytes=args.guest_retain_gb,
            guest_peak_bytes=args.guest_peak_gb,
        )
        ports = {"服": probe_port.site_port()} if args.site else {}
        if args.study:
            from .resources import study_port

            ports.update({"摘": study_port, "双": study_port})
        if args.deepseek:
            ports.update(dict.fromkeys("专快", deepseek_port))
        if args.machine:
            ports["机"] = machine_port
        if args.encoder:
            ports["向"] = encoder_port
        if args.reranker:
            ports["排"] = rank_port
        rows = probe(ports=ports)
        data = {
            "disk": disk,
            "resources": rows if args.full else {k: v["ready"] for k, v in rows.items()},
        }
        print(json.dumps(data, ensure_ascii=False, indent=2))
        if "large_task" in disk and not disk["large_task"]["fits"]:
            return 3
    except (ValueError, OSError, KeyError, TypeError, SyntaxError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
