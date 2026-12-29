"""G01. A dedicated annotation workspace. Each completed response has a U05 receipt."""

from dataclasses import asdict, replace
from itertools import groupby

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Action, Reader, RightsError, Selection, Use, authorize
from novel.core.rights.policy import fingerprint, require
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import Accepted, ReplySchema
from novel.library.ingest import Prepared
from novel.prompts import RoundKey
from novel.prompts.compile import Block, External
from novel.prompts.compile.model import canonical
from novel.prompts.routes import archived
from novel.storage.commit import Change
from novel.workflow import graph

from .evidence import Gap, Group, Report, materialize, verify
from .protocol import Answer
from .windows import Batch, chapters, partition, source

__all__ = ["Scenes", "Answer", "Batch", "Report", "Group", "Gap"]

_KEY = RoundKey("L01")


def _blocks(book, task, batch, previous, error):
    def block(slot, body, index):
        return Block(slot, body, RecordRef(book, "原作标注", task, index), "anonymous")

    bounds = batch.responsibility if error else batch.readable
    aliases = "、".join(
        f"展示第{w.first - bounds.first + 1}段填临时号{i}（原段{w.first}的[{w.start},{w.end})）"
        for i, w in enumerate(batch.slices, 1)
    )
    intro = (
        f"同版，第{batch.chapter}章。只负责下列段片。展示段从责任原文的第一段起算。"
        f"方括号内为原段从零计的码点，含起不含止。{aliases}。首尾引句对齐责任边界。"
        "原句重复时附唯一扩引，否则扩引留空。新动作接前号填0，行动者填本场号。"
        "接续动作写上批动作号和原称、对象、问题，行动者填0。未完结果留空。"
        "本批人物号跨场递增。接前号、人物号和新动作号分开。新号不得与未完动作号重复。"
        "做一次短小的原文切场，不猜后文。段号按临时号，首尾用原字，标点也算。"
        "短段可将同一整段同时用作首和尾。每处引句仅属一个段片。扩引非必需时填空串。"
        "每场至少取一条连续声音，纯叙述可标叙述者对读者。人物原称照抄引证里的人名或代称。"
        "无明确动作或关系变化填空数组。待辨只写确有歧义的短语，无则空数组。"
        "只填规定对象，不在字段里讨论标注过程。"
    )
    intro += (
        '首、尾、引证、规则元素都用{"段号":1,"原句":"本段实际连续文字","扩引":""}的形式。'
        "声音内的原句填这种对象的数组。人物在场、听见、误解均填非空文字，无依据写不明。"
        "段号只填临时号。扩引不是解释，原句唯一时必须填空串。所有字段依返回要求补齐。"
    )
    if error:
        intro += (
            f"复读只给责任原文，已剔除相邻文字。只能用临时段号1至{len(batch.slices)}。"
            "逐项重核覆盖、逐字原句和未完动作的接前号。首尾包括标点和引号。"
        )
    neighbor = (
        f"本轮展示从原段{bounds.first}第{bounds.start}码点起，至原段{bounds.last}第{bounds.end}码点前。"
        "未分配临时号的邻文只用于辨认接缝，不得用于首尾、人物、声音或其他证据。"
    )
    if not archived():
        rows = [w.first - bounds.first + 1 for w in batch.slices]
        mapping = (
            f"行1到行{len(rows)}的行号就是段号"
            if rows == list(range(1, len(rows) + 1))
            else "行号→段号 " + "、".join(f"{r}→{n}" for n, r in enumerate(rows, 1))
        )
        intro = (
            f"第{batch.chapter}章，{mapping}。〔行号〕只是定位标识，不抄进原句。"
            f"从段号1的首字到段号{len(rows)}的末字依次覆盖。首尾各抄含标点的短小连续原句。"
            "沿着正在发生的事分场，短答、换人说话不必逐句切。每场挑一组能听出语气的连续话语。"
            "只标原文明示且影响后续的动作、规则、关系变化。无则填空数组，待辨亦同。"
            "每个引证只取一个段内的原字，唯一时扩引填空串。原称须在人物引证中出现。"
            "人物号全批不重复。新动作接前号填0，行动者用本场人物号，原称一致。"
            "未完时结果留空，已完填实际结果。只需直接给出紧凑JSON。"
        )
        intro += (
            "首场可续前场。接未完动作才用接前号，行动者填0，沿用原称、对象和问题。"
            if previous is not None
            else "首场续前场填false。"
        )
        left = batch.responsibility.start - bounds.start if rows[0] == 1 else 0
        right = (
            bounds.end - batch.responsibility.end if bounds.last == batch.responsibility.last else 0
        )
        neighbor = "映射外的行仅作邻文，不能引证。"
        if left or right:
            neighbor += f"首行前{left}字和末行后{right}字只作邻文，引用与覆盖须排除。"
        if error:
            neighbor += f"复读只给责任原文。上次未通过项目为{error}，重新对齐引句及编号。"
            if error == "broken_voice":
                neighbor += "同一组声音须原文连续，不能跳过中间的叙述或标点。可以单独引用一段中的连续原句。不同说话人分别列组。"
    blocks = [block("版本", intro, 1), block("邻段", neighbor, 2)]
    if previous is not None:
        carry = [dict(号=a.号, 原称=a.原称, 对象=a.对象, 问题=a.问题) for a in previous.values()]
        blocks.append(
            block("上批接缝", "核前场连续性，不能仅凭同名续接。上批未完动作" + canonical(carry), 3)
        )
    return tuple(blocks)


class Scenes:
    def __init__(
        self, gateway, prepared, grant, receiver, *, limit=1200, neighbor=160, profile=None
    ):
        self.gw = gateway
        self.service = gateway.service
        self.book = self.service.book
        self.reader = gateway.authority.reader
        self.grant = grant
        self.prepared = prepared
        require(
            type(self.reader) is Reader
            and self.book.startswith("annotation_")
            and self.reader.project == grant.project == self.book
            and grant.purpose == "summary"
            and grant.subject == self.reader.subject
            and receiver.role == "L01",
            "annotation_scope",
        )
        require(
            type(prepared) is Prepared
            and grant.catalog == prepared.version == prepared.edition.catalog.fingerprint
            and grant.evidence == prepared.manifest.evidence,
            "wrong_edition",
        )
        self.use = Use(grant.subject, self.book, "summary", Action.ANNOTATE, receiver)
        self.limit, self.neighbor, self.profile = limit, neighbor, profile
        self.schema = ReplySchema(_KEY, Answer, route=gateway.route_for(_KEY, profile))

    def _accept(self, batches):
        book = self.book
        pin = fingerprint(
            [
                "L01-1",
                self.grant.fingerprint,
                asdict(self.use.receiver),
                self.schema.output_format,
                [asdict(b) for b in batches],
            ]
        )
        origin = Versions(book, "origin", 0, 0, 0, 0, 0, 0, 0)
        head = Versions(book, pin, 0, 0, 0, 0, 1, self.grant.revision, 1)
        request = Request(book, "L01", 1, "source", origin, {"source": pin})

        def accept(c, _):
            graph.create(c, book, "L01", pin)
            graph.add(c, book, "L01", (graph.Task(1, "annotation", pin, pin, "coverage"),))
            return Change(head, (RecordRef(book, "原作版", 1, 1),), successors=(1,))

        receipt = self.gw.committer.accept(request, reserved_book=book, write=accept)
        require(
            receipt.actual == head and self.gw.committer.current() == head, "annotation_changed"
        )
        return replace(request, expected=head)

    def _claim(self, task):
        key = LogicalKey(f"{self.book}.task", "L01", "source", "scene", "main", task)
        return self.service.claim(task, "标注", key)

    def _task(self, t):
        return self.service.db.read(
            lambda c: c.execute(
                "SELECT state,scope,result_ref FROM tasks WHERE book_id=? AND task_id=?",
                (self.book, t),
            ).fetchone()
        )

    def _annotate(self, root, batch, previous, issue):
        task = 2 * batch.number + int(bool(issue))
        selection = Selection(self.grant, batch.responsibility if issue else batch.readable)
        blocks = _blocks(self.book, task, batch, previous, issue)
        request = replace(
            root,
            task_id=task,
            parent=1,
            request_id=f"L01_{task}",
            payload={"batch": asdict(batch), "issue": issue},
        )
        job = Job(
            request,
            self.schema,
            blocks,
            self.use.receiver,
            "summary",
            "原作标注",
            batch.readable.last,
            0,
            chapter=batch.chapter,
            scene=batch.number,
            step=1 + int(bool(issue)),
            external=External(self.reader, self.use, (selection,)),
            profile=self.profile,
        )
        packet = self.gw.prepare(job)
        expected = packet.frozen.fingerprint
        row = self._task(task)
        if row is None:
            req = replace(root, request_id=f"attach_{task}", payload={"packet": expected})

            def attach(c, head):
                graph.add(
                    c,
                    self.book,
                    root.run_id,
                    (graph.Task(task, "annotation", head.snapshot_id, expected, "L01", parent=1),),
                )
                return Change(head, (RecordRef(self.book, "责任批", task, 1),), successors=(task,))

            self.gw.committer.apply(
                "scene_open", req, guard=self.service.guard(self._claim(1), req), write=attach
            )
        else:
            require(row["scope"] == expected, "changed_batch")
        if not row or row["state"] != "done":

            def save(c, head, answer, ref):
                return Change(head, (RecordRef(self.book, "切场回包", task, 1),))

            submit(self.gw, job, self._claim, expected=expected, check=lambda _: True, write=save)
            row = self._task(task)
        call = self.service.latest(task)
        require(call and row["state"] == "done" and call.state == "complete", "invalid_journal")
        saved = journal.load(self.service.db, call)
        require(
            saved
            and saved.status == "accepted"
            and saved.key == _KEY
            and saved.result_ref == row["result_ref"],
            "invalid_journal",
        )
        accepted = self.schema.receive(packet.compiled, saved.result.reply, check=lambda _: True)
        require(isinstance(accepted, Accepted), "invalid_journal")
        return accepted.value

    def _finish(self, root, hashes):
        pin = fingerprint(hashes)
        req = replace(root, request_id="coverage", payload={"chapters": pin})
        if not self.gw.committer.lookup("scene_cover", req):

            def finish(c, head):
                graph.report(c, self.book, 1, pin)
                graph.approve(c, self.book, 1)
                return Change(head, (RecordRef(self.book, "原章覆盖", 1, 1),))

            self.gw.committer.apply(
                "scene_cover", req, guard=self.service.guard(self._claim(1), req), write=finish
            )

    def run(self, *, stop_after=None):
        """Pause at an absolute verified batch count, without committing partial chapter coverage."""
        require(
            stop_after is None or type(stop_after) is int and stop_after > 0, "invalid_batch_limit"
        )
        prepared = self.prepared
        selections = tuple(Selection(self.grant, w) for w in prepared.sections)
        parse = replace(self.use, mode=Action.PARSE, receiver=None)
        retain = replace(parse, mode=Action.RETAIN)

        def current():
            self.reader.authority.require_active((self.grant,))
            for s in selections:
                authorize(self.grant, retain, s.bounds, self.reader.now())

        current()
        reading = self.reader.prepare(parse, selections)
        lines, ends = source(reading, prepared)
        batches = tuple(partition(prepared, lines, limit=self.limit, neighbor=self.neighbor))
        for batch in batches:
            authorize(self.grant, self.use, batch.readable, self.reader.now())
        root = self._accept(batches)
        annotations = []
        groups = []
        opened = []
        counts = {}
        for _, segment in groupby(batches, key=lambda b: b.group):
            carry = None
            rows = []
            for batch in segment:
                existed = self._task(2 * batch.number)
                issue = ""
                for attempt in range(2):
                    answer = self._annotate(root, batch, carry, issue)
                    try:
                        parts, next_carry = verify(answer, batch, lines, carry)
                        break
                    except RightsError as error:
                        issue = str(error)
                        if attempt or not existed:
                            current()
                            return Report(
                                (),
                                (),
                                (),
                                (Gap(batch.number, issue, batch.slices),),
                                tuple(annotations),
                            )
                annotations.append((batch, answer))
                if stop_after == batch.number < len(batches):
                    current()
                    return Report((), (), (), (), tuple(annotations), paused=True)
                rows.append((batch, answer, parts))
                carry = next_carry
            selection = next(s for s in selections if s.bounds.covers(rows[0][0].responsibility))
            group, pending = materialize(rows, lines, prepared, selection, counts)
            groups.append(group)
            opened.extend(pending)
        hashes = chapters(prepared, lines, ends, groups)
        current()
        self._finish(root, hashes)
        current()
        return Report(tuple(groups), tuple(opened), hashes, (), tuple(annotations))
