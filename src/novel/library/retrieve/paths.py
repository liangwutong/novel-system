"""Walk one published edition. Narrative order does not create a causal edge."""

from collections import defaultdict, deque

from novel.core.rights import Window
from novel.library.index import event_text

from .model import Candidate, Step


def window(row):
    a, b = row.quotes[0], row.quotes[-1]
    return Window(a.paragraph, a.start, b.paragraph, b.end)


def text(row):
    return "\n".join(q.text for q in row.quotes)


def overlaps(a, b):
    return (a.first, a.start) < (b.last, b.end) and (b.first, b.start) < (a.last, a.end)


def span(windows):
    left = min((w.first, w.start) for w in windows)
    right = max((w.last, w.end) for w in windows)
    return Window(*left, *right)


class PassageMap:
    """One authorized selection. Index only the verified C03 records returned for it."""

    def __init__(self, source, release, edition, rows, kind):
        self.source, self.release, self.edition = source, release, edition
        self.lines = edition.catalog.lines
        self.bounds = source.selection.bounds
        self.kind = kind
        self.long = kind in ("完整过程", "跨卷过程")
        self.scenes = {}
        self.mentions = defaultdict(dict)
        self.events = defaultdict(dict)
        self.members = {}
        self.by_scene = defaultdict(list)
        self.processes = defaultdict(list)
        self.edges = defaultdict(list)
        self.descriptions = {}
        for row in rows:
            n, d = row.number, row.data
            if row.kind == "scene":
                self.scenes[n] = row
            elif row.kind == "name":
                self.mentions[d.scene][n] = d
            elif row.kind == "event":
                self.events[d.scene][n] = d
            elif row.kind == "member":
                self.members[n] = row
                self.by_scene[d.scene].append(n)
                self.processes[d.process].append(row)
            elif row.kind == "link":
                self.edges[d.left].append((d.right, d, "forward"))
                self.edges[d.right].append((d.left, d, "reverse"))
            elif row.kind == "description":
                self.descriptions[n] = row
        self.ranges = {s: window(r) for s, r in self.scenes.items()}
        self.order = tuple(self.scenes)
        self.people = {
            s: tuple(sorted({n.person for n in self.mentions[s].values()})) for s in self.order
        }
        for seq in self.processes.values():
            seq.sort(key=lambda r: r.data.position)

    def anchors(self, hit):
        # Description text is a locator. Only its actual verified citation(s) may anchor it.
        origin = (f"{hit.kind}:{hit.number}",)
        if hit.kind != "description":
            for s in hit.scenes or (None,):
                w, quote = hit.bounds, hit.citation.quote
                if s and hit.kind == "original":
                    # A single raw paragraph can straddle two scenes.
                    area = self.ranges[s]
                    start = max((w.first, w.start), (area.first, area.start))[1]
                    stop = min((w.last, w.end), (area.last, area.end))[1]
                    quote = quote[start - w.start : stop - w.start]
                    w = Window(w.first, start, w.last, stop)
                yield s, w, quote, origin, ""
            return
        row = self.descriptions.get(hit.number)
        if row is None:
            return
        d = row.data
        for q in row.quotes:
            w = Window(q.paragraph, q.start, q.paragraph, q.end)
            for s, area in self.ranges.items():
                if overlaps(w, area) and (d.target != "scene" or s == d.object_id):
                    yield s, w, q.text, origin + (f"{d.target}:{d.object_id}",), d.search

    def walk(self, member):
        # Only follow like-oriented edges. Never turn A→B←C into A→C.
        seen = {member}
        queue = deque([(member, None, ())])
        while queue:
            start, direction, path = queue.popleft()
            for end, edge, way in self.edges[start]:
                if end in seen or end not in self.members or direction and direction != way:
                    continue
                seen.add(end)
                trail = (*path, f"{edge.relation}:{edge.left}>{edge.right}:{way}")
                target = self.members[end]
                queue.append((end, way, trail))
                yield target, trail

    def expand(self, hit, route):
        for s, w, quote, path, overview in self.anchors(hit):
            assigned = self.by_scene[s]
            if hit.kind == "event":
                assigned = [n for n in assigned if self.members[n].data.event == hit.number]
            elif hit.kind == "description":
                d = self.descriptions[hit.number].data
                if d.target == "member":
                    assigned = [n for n in assigned if n == d.object_id]
                elif d.target in ("event", "process"):
                    assigned = [
                        n
                        for n in assigned
                        if getattr(self.members[n].data, d.target) == d.object_id
                    ]
            visited = set()
            for n in assigned or (None,):
                parent = self.members[n].data.process if n and self.long else None
                if parent not in visited:
                    visited.add(parent)
                    yield self.candidate(route, s, w, quote, path, overview, parent)
                if n and self.long:
                    for other, trail in self.walk(n):
                        d = other.data
                        yield self.candidate(
                            "links",
                            d.scene,
                            window(other),
                            text(other),
                            path + trail,
                            "",
                            d.process,
                        )

    def between(self, a, b):
        while a <= b and not self.lines[a - 1].length:
            a += 1
        while b >= a and not self.lines[b - 1].length:
            b -= 1
        if a <= b:
            w = Window(a, 0, b, self.lines[b - 1].length)
            if self.bounds.covers(w):
                return w

    def neighbors(self, s, hit):
        if s is None:
            return tuple(
                w
                for p in (hit.first - 1, hit.last + 1)
                if self.bounds.first <= p <= self.bounds.last and (w := self.between(p, p))
            )
        i = self.order.index(s)
        people = set(self.people[s])
        adjacent = []
        for sides in (self.order[:i][::-1], self.order[i + 1 :]):
            if sides:
                adjacent.append(sides[0])
                if people:
                    # A later mention and a later meeting are different navigation targets.
                    for group in [people, *({p} for p in sorted(people))]:
                        found = next((n for n in sides if group.issubset(self.people[n])), None)
                        if found:
                            adjacent.append(found)
        return tuple(self.ranges[n] for n in sorted(set(adjacent), key=self.order.index))

    def candidate(self, route, s, w, quote, paths, overview, parent):
        gaps = []
        neighbors = self.neighbors(s, w)
        sequence = self.processes[parent] if parent else ()
        scenes = tuple(dict.fromkeys(m.data.scene for m in sequence)) or ((s,) if s else ())
        area = self.ranges.get(s, w)
        target = area
        steps = []
        if sequence:
            paths += (f"process:{parent}",)
            if sequence[0].data.position != 1:
                gaps.append("缺起点")
            if not sequence[-1].data.result:
                gaps.append("未见结果")
            for i, m in enumerate(sequence):
                d = m.data
                here = window(m)
                skip = d.skipped
                if i:
                    if sequence[i - 1].data.position + 1 != d.position:
                        gaps.append("缺中间行动")
                    if skip is None:
                        skip = self.between(steps[-1].window.last + 1, here.first - 1)
                steps.append(
                    Step(
                        here,
                        self.lines[here.first - 1].chapter,
                        text(m),
                        self.people.get(d.scene, ()),
                        d.event,
                        skip,
                        tuple(
                            sorted(
                                {
                                    p
                                    for n, area in self.ranges.items()
                                    if skip and skip.covers(area)
                                    for p in self.people[n]
                                }
                            )
                        )
                        if skip
                        else (),
                    )
                )
            target = span([area, *(self.ranges.get(m.data.scene, window(m)) for m in sequence)])
            if (
                self.kind == "跨卷过程"
                and self.lines[target.first - 1].volume == self.lines[target.last - 1].volume
            ):
                gaps.append("未见跨卷")
        elif self.long:
            gaps.append("未见完整过程")
        elif self.kind == "连续场景":
            target = span(
                [
                    area,
                    *[
                        n
                        for n in neighbors
                        if n.last + 1 >= area.first and n.first <= area.last + 1
                    ],
                ]
            )
            if target == area:
                gaps.append("未见接缝")
        elif self.kind == "章节":
            a, b = area.first, area.last
            while a > 1 and self.lines[a - 2].chapter == self.lines[a - 1].chapter:
                a -= 1
            while b < len(self.lines) and self.lines[b].chapter == self.lines[b - 1].chapter:
                b += 1
            full = self.between(a, b)
            if full:
                target = full
            else:
                gaps.append("章界超出范围")
        if not s:
            gaps.append("无完整场景")
        if (self.bounds.first, self.bounds.start) > (1, 0) and target.first == self.bounds.first:
            gaps.append("前文受限")
        if (self.bounds.last, self.bounds.end) < (
            len(self.lines),
            self.lines[-1].length,
        ) and target.last == self.bounds.last:
            gaps.append("后文受限")
        if not steps:
            steps.append(
                Step(
                    w,
                    self.lines[w.first - 1].chapter,
                    quote,
                    self.people.get(s, ()),
                    next(iter(self.events[s]), None),
                    None,
                )
            )
        actions = []
        for scene in scenes:
            names = self.mentions[scene]
            for n, d in self.events[scene].items():
                if sequence and n not in {step.event for step in steps}:
                    continue
                if d.actor in names and (not d.target_name or d.target_name in names):
                    actions.append((n, event_text(d, names)))
        description = "\n".join(filter(None, [overview, *(a[1] for a in actions)]))
        if not description and s:
            description = self.scenes[s].data.occasion
        complete = len(sequence) >= 3 and not gaps
        return Candidate(
            route,
            0,
            *self.release.key,
            self.edition.group,
            self.source.genres,
            target,
            w,
            parent,
            scenes,
            tuple(sorted({p for n in scenes for p in self.people.get(n, ())})),
            tuple(n for n, _ in actions),
            description,
            quote,
            tuple(steps),
            neighbors,
            tuple(dict.fromkeys(gaps)),
            paths + ((f"scene:{s}",) if s else ()),
            complete,
        )
