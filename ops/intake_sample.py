"""One fixed synthetic commission. Explicit local release, then named serial stages only."""

import argparse
import json
import os
from hashlib import sha256

from novel.book import STORY_UNIT
from novel.bootstrap import intake
from novel.bootstrap.config import checked_path
from novel.bootstrap.flash import require
from novel.bootstrap.flash_session import BudgetNotice
from novel.bootstrap.material import book_store
from novel.gateway.dispatch import DispatchError
from novel.planning.book import materials
from novel.workflow import graph

from . import story_serial
from .deepseek import session
from .flash_receipts import readonly

REQUEST = "SWORD_OPENING_V1"
OUTLINE = """从岑澈出征前夜写起。妹妹岑遥这三年一直替师父保管一柄寒铁剑。临行那天，她将剑赠给哥哥。
次年春天，驿使周平告诉岑遥，岑澈已在巫峡战死。岑遥信了，给哥哥立了衣冠冢。
其实岑澈还活着。他奉命潜入敌营，直到秋天岑遥在山口遇伏，他才冒险露面，拔出那柄寒铁剑救下妹妹。兄妹重逢后如何脱险，由你来写。
"""
SPEC = dict(form=STORY_UNIT, target_chars=12000, viewpoint="第三人称限知，跟随岑遥")


def _submit(cfg, runtime):
    root = checked_path(cfg.workspace.parent, cfg.run_dir / REQUEST)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in (("大纲.txt", OUTLINE.encode()), ("清单.json", b"[]")):
        path = checked_path(cfg.workspace.parent, root / name, file=True)
        if not path.exists():
            with path.open("xb") as f:
                f.write(data)
        require(path.read_bytes() == data, "changed_sample")
    return intake.submit(
        cfg, REQUEST, root / "大纲.txt", root / "清单.json", root / "成稿", runtime=runtime, **SPEC
    )["book_id"]


def _sample(cfg, catalog, *, preview=False):
    row = catalog.read(
        lambda c: c.execute(
            "SELECT book_id,input_sha256 FROM confirmations WHERE subject=? AND request_id=?",
            (cfg.subject, REQUEST),
        ).fetchone()
    )
    require(row, "sample_not_submitted")
    book, pin = row
    with readonly(cfg.book_dir(book) / "book.sqlite3", cfg.subject, book) as db:
        c = db.connection
        row = c.execute(
            "SELECT manifest FROM submissions WHERE book_id=? AND request_id=?", (book, REQUEST)
        ).fetchone()
        require(row and sha256(row[0]).hexdigest() == pin, "changed_sample")
        meta = json.loads(row[0])
        require(
            len(meta["files"]) == 1
            and meta["files"][0]["original_sha256"] == sha256(OUTLINE.encode()).hexdigest()
            and all(meta.get(k) == v for k, v in SPEC.items()),
            "changed_sample",
        )
        if preview:
            head = graph.head(c, book)
            require(head.memory and not head.plan, "D06_required")
            inputs = materials.read(c, book, book_store(cfg, book))
            blocks = tuple(materials.blocks(inputs, dict(mode="main"), ()))
            return dict(
                book=book,
                stage="P01_preview",
                basis=inputs.basis,
                records=len(inputs.records),
                blocks=len(blocks),
            )
    return book, pin


def _register(permit, meter):
    cfg = permit.config
    submitted = _submit(cfg, meter.ledger.runtime)
    book, pin = _sample(cfg, meter.ledger.db)
    require(cfg.space == "live" and submitted == book, "wrong_sample")
    path = cfg.book_dir(book) / "commission.toml"
    fields = dict(book=book, subject=cfg.subject, manifest=pin, permit=permit.proof)
    if not path.exists():
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            for k, v in dict(fields, scope="synthetic").items():
                print(k, "=", json.dumps(v, ensure_ascii=False), file=f)
    story_serial._check_release(path, "synthetic", **fields)
    return dict(book=book, stage="D01", scope="synthetic")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--release", choices=["synthetic"])
    mode.add_argument("--through", choices=["I01", "I02", "D06", "P01"])
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    if args.send and args.through in (None, "P01"):
        parser.error("登记与 P01 预览不允许发送")
    with session() as (permit, meter):
        cfg = permit.config
        try:
            if args.release:
                result = _register(permit, meter)
            elif args.through == "P01":
                result = _sample(cfg, meter.ledger.db, preview=True)
            else:
                book, _ = _sample(cfg, meter.ledger.db)
                result = story_serial.run(
                    cfg,
                    meter,
                    permit=permit,
                    book_id=book,
                    release="synthetic",
                    through=args.through,
                    send=args.send,
                )
            print(json.dumps(result))
        except DispatchError as exc:
            print(json.dumps(dict(error=str(exc), diagnostic=exc.diagnostic)))
            raise SystemExit(1) from None
        finally:
            print(json.dumps(BudgetNotice.current(permit.window).totals(meter.ledger)))


if __name__ == "__main__":
    main()
