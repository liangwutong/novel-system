"""Approve the exact five recipients, keeping comparison authority independent."""

from contextlib import ExitStack
from dataclasses import replace

import pytest

from novel.core.rights import Action, RightsError, Selection, Use
from novel.learning.compose import Composer, Offer, Target
from novel.learning.receipts import Context, Ledger, Provenance
from novel.library.checks import Checks
from novel.library.review import Review
from novel.writing import receive
from tests import test_gateway_approval as w
from tests.flash import WRITER
from tests.test_learning_compose import KEYS, job_for
from tests.test_library_review import answer

from .collection import issue


def recipient(main, i):
    req = replace(w.request(i * 10 + 2), branch="one")
    if i == 4:
        scene = receive.Scene(
            1, 1, 1, 6, 180, "陆七发问", "师父避答", "把钥匙交给陆七", "停顿由主笔决定"
        )
        blocks = tuple(
            w.block(slot, text, 10 + k)
            for k, (slot, text) in enumerate(
                (
                    ("叙述", "陆七近距。"),
                    ("现场", "青石关雁栈内，师父挑灯。"),
                    ("规则", "去向不得揭晓。"),
                    ("本书原段", "陆七把行李搁在脚边。"),
                    ("接缝", "“我爹呢？”"),
                )
            )
        )
        draft = receive.prepare(
            main.gateway(),
            req,
            scene,
            blocks=blocks,
            receiver=WRITER,
            reviewer=w.REVIEWER,
            viewpoint="陆七",
            cutoff=0,
            moment=1,
        )
        return draft.job, None
    job, original = job_for(KEYS[i])
    blocks = tuple(
        replace(
            b,
            source=replace(b.source, book_id="甲"),
            text="青石关雁栈内，师父不肯说出陆七父亲的下落。" + b.slot + "依现有约定。",
        )
        for b in job.blocks
    )
    return replace(
        job, request=req, viewpoint="陆七", chapter=1, cutoff=0, moment=1, blocks=blocks
    ), replace(original, book_id="甲")


def approve(main, books, samples, i, topic, permit):
    job, original = recipient(main, i)
    env = books.checks
    key = KEYS[i]
    req = job.request
    use = Use(main.cfg.subject, env.book, job.purpose, Action.EXAMPLE, job.receiver, job.reviewer)
    with ExitStack() as stack:
        origins = []
        offers = []
        selections = []
        for page, outcome in zip(samples.selected, samples.outcome, strict=True):
            v = page.ref.version
            source = books.versions[v]
            grant = issue(stack, (env.builder, env.publisher, env.library), source, use)
            offers.append(Offer(page.ref, grant))
            selections.append(Selection(grant, source.selection.bounds))
            prefix = None
            if outcome.comparison:
                before = next(
                    message for role, message, _ in samples.driver.calls if role == ("L06", "stop")
                )
                prefix = (outcome.comparison.prefix, w.digest(before.encode()))
            origins.append(
                Provenance(
                    page.ref,
                    page.group,
                    books.releases[v].batch,
                    page.reading.selections[0].grant.fingerprint,
                    source.selection.grant,
                    prefix,
                )
            )
        selections = tuple(selections)
        # Same version, writer and range, but additional reviewer storage has no permission.
        with pytest.raises(RightsError, match="not_permitted"):
            env.library.prepare(
                replace(use, reviewer=replace(job.reviewer, cache=True)), selections
            )
        reader = env.library.reader(use, selections, subranges=True)
        gw = main.gateway(reader)
        target = Target(
            job,
            samples.identity,
            tuple(offers),
            original=original,
            prohibited=("周照", "陈师傅", "沈禾"),
            focus="停顿" if i == 4 else "",
        )
        compiler = Composer(gw.authority, resolve=lambda *_: target, learned=samples.learned)
        package = compiler.prepare(req, key)
        compiled = package.compiled
        assert compiled.template.parts[-1] == "L08" and package.links == samples.links
        assert compiled.reading.use == use
        assert all(
            block not in compiled.user
            for block in ("不得借用人物与物件", "让人物以行动表态。", "用途凭证")
        )
        packet = gw.prepare_target(package.job)
        package.verify(packet)
        with pytest.raises(PermissionError, match="missing_approval"):
            gw.approval.require(package.job, packet)

        def context(fresh):
            assert fresh.links == samples.links
            return Context(topic, permit, 1, topic.decision, tuple(origins))

        ledger = Ledger(gw, compiler, context=context, comparison_reader=env.library)
        pin = ledger.stage(package)
        assert pin == packet.frozen.fingerprint
        number = i * 10 + 3
        batch = gw.approval.prepare(
            gw,
            w.request(number),
            (package.job,),
            limits=replace(w.LIMITS, text="保留本书关系，其他作品仅供阅读。"),
            basis=replace(w.BASIS, text="陆七父亲的去向不能透露。"),
        )
        assert batch.job.review_items == ((package.job, packet),)
        main.expect("W01", "main", {"条目": [w.ALLOW]}, compiled.user)
        batch.submit(gw, w.claim(gw, number))
        assert ledger.ready(package) == pin
        trace = ledger.trace(pin)
        assert (
            trace.state == "拟发"
            and not trace.transport
            and not trace.adoption
            and not trace.chapters
        )
        assert (
            trace.manifest["identity"] == samples.identity
            and trace.manifest["role"]["card"] == key.card
        )
        held = []
        for row, origin in zip(trace.sources, origins, strict=True):
            v = origin.ref.version
            assert row["version"] == v and row["search"] == origin.search
            assert row["batch"] == books.releases[v].batch
            assert len({row[k] for k in ("search", "display", "example", "comparison")}) == 4
            assert ledger.find(decision=topic.decision, version=v) == (pin,)
            copy = ledger.compare(pin, origin.comparison)
            assert copy.use == env.use and tuple(c.sha256 for c in copy.citations) == tuple(
                row["evidence"]["hashes"]
            )
            assert all(c.quote in compiled.user for c in copy.citations)
            held.append(copy)
        if i == 4:
            assert "怎样用停顿表现犹豫？" in compiled.user and compiled.user.endswith("“我爹呢？”")
            display = samples.outcome[0].reading.selections[0].grant
            samples.publisher.revoke(display)
            with pytest.raises(RightsError):
                ledger.ready(package)
            assert ledger.stop(display.catalog, display.fingerprint, "display") == (pin,)
            with pytest.raises(PermissionError, match="permission_closed"):
                ledger.ready(package)
            with pytest.raises(PermissionError):
                gw.approval.require(package.job, packet)
            assert ledger.compare(pin, origins[0].comparison) == held[0]
            assert ledger.trace(pin).state == "拟发"
        return tuple(held)


def compare(main, books, held):
    env = books.checks

    def review(issue, windows):
        grant = env.grants[issue.variant.ref.version]
        reader = env.library.reader(env.joint, tuple(Selection(grant, w) for w in windows))
        row = answer(issue, "重新构思")
        quotes = []
        for key, q in (("本书依据", issue.case.local[0]), ("原作依据", issue.variant.external[0])):
            line = q.quote.splitlines()[0]
            row[key][0].update(段号=q.spans[0].paragraph, 原句=line)
            quotes.append(line)
        main.expect("L07", issue.mode, row, *quotes)
        return Review(main.gateway(reader), reader, env.joint, grant, local_reader=env.library)

    service = Checks(env.library, env.index, review=review)
    all_sources = tuple(books.versions[r.selections[0].grant.catalog] for r in held)
    req = replace(env.request("plan"), receipts=held)
    result = service.check(req, all_sources, background=env.background)
    assert result.passed and service.confirm(result, req, all_sources)
    missing = service.check(req, all_sources[1:], background=env.background)
    assert not missing.passed and any(
        g.reason == "missing_receipt" and g.version == all_sources[0].ref.version
        for g in missing.gaps
    )
    # An unrelated renamed action from the MC control sample still requires independent L07.
    case = service.check(
        env.request("plan", "renamed"), (env.sources[0],), background=env.background
    )
    assert (
        not case.passed
        and not case.gaps
        and case.outcomes[0].status == "replan"
        and case.outcomes[0].proof
    )
    assert not main.queue and main.calls[-1][0] == ("L07", "plan")
