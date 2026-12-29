"""D01. Real DOCX, paragraph-addressable commission and recovery without guessing text."""

import hashlib
import json
import sqlite3

import pytest
from docx import Document

from novel.bootstrap import intake
from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.core.material import Domain, Source
from novel.storage.sqlite.sources import load
from tests.test_intake import local as local

pytestmark = pytest.mark.offline


def word(path):
    doc = Document()
    doc.add_heading("渡口", level=1)
    doc.add_paragraph("天色暗了。  船未到！")
    table = doc.add_table(rows=3, cols=2)
    for row, data in zip(
        table.rows,
        (("人名", "限制"), ("沈禾", "不得开箱。\n不得登岸。"), ("", "可询问。")),
        strict=True,
    ):
        for cell, text in zip(row.cells, data, strict=True):
            if text:  # An explicit empty run would add a paragraph to the merged subject.
                cell.text = text
    table.cell(1, 0).merge(table.cell(2, 0))
    doc.add_paragraph("仍在岸上。")
    doc.save(path)


def test_case_D01_word_table_links_frozen_positions_and_exact_receipt(local):
    cfg, outline, listing, export = local
    sheet = listing.parent / "人物.docx"
    word(sheet)
    listing.write_text('["人物.docx"]')

    def send():
        return intake.submit(cfg, "R1", outline, listing, export, viewpoint="限知")

    result = send()
    assert send() == result
    book = result["book_id"]
    from novel.book.intake import analysis, paragraphs
    from novel.prompts import RoundKey, load_registry

    with book_database(cfg, book) as db:

        def verify(c):
            assert c.execute("SELECT count(*) FROM receipts").fetchone()[0] == 1
            assert [tuple(row) for row in c.execute("SELECT state FROM tasks")] == [("ready",)]
            meta = json.loads(c.execute("SELECT manifest FROM submissions").fetchone()[0])
            assert [x["name"] for x in meta["files"]] == [outline.name, "人物.docx"]
            assert (
                meta["chapters"] is None
                and meta["viewpoint"] == "限知"
                and meta["scope"] == "local"
            )
            rule = analysis(c, book)
            assert rule.template == load_registry().resolve(RoundKey("I01")).digest
            assert rule.route.model == "deepseek-flash" and rule.budget_fen == cfg.budget_fen
            version = load(c, book_store(cfg, book), Source(Domain.COMMISSION, book, 2, 1))
            units = paragraphs(c, version)
            assert version.original.sha256 == hashlib.sha256(sheet.read_bytes()).hexdigest()
            assert version.original.sha256 != version.text.sha256
            assert len(units) == len(version.paragraphs) == 9
            assert units[0].kind == "heading" and units[-1].kind == "paragraph"
            assert [version.cite((s,)).quote for s in units[1].sentences] == [
                "天色暗了。",
                "  船未到！",
            ]
            assert version.locate(7, "不得登岸").unique().spans[0].end == 4
            assert units[5].headers == units[6].headers == units[7].headers == (4,)
            assert units[5].subjects == units[6].subjects == units[7].subjects == (5,)
            assert "cell:1:2:2:" in version.paragraphs[6].location
            assert units[5].item == units[6].item and units[6].item != units[7].item

        db.read(verify)
        for statement in (
            "UPDATE intake_units SET headers='[]'",
            "DELETE FROM intake_analysis",
            "INSERT OR REPLACE INTO intake_units SELECT * FROM intake_units",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable_"):
                db.write(lambda c, sql=statement: c.execute(sql).rowcount)
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        intake.submit(cfg, "R1", outline, listing, export, viewpoint="全知")
    outline.write_text("第一段\r\n航线保留。")
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        send()


def test_case_D01_damaged_attachment_retains_good_files_and_rejects_substitution(local):
    from novel.book.intake.documents import InputError

    cfg, outline, listing, export = local
    damaged = listing.parent / "角色.docx"
    damaged.write_bytes(b"PK truncated")
    listing.write_text('["角色.docx","设定.txt"]')

    def send():
        return intake.submit(cfg, "缺件", outline, listing, export, chapters=16)

    with pytest.raises(InputError) as err:
        send()
    assert err.value.index == 2 and not cfg.catalog_db.exists()
    original = outline.read_bytes()
    outline.write_text("已有大纲不能被替换。")
    word(damaged)
    with pytest.raises(InputError, match="changed_submission"):
        send()
    outline.unlink()
    (listing.parent / "设定.txt").unlink()
    accepted = send()
    book = accepted["book_id"]
    with book_database(cfg, book) as db:
        assert db.read(lambda c: c.execute("SELECT COUNT(*) FROM sources").fetchone()[0]) == 3
        assert db.read(lambda c: c.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]) == 1
        raw = db.read(lambda c: c.execute("SELECT manifest FROM submissions").fetchone()[0])
        metadata = json.loads(raw)
        assert (
            metadata["chapters"] == 16
            and metadata["files"][0]["original_sha256"] == hashlib.sha256(original).hexdigest()
        )


def test_case_D01_utf8_intervals_include_punctuation_and_keep_blank_lines(local):
    from novel.book.intake import paragraphs

    cfg, outline, listing, export = local
    outline.write_bytes("海🌊。\r\n\r\n“别走！”沈禾说。".encode())
    book = intake.submit(cfg, "甲", outline, listing, export)["book_id"]
    with book_database(cfg, book) as db:
        source = Source(Domain.COMMISSION, book, 1, 1)
        version = db.read(lambda c: load(c, book_store(cfg, book), source))
        units = db.read(lambda c: paragraphs(c, version))
        assert version.paragraphs[-1].start == 7 and not units[1].sentences
        assert [version.cite((s,)).quote for s in units[2].sentences] == ["“别走！”", "沈禾说。"]


def _pdf(second):
    # Two small synthetic pages with their own text streams, no binary fixture.
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
    ]
    for i in (6, 7):
        objs.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
            f"/Resources << /Font << /F 5 0 R >> >> /Contents {i} 0 R >>"
        )
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for value in ("One", second):
        stream = f"BT /F 14 Tf 20 120 Td ({value}) Tj ET\n"
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}endstream")
    body = "%PDF-1.4\n"
    entries = ["0000000000 65535 f "]
    for n, obj in enumerate(objs, 1):
        entries.append(f"{len(body):010} 00000 n ")
        body += f"{n} 0 obj\n{obj}\nendobj\n"
    return (
        body
        + "xref\n0 8\n"
        + "\n".join(entries)
        + f"\ntrailer\n<< /Size 8 /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF\n"
    ).encode()


def test_case_D01_pdf_blank_page_blocks_and_reports_original_page(local):
    from novel.book.intake.documents import InputError, read_submission

    cfg, outline, listing, export = local
    pdf = listing.parent / "附录.pdf"
    listing.write_text('["附录.pdf"]')

    def read():
        return read_submission(outline, listing, export, subject=cfg.subject, target_chars=None)

    pdf.write_bytes(_pdf(""))
    with pytest.raises(InputError, match="pdf_page_review") as problem:
        read()
    assert problem.value.index == 2 and problem.value.page == 2
    pdf.write_bytes(_pdf("Two"))
    doc = read().files[1]
    assert doc.extractor == "pdf-v1" and doc.locations == ("pdf:1:1", "pdf:2:1")
    assert doc.text == b"One\nTwo\n"


def test_case_D01_concurrent_missing_reread_preserves_same_pending_snapshot(local):
    from concurrent.futures import ThreadPoolExecutor

    from novel.book.intake.documents import InputError, clear_pending, read_submission

    cfg, outline, listing, export = local
    sheet = listing.parent / "缺件.docx"
    listing.write_text('["缺件.docx"]')
    staged = cfg.workspace / "pending" / "item"

    def read():
        return read_submission(
            outline, listing, export, subject=cfg.subject, target_chars=None, staging=staged
        )

    with ThreadPoolExecutor(2) as pool:
        pending = [pool.submit(read) for _ in range(2)]
        for task in pending:
            with pytest.raises(InputError) as exc:
                task.result()
            assert exc.value.index == 2
        word(sheet)
        outline.unlink()
        a, b = [task.result() for task in [pool.submit(read) for _ in range(2)]]
    assert a == b and a.files[1].lines[6].headers == (4,)
    assert a.files[1].lines[7].subjects == (5,)
    clear_pending(staged)
    assert not staged.exists()


def test_case_D01_target_origin_preserves_unset_and_configured_choices(local):
    from novel.book.intake.documents import read_submission

    cfg, *paths = local
    configured = read_submission(
        *paths, subject=cfg.subject, target_chars=18000, target_origin="config"
    )
    explicit = read_submission(*paths, subject=cfg.subject, target_chars=18000)
    assert json.loads(configured.manifest)["choices"] == {"target_chars": "config"}
    assert configured.fingerprint != explicit.fingerprint
    missing = read_submission(
        *paths, subject=cfg.subject, target_chars=None, target_origin="config"
    )
    assert json.loads(missing.manifest)["choices"] == {}


def test_case_D01_analysis_agrees_with_frozen_t10_route_without_granting_permission(local):
    from dataclasses import replace

    from novel.book.intake import analysis
    from novel.bootstrap.runtime import build_runtime
    from novel.core.material import MaterialError
    from novel.core.rights import Receiver
    from novel.gateway.profiles.registry import Profile, Registry
    from novel.workflow.lease import LeaseService

    cfg, *paths = local
    book = intake.submit(cfg, "冻结", *paths)["book_id"]
    with book_database(cfg, book) as db:
        plan = db.read(lambda c: analysis(c, book))
        runtime = build_runtime(cfg)
        registry = Registry(LeaseService(db, runtime))
        profile = Profile(
            runtime.scope,
            book,
            plan.key,
            plan.route,
            Receiver("I01", "deepseek", "cn", 0, False, False),
            "https://synthetic.invalid",
            "synthetic",
            "summary",
            plan.template,
            "a" * 64,
            plan.route.model,
        )
        assert db.read(lambda c: analysis(c, book, profile=profile)) == plan
        with pytest.raises(MaterialError, match="analysis_profile"):
            db.read(lambda c: analysis(c, book, profile=replace(profile, template="f" * 64)))
        with pytest.raises(PermissionError, match="unbound_profile"):
            registry.require(profile, 0)
