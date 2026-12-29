"""Local-only entry points. Do not create business state during command parsing."""

import argparse
import json
import platform
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from novel.book import SERIAL_FORMS, STORY_UNIT

from .config import ConfigError, load_config


class _InvalidArguments(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse's default message can contain private file names or text.
        raise _InvalidArguments from None


def nonnegative_int(value: str) -> int:
    if not value.isascii() or not value.isdecimal():
        raise argparse.ArgumentTypeError("参数必须为非负整数")
    return int(value)


def positive_int(value: str) -> int:
    number = nonnegative_int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("篇幅必须为正整数")
    return number


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = _Parser(
        prog="novel", description="中文商业男频长篇网络小说自主创作系统", allow_abbrev=False
    )
    parser.add_argument("--base-config", type=Path, metavar="TOML", help="指定基础配置")
    parser.add_argument("--config", type=Path, metavar="TOML", help="指定运行空间的配置")
    parser.add_argument("--run-dir", type=Path, help="本空间 runs 下的运行目录")
    parser.add_argument("--budget-fen", type=nonnegative_int, help="本次预算上限（分），仅可下调")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="检查本地运行环境")
    submit = commands.add_parser(
        "submit", help="提交文本、DOCX 或文字版 PDF 创作委托", allow_abbrev=False
    )
    submit.add_argument("--request-id", required=True, help="请求号")
    submit.add_argument("--outline", required=True, type=Path, help="委托文件")
    submit.add_argument("--attachments", required=True, type=Path, help="附件清单")
    submit.add_argument("--output", required=True, type=Path, help="交付目录")
    submit.add_argument(
        "--target-chars", type=positive_int, help="预期全篇规模，供叙事取舍，不限实际字数"
    )
    submit.add_argument(
        "--form",
        choices=SERIAL_FORMS,
        help="选择创作形式，规模可另填。独立故事单元须在本次委托内收束",
    )
    submit.add_argument("--chapters", type=positive_int, help="必须遵守的总章数，约数请写进大纲")
    submit.add_argument("--no-volume-titles", action="store_true", help="不显示卷标题")
    submit.add_argument("--no-chapter-titles", action="store_true", help="不显示章标题")
    submit.add_argument(
        "--title-rules-stdin", action="store_true", help="从标准输入读取卷章题名规则 JSON"
    )
    submit.add_argument("--viewpoint", help="明确指定的叙述视角")
    for name, label in [("status", "查看进度"), ("resume", "恢复"), ("collect", "领取")]:
        command = commands.add_parser(name, help=label, allow_abbrev=False)
        command.add_argument("--book-id", required=True, help="书号")
    return parser.parse_args(argv)


def failure(code: str, message: str, status: int, **fields: object) -> int:
    print(
        json.dumps({"code": code, "message": message, **fields}, ensure_ascii=False),
        file=sys.stderr,
    )
    return status


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse(argv)
    except _InvalidArguments:
        return failure("invalid_arguments", "参数不符合要求，请查看对应命令的 --help", 2)
    try:
        config = load_config(
            args.config,
            base=args.base_config,
            run_dir=args.run_dir,
            budget_fen=args.budget_fen,
            # A standalone unit carries its target in the book, so a later serial
            # worker can open it with the unchanged runtime configuration.
            target_chars=args.target_chars
            if args.command == "submit" and args.form != STORY_UNIT
            else None,
            book_id=getattr(args, "book_id", None),
        )
    except ConfigError as exc:
        return failure(
            "invalid_config",
            "配置不可读或格式不符合要求",
            2,
            reason=exc.reason,
            correlation_id=exc.correlation_id,
        )
    try:
        import sqlite3

        package_version = version("novel-system")
    except (ImportError, PackageNotFoundError):
        return failure("missing_dependency", "缺少 SQLite 或项目包，请按锁复建", 3)
    if args.command != "doctor":
        return business(args, config)
    print(
        json.dumps(
            {
                "status": "ok",
                "version": package_version,
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "database": "sqlite",
                "roles": [],
                **config.startup_report(),
            },
            ensure_ascii=False,
        )
    )
    return 0


def _title_rules():
    from novel.book.intake.documents import InputError

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    try:
        rules = json.load(sys.stdin, object_pairs_hook=unique)
        if type(rules) is dict:
            return rules
    except (OSError, RecursionError, ValueError):
        pass
    raise InputError("invalid_title_rules")


def business(args, config):
    import sqlite3

    from novel.book.intake.documents import InputError
    from novel.core.material import MaterialError
    from novel.core.runtime import RuntimeViolation
    from novel.storage.commit import Conflict
    from novel.storage.sqlite import StorageError

    from . import intake

    try:
        if args.command == "submit":
            result = intake.submit(
                config,
                args.request_id,
                args.outline,
                args.attachments,
                args.output,
                target_chars=args.target_chars if args.form == STORY_UNIT else None,
                target_origin="submit" if args.target_chars is not None else "config",
                chapters=args.chapters,
                form=args.form,
                title_rules=_title_rules() if args.title_rules_stdin else None,
                presentation=dict(
                    volume_titles=not (args.no_volume_titles),
                    chapter_titles=not (args.no_chapter_titles),
                )
                if args.no_volume_titles or args.no_chapter_titles
                else None,
                viewpoint=args.viewpoint,
            )
        else:
            commands = {"status": intake.status, "resume": intake.resume, "collect": intake.collect}
            result = commands[args.command](config, args.book_id)
    except InputError as e:
        if e.code in ("invalid_extent", "invalid_presentation", "invalid_title_rules"):
            return failure(e.code, "请检查作品形式和卷章标题选项", 2)
        return failure(
            e.code, "委托待补，请核对所列文件、页码和附件清单", 2, index=e.index, page=e.page
        )
    except intake.IntakeError as e:
        code = str(e)
        reasons = {
            "changed_submission": "同一请求号的委托内容不同，请核对原始提交",
            "changed_configuration": "受理时的运行配置不同，已暂停恢复",
            "not_found": "未找到本主体可访问的书稿",
            "not_published": "尚无已发布的成稿",
            "restore_required": "受理记录不完整，请先核对备份",
            "replay_ports_required": "回放空间须通过受控回放入口运行",
        }
        return failure(code, reasons[code], 2 if code == "changed_submission" else 4)
    except (
        ConfigError,
        MaterialError,
        RuntimeViolation,
        Conflict,
        StorageError,
        OSError,
        sqlite3.Error,
    ):
        return failure(
            "intake_unavailable",
            "委托标识、工作区或本书记录未通过核验",
            4,
            correlation_id=config.correlation_id,
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0
