"""Re-use the D10 trial, P02 and comparison gate with the actual prior lock."""

from novel.core.material.model import check
from novel.planning.volume import VolumePlan, rolling
from novel.planning.volume.materials import recent
from novel.workflow import graph


class ReviewWindow(VolumePlan):
    def __init__(self, gateway, store, receivers, *, receipt, **options):
        super().__init__(gateway, store, receivers, **options)
        self.receipt = receipt

    def _inputs(self):
        def read(c):
            slide = rolling.load_slide(c, graph.head(c, self.book), self.receipt, self.store, ())
            check(slide.missing, "no_gap")
            return recent(c, slide, self.store)

        return self.db.read(read)

    def _adoption(self):
        return self.db.read(
            lambda c: c.execute(
                """SELECT a.request_id,a.parent,t.snapshot_id,a.comparison
          FROM chapter_impacts i JOIN volume_adoptions a ON a.book_id=i.book_id AND a.parent=i.root
          JOIN tasks t ON t.book_id=a.book_id AND t.task_id=a.parent
          WHERE i.book_id=? AND json_extract(i.start,'$.origin.收据')=?""",
                (self.book, self.receipt),
            ).fetchone()
        )

    def schedule(self):
        if self.status() not in ("review", "read"):
            return ()
        return super().schedule()

    def _lookup(self, step):
        root = self._inputs().parent
        row = self.db.read(
            lambda c: c.execute(
                """SELECT s.parent,s.task_id,s.scope,s.packet,o.result_ref
             FROM volume_steps s LEFT JOIN volume_outputs o USING(book_id,parent,step,task_id)
             WHERE s.book_id=? AND s.parent=? AND s.step=? AND s.step>1""",
                (self.book, root, step),
            ).fetchone()
        )
        check(row, "unknown_volume_step")
        return row

    def adopt(self, request_id=None):
        return super().adopt(request_id or f"补位{self.receipt}")
