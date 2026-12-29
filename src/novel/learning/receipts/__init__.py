"""Book-only claims for inspected examples, dispatch evidence and confirmed story outcomes."""

import json
from dataclasses import asdict, astuple, dataclass, field

from novel.core.material import Domain, RecordRef, Source
from novel.core.rights import Window
from novel.core.rights.policy import digest, positive
from novel.gateway.approval import Approvals
from novel.gateway.dispatch import require
from novel.prompts.compile.model import canonical
from novel.storage.sqlite.sources import load

from .binding import Context, Provenance, binding, comparison, materials, question

__all__ = [
    "Context",
    "Provenance",
    "Ledger",
    "Adoption",
    "Landing",
    "Trace",
    "guard_candidate",
    "choose_packet",
    "reopen_comparison",
]


@dataclass(frozen=True, slots=True)
class Adoption:
    candidate: RecordRef
    plan: RecordRef
    basis: RecordRef
    dependencies: tuple[tuple[str, RecordRef], ...]


@dataclass(frozen=True, slots=True)
class Landing:
    plan: RecordRef
    window: Window
    sha256: str
    change: RecordRef


@dataclass(frozen=True, slots=True)
class Trace:
    transport: str | None
    decision: str
    revision: int
    subject: str
    question: int
    anonymous: str
    task: int
    attempt: int
    manifest: dict = field(repr=False)
    sources: tuple[dict, ...] = field(repr=False)
    adoption: Adoption | None
    chapters: tuple[int, ...]
    quarantine: bool
    review: tuple[RecordRef, ...]

    @property
    def state(self):
        if self.chapters:
            return "已写"
        if self.adoption:
            return "已选"
        return {
            None: "拟发",
            "unknown": "发送未知",
            "rejected": "未受理",
            "fragment": "已发送",
            "complete": "已发送",
        }[self.transport]


def _ref(book, item):
    require(type(item) is RecordRef and item.book_id == book, "wrong_book")
    return canonical(asdict(item))


def _use(c, book, packet):
    row = c.execute(
        """SELECT u.*,q.task_id AS question,q.anonymous
        FROM learning_uses u JOIN learning_questions q USING(book_id,scope)
        WHERE u.book_id=? AND u.packet=?""",
        (book, packet),
    ).fetchone()
    require(row, "unknown_packet")
    return row


def _sources(c, book, packet):
    return c.execute(
        """SELECT version,position,search,display,example,comparison,batch,evidence
        FROM learning_materials WHERE book_id=? AND packet=? ORDER BY position""",
        (book, packet),
    ).fetchall()


_STOPS = """FROM learning_materials m JOIN learning_stops s USING(book_id,version)
    WHERE m.book_id=? AND ((s.purpose='display' AND s.credential IN(m.search,m.display,m.example))
    OR (s.purpose='compare' AND s.credential=m.comparison)
    OR (s.purpose='index' AND s.credential=m.batch))"""


def _stops(c, book, packet):
    # C08 can close a grant before its delivery notification reaches this service.
    return tuple(
        (r[0], r[1])
        for r in c.execute(
            "SELECT s.version,s.purpose "
            + _STOPS
            + """
       AND m.packet=? UNION
       SELECT m.version,CASE WHEN r.stamp=m.comparison THEN 'compare' ELSE 'display' END
       FROM learning_materials m JOIN revoked_sources r USING(book_id)
       WHERE m.book_id=? AND m.packet=? AND r.stamp IN(m.search,m.display,m.example,m.comparison)
       """,
            (book, packet, book, packet),
        )
    )


def guard_candidate(c, book, writer, *, trial=False):
    """Local downstream fence. A stale index invalidates discovery, not an existing draft."""
    row = c.execute(
        """SELECT t.input_sha256,w.origins,u.manifest FROM writing_candidates w
        JOIN task_calls t USING(book_id,task_id,attempt)
        LEFT JOIN learning_uses u ON u.book_id=w.book_id AND u.packet=t.input_sha256
            AND u.task_id=w.task_id AND u.attempt=w.attempt
        WHERE w.book_id=? AND w.task_id=? AND w.mode=? AND t.state='complete'""",
        (book, writer, "trial" if trial else "main"),
    ).fetchone()
    require(row, "unknown_candidate")
    packet, origins, manifest = row
    reading = json.loads(origins)["reading"]
    if not reading and not manifest:
        return None
    require(
        manifest
        and reading
        and reading == json.loads(manifest)["reading"]
        and _sources(c, book, packet),
        "untracked_draft",
    )
    require(all(kind == "index" for _, kind in _stops(c, book, packet)), "draft_quarantined")
    return packet


def _transport(c, row):
    result = c.execute(
        """SELECT state FROM task_calls
        WHERE book_id=? AND task_id=? AND attempt=? AND input_sha256=?""",
        (row["book_id"], row["task_id"], row["attempt"], row["packet"]),
    ).fetchone()
    return result[0] if result else None


def _choice(row):
    if row["adoption"]:
        data = json.loads(row["adoption"])
        return Adoption(
            RecordRef(**data["candidate"]),
            RecordRef(**data["plan"]),
            RecordRef(**data["basis"]),
            tuple((ver, RecordRef(**ref)) for ver, ref in data["dependencies"]),
        )


def _quote(c, reader, book, chapter, hit):
    current = c.execute(
        "SELECT local_id,revision FROM chapters WHERE book_id=? AND chapter_no=?", (book, chapter)
    ).fetchone()
    require(current and reader, "not_locked")
    version = load(c, reader, Source(Domain.FINAL, book, *current), final_evidence=True)
    quote = version.excerpt(*astuple(hit.window))
    require(quote.sha256 == hit.sha256, "wrong_final_line")
    return quote


def _trial_adoption(c, book, use):
    """Only the exact D12 winner, already filed in this D14 transaction."""
    from novel.writing.select.evidence import prefix

    row = c.execute(
        """SELECT h.manifest,h.writer,h.revision,h.chapter,a.version FROM trial_selections s
        JOIN chapter_plan_adoptions a USING(book_id,parent,branch)
        JOIN candidate_handoffs h ON h.book_id=a.book_id AND h.parent=a.next_task
          AND h.snapshot_id=a.snapshot_id AND h.chapter=a.chapter AND h.branch=a.branch
        JOIN book_head b ON b.book_id=a.book_id AND b.snapshot_id=a.snapshot_id
        WHERE s.book_id=? AND s.writer=? AND json_extract(h.manifest,'$.calls[0].task')=s.writer
          AND json_extract(h.manifest,'$.calls[0].packet')=? AND json_extract(h.manifest,'$.assembly') IS NULL""",
        (book, use["task_id"], use["packet"]),
    ).fetchone()
    require(row, "cannot_choose")
    doc = json.loads(row["manifest"])
    prefix(c, book, doc)
    return Adoption(
        RecordRef(book, "试稿", use["task_id"], doc["calls"][0]["revision"]),
        RecordRef(book, "章计划", row["chapter"], row["version"]),
        RecordRef(book, "候选", row["writer"], row["revision"]),
        (),
    )


def choose_packet(c, book, packet, selection):
    """Bind a completed model call in the transaction that selects its result."""
    key = (book, packet)
    row = _use(c, *key)
    manifest = json.loads(row["manifest"])
    trial = manifest["role"]["mode"] == "trial"
    require(
        selection
        and (not trial or manifest["role"]["card"] == "W04")
        and all(kind == "index" for _, kind in _stops(c, *key)),
        "cannot_choose",
    )
    result = c.execute(
        """SELECT u.outputs FROM task_calls t
        JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
        JOIN receipts u USING(book_id,task_id)
        WHERE t.book_id=? AND t.task_id=? AND t.attempt=? AND t.input_sha256=?
        AND t.state='complete' AND r.status='accepted' AND r.fingerprint=?
        AND u.operation='dispatch' AND u.request_id=? AND u.input_sha256=?""",
        (
            book,
            row["task_id"],
            row["attempt"],
            packet,
            manifest["compiled"],
            row["request_id"],
            manifest["bound"],
        ),
    ).fetchone()
    require(result, "uncommitted_candidate")
    expected = _trial_adoption(c, book, row) if trial else None
    if manifest["role"]["card"] == "W04" and not trial:
        require(guard_candidate(c, book, row["task_id"]) == packet, "wrong_candidate")
    decision = selection(c, packet)
    require(not trial or expected == decision, "wrong_selected_handoff")
    require(
        type(decision) is Adoption and list(astuple(decision.candidate)) in json.loads(result[0]),
        "wrong_candidate",
    )
    plan = _ref(book, decision.plan)
    _ref(book, decision.basis)
    versions = {s["version"] for s in _sources(c, *key)}
    for version, item in decision.dependencies:
        require(version in versions, "unrelated_source")
        _ref(book, item)
    value = canonical(asdict(decision))
    require(row["adoption"] in (None, value), "changed_choice")
    if row["adoption"] is None:
        c.execute(
            "UPDATE learning_uses SET plan=?,adoption=? WHERE book_id=? AND packet=?",
            (plan, value, *key),
        )


def reopen_comparison(gateway, packet, grant, comparison_reader):
    """Reload exact approved cuts without recreating the selection job after a restart."""
    book, db = gateway.service.book, gateway.service.db

    def read(c):
        for row in _sources(c, book, packet):
            if row["version"] == grant.catalog and row["comparison"] == grant.fingerprint:
                require(
                    (grant.catalog, "compare") not in _stops(c, book, packet), "comparison_closed"
                )
                return json.loads(row["evidence"])
        raise PermissionError("unrelated_source")

    evidence = db.read(read)
    # A later local originality check may run with no EXAMPLE port. Bind COMPARE
    # to the authenticated book, even when both ports exist.
    subject = db.identity.subject
    reader = gateway.authority.reader
    if reader is not None:
        require(reader.project == book and reader.subject == subject, "reader_required")
    windows = tuple(Window(**w) for w in evidence["windows"])
    result = comparison(subject, book, grant, windows, evidence["hashes"], comparison_reader)
    db.read(read)
    return result


class Ledger:
    def __init__(
        self,
        gateway,
        composer,
        *,
        context,
        selection=None,
        landing=None,
        reader=None,
        comparison_reader=None,
        clearance=None,
    ):
        require(composer.authority is gateway.authority, "wrong_gateway")
        self.gateway, self.composer, self.context = gateway, composer, context
        self.service = gateway.service
        self.book, self.db = self.service.book, self.service.db
        self.selection, self.landing, self.reader = selection, landing, reader
        self.comparison_reader = comparison_reader or gateway.authority.reader
        self.clearance = clearance

    def stage(self, package):
        return self._bind(package, False)

    def ready(self, package):
        return self._bind(package, True)

    def _bind(self, package, ready):
        def initial(c):
            # A closed cache cannot even be re-opened to recompute a previously staged job.
            rows = c.execute(
                """SELECT packet FROM learning_uses WHERE book_id=? AND task_id=?
                AND attempt=? AND json_extract(manifest,'$.package')=?""",
                (self.book, package.job.request.task_id, package.job.attempt, package.fingerprint),
            )
            for row in rows:
                require(not _stops(c, self.book, row[0]), "permission_closed")

        self.db.read(initial)
        fresh = self.composer.recheck(package)
        job = fresh.job
        require(fresh.links and job.request.book_id == self.book, "no_reading")
        packet = self.gateway.prepare(job)
        fresh.verify(packet)
        pin = packet.frozen.fingerprint
        context = self.context(fresh)
        record = binding(fresh, pin, context)
        evidence = tuple(
            materials(self.gateway.authority.reader, fresh, context.sources, self.comparison_reader)
        )
        key = (self.book, pin)

        def save(c):
            question(c, self.service, fresh, context)
            existing = c.execute(
                """SELECT book_id,packet,task_id,attempt,request_id,scope,
                decision,revision,subject,manifest FROM learning_uses WHERE book_id=? AND packet=?""",
                key,
            ).fetchone()
            if existing:
                require(
                    tuple(existing) == record and tuple(map(tuple, _sources(c, *key))) == evidence,
                    "reselection_required",
                )
            else:
                require(not ready, "unstaged_packet")
                c.execute(
                    """INSERT INTO learning_uses(book_id,packet,task_id,attempt,request_id,
                    scope,decision,revision,subject,manifest) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    record,
                )
                c.executemany(
                    "INSERT INTO learning_materials VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ((*key, *part) for part in evidence),
                )
            require(not _stops(c, *key), "permission_closed")
            if ready:
                require(_transport(c, _use(c, *key)) != "unknown", "reconcile_required")
                Approvals(self.service).require(job, packet, connection=c)
            return pin

        return self.db.write(save)

    def trace(self, packet):
        key = (self.book, packet)

        def read(c):
            row = _use(c, *key)
            sources = tuple(
                dict(dict(s), evidence=json.loads(s["evidence"])) for s in _sources(c, *key)
            )
            chapters = tuple(
                r[0]
                for r in c.execute(
                    """SELECT chapter_no FROM learning_landings
                WHERE book_id=? AND packet=? ORDER BY chapter_no""",
                    key,
                )
            )
            adoption = _choice(row)
            blocked = {version for version, kind in _stops(c, *key) if kind == "display"}
            affected = tuple(
                dict.fromkeys(
                    item
                    for version, item in (adoption.dependencies if adoption else ())
                    if version in blocked
                )
            )
            require(sources, "missing_source")
            return Trace(
                _transport(c, row),
                row["decision"],
                row["revision"],
                row["subject"],
                row["question"],
                row["anonymous"],
                row["task_id"],
                row["attempt"],
                json.loads(row["manifest"]),
                sources,
                adoption,
                chapters,
                bool(blocked),
                affected,
            )

        return self.db.read(read)

    def find(self, *, decision=None, subject=None, plan=None, chapter=None, version=None):
        keys = {
            "decision": decision,
            "subject": subject,
            "plan": _ref(self.book, plan) if plan else None,
        }
        sql = "SELECT packet FROM learning_uses WHERE book_id=?"
        args = [self.book]
        for name, item in keys.items():
            if item is not None:
                sql += " AND " + name + "=?"
                args.append(item)
        if chapter is not None:
            sql += " AND packet IN(SELECT packet FROM learning_landings WHERE book_id=? AND chapter_no=?)"
            args.extend((self.book, chapter))
        if version is not None:
            sql += " AND packet IN(SELECT packet FROM learning_materials WHERE book_id=? AND version=?)"
            args.extend((self.book, version))
        return self.db.read(
            lambda c: tuple(r[0] for r in c.execute(sql + " ORDER BY task_id,attempt,packet", args))
        )

    def choose(self, packet, *, connection=None):
        def write(c):
            choose_packet(c, self.book, packet, self.selection)

        if connection is None:
            self.db.write(write)
        else:
            write(connection)

    def land(self, packet, chapter):
        positive(chapter)
        key = (self.book, packet, chapter)

        def write(c):
            choice = _choice(_use(c, self.book, packet))
            require(choice and self.landing, "no_choice")
            found = self.landing(c, packet, chapter)
            entries = (found,) if type(found) is Landing else found
            require(type(entries) is tuple and entries, "no_landing")
            for hit in entries:
                require(type(hit) is Landing and hit.plan == choice.plan, "unrelated_plan")
                _ref(self.book, hit.change)
                _quote(c, self.reader, self.book, chapter, hit)
            value = canonical([asdict(x) for x in entries])
            old = c.execute(
                """SELECT evidence FROM learning_landings WHERE book_id=? AND packet=?
                AND chapter_no=?""",
                key,
            ).fetchone()
            require(not old or old[0] == value, "changed_landing")
            if not old:
                c.execute("INSERT INTO learning_landings VALUES(?,?,?,?)", (*key, value))

        self.db.write(write)

    def lines(self, packet, chapter):
        def read(c):
            row = c.execute(
                """SELECT evidence FROM learning_landings WHERE book_id=? AND packet=?
                AND chapter_no=?""",
                (self.book, packet, chapter),
            ).fetchone()
            require(row, "no_landing")
            return tuple(
                _quote(
                    c,
                    self.reader,
                    self.book,
                    chapter,
                    Landing(
                        RecordRef(**v["plan"]),
                        Window(**v["window"]),
                        v["sha256"],
                        RecordRef(**v["change"]),
                    ),
                )
                for v in json.loads(row[0])
            )

        return self.db.read(read)

    def stop(self, version, credential, purpose):
        digest(version)
        digest(credential)
        require(purpose in ("display", "compare", "index"), "wrong_purpose")
        params = (self.book, version, credential, purpose)

        def write(c):
            c.execute("INSERT OR IGNORE INTO learning_stops VALUES(?,?,?,?)", params)
            hits = tuple(
                r[0]
                for r in c.execute(
                    "SELECT m.packet "
                    + _STOPS
                    + " AND s.version=? AND s.credential=? AND s.purpose=? ORDER BY m.packet",
                    params,
                )
            )
            c.executemany(
                """UPDATE send_reviews SET revoked=1 WHERE book_id=? AND packet=?
                AND decision='可发送' AND revoked=0""",
                ((self.book, p) for p in hits),
            )
            return hits

        return self.db.write(write)

    def compare(self, packet, grant):
        return reopen_comparison(self.gateway, packet, grant, self.comparison_reader)

    def flag(self, packet, issue):
        key = (self.book, packet, _ref(self.book, issue))
        self.db.write(
            lambda c: (
                c.execute("INSERT OR IGNORE INTO learning_holds VALUES(?,?,?,NULL)", key).rowcount
            )
        )

    def resolve(self, packet, issue):
        key = (self.book, packet, _ref(self.book, issue))

        def finish(c):
            require(self.clearance, "review_required")
            resolved = self.clearance(c, packet, issue)
            require(resolved != issue, "review_required")
            answer = _ref(self.book, resolved)
            n = c.execute(
                """UPDATE learning_holds SET resolution=? WHERE book_id=? AND
                packet=? AND issue=? AND (resolution IS NULL OR resolution=?)""",
                (answer, *key, answer),
            )
            require(n.rowcount == 1, "unrelated_issue")

        self.db.write(finish)

    def delivery(self, connection=None):
        def check(c):
            require(
                not c.execute(
                    """SELECT 1 FROM learning_holds
                WHERE book_id=? AND resolution IS NULL LIMIT 1""",
                    (self.book,),
                ).fetchone(),
                "unresolved_overlap",
            )
            return True

        return check(connection) if connection is not None else self.db.read(check)
