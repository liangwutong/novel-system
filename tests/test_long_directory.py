"""G09. Exercise real L05 packets with projected long directories and actual grants."""

from dataclasses import replace

import pytest

from novel.core.rights import Window
from novel.gateway.providers import compile_request
from novel.library.read import Chapter, Interval
from novel.library.selection.review import Frame
from novel.prompts.compile import CompileError, compile_prompt
from tests import test_library_selection as pick

pytestmark = pytest.mark.offline


def packet(d, report, select):
    s = d.selector
    frame = Frame(d.reads, report, s.reader, s.use, s.display, s._dual())
    req = replace(s.initialize(), task_id=2, parent=1)
    job = s._job(req, frame, select, (), (), False)
    return compile_prompt(
        req,
        job.schema.key,
        job.blocks,
        receiver=job.receiver,
        purpose=job.purpose,
        cutoff=0,
        moment=0,
        external=job.external,
        tools=job.tools,
        output_format=job.schema.output_format,
        route=job.schema.route,
    )


def test_case_G09_active_long_catalog_full_wire(tmp_path, monkeypatch):
    from pathlib import Path

    from novel.bootstrap.config import load_config
    from novel.library.selection import review

    cfg = load_config(Path("config/deepseek.example.toml"), environ={})
    with pick.session(tmp_path, two=True) as d:
        report = d.reads.find()
        assert len(report.pages) == 2
        directory = tuple(
            Chapter(1 if i <= 960 else 2, i, Window(50 * i - 49, 0, 50 * i, 21), i == 1100)
            for i in range(1, 1923)
        )
        for n in (100, 600, 1000, 1922):
            last = directory[n - 1].window

            def extend(p, n=n, last=last):
                return replace(
                    p,
                    directory=directory[:n],
                    target=Window(1, 0, last.last, last.end),
                    intervals=(Interval(p.hit, last, n - 2, (1,)),),
                )

            preview = replace(report, pages=tuple(extend(p) for p in report.pages))
            for select in (False, True):
                compiled = packet(d, preview, select)
                wire = compile_request(cfg.gateway, compiled, stream=False)
                assert compiled.usage.fits and len(wire.body) < 20000
                assert f'目录行数":{n}' in compiled.user
                assert f"[{last.first},0,{last.last},21]" in compiled.user
                assert len(compiled.reading.citations) == 2
                assert pick.TEXT[0] in compiled.user and pick.OTHER in compiled.user
                assert pick.TEXT[2] not in compiled.user
        # Reproduce the old payload, keeping the same grants, messages, route and format.
        monkeypatch.setattr(
            review,
            "_locator",
            lambda p: {
                "目录": [
                    (c.volume, c.chapter, review.bounds(c.window), c.gap_before)
                    for c in p.directory
                ]
            },
        )
        for select in (False, True):
            with pytest.raises(CompileError, match="split_required"):
                packet(d, preview, select)


def test_case_G09_active_distant_expansion_rebuilds_directory(tmp_path, monkeypatch):
    text = tuple(f"渡船第{i}次归来。" for i in range(1, 1001))
    monkeypatch.setattr(pick, "TEXT", text)
    with pick.session(tmp_path) as d:
        report = d.reads.find()
        (p,) = report.pages
        initial = packet(d, report, False)
        assert (
            len(p.directory) == 1000 and text[0] in initial.user and text[849] not in initial.user
        )
        for n in (850, 999):
            window = Window(n, 0, n, len(text[n - 1]))
            report = d.reads.expand(p.ref, (window,), "补读后果")
            assert len(report.pages[0].directory) == 1000
            after = packet(d, report, False)
            assert text[n - 1] in after.user and text[n - 2] not in after.user
        final = packet(d, d.reads.current(), True)
        assert text[849] in final.user and text[998] in final.user and text[999] not in final.user
