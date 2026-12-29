"""Smith–Waterman on preselected, bounded event windows, in one order at a time."""

from dataclasses import dataclass


@dataclass(slots=True)
class Region:
    first: int
    last: int
    start: int
    end: int
    pairs: set[tuple[int, int]]

    def overlaps(self, other):
        return (
            self.first <= other.last
            and other.first <= self.last
            and self.start <= other.end
            and other.start <= self.end
        )

    def join(self, other):
        self.first = min(self.first, other.first)
        self.last = max(self.last, other.last)
        self.start = min(self.start, other.start)
        self.end = max(self.end, other.end)
        self.pairs.update(other.pairs)


def regions(gains):
    """Indices are zero based and inclusive. Only positive diagonals propose role links."""
    n, m = len(gains), len(gains[0])
    scores = [[0.0] * (m + 2) for _ in range(n + 2)]
    arrows = [bytearray(m + 1) for _ in range(n + 1)]
    for i, values in enumerate(gains, 1):
        for j, gain in enumerate(values, 1):
            diagonal = scores[i - 1][j - 1] + gain
            up = scores[i - 1][j] - 0.1
            across = scores[i][j - 1] - 0.1
            value = scores[i][j] = max(0.0, diagonal, up, across)
            if value > 0:
                arrows[i][j] = 1 if value == diagonal else 2 if value == up else 3
    peaks = []
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            score = scores[i][j]
            if (
                arrows[i][j] == 1
                and score > scores[i - 1][j - 1]
                and score >= max(scores[i + 1][j], scores[i][j + 1], scores[i + 1][j + 1])
            ):
                peaks.append((score, i, j))
    results = []
    traced = set()
    for _, row, col in sorted(peaks, reverse=True):
        if (row, col) in traced:
            continue
        pairs = set()
        i, j = row, col
        while direction := arrows[i][j]:
            traced.add((i, j))
            if direction == 1 and scores[i][j] > scores[i - 1][j - 1]:
                pairs.add((i - 1, j - 1))
            if direction in (1, 2):
                i -= 1
            if direction in (1, 3):
                j -= 1
        region = Region(i, row - 1, j, col - 1, pairs)
        while other := next((r for r in results if region.overlaps(r)), None):
            region.join(other)
            results.remove(other)
        results.append(region)
    return sorted(results, key=lambda r: (r.first, r.start))
