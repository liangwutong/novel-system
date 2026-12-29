"""T05. Recheck each actual disclosure. A permission digest is not a W01 approval."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from hashlib import sha256

from novel.core.material import Citation, Domain, Request
from novel.core.material.model import digest
from novel.core.rights import Reader, Receiver, RightsError, Use, authorize
from novel.gateway.probes import lookup, seam
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Compiled
from novel.prompts.compile.materials import visible
from novel.prompts.compile.model import canonical
from novel.prompts.compile.render import display
from novel.prompts.routes import FLASH, allows, archived, independent


class Denied(PermissionError):
    """Only a stable reason may cross the gateway boundary."""


def _require(ok):
    if not ok:
        raise Denied("permission_denied")


@dataclass(frozen=True, slots=True)
class Authority:
    lookup: Callable[[Request, Block, Receiver, str], str | None]
    reader: Reader | None = None

    def check(
        self, request: Request, compiled: Compiled, *, reviewer: Receiver | None = None
    ) -> tuple[str, ...]:
        """Return one current permission pin per displayed block, in display order."""
        return self._pins(request, compiled, reviewer, None)

    def confirm(
        self,
        request: Request,
        compiled: Compiled,
        expected: tuple[str, ...],
        *,
        reviewer: Receiver | None = None,
    ) -> None:
        """Commit fence for a fully checked immutable packet, using local permission ports only."""
        _require(type(expected) is tuple and expected)
        _require(self._pins(request, compiled, reviewer, expected) == expected)

    def _pins(self, request, compiled, reviewer, expected):
        try:
            _require(compiled.request_fingerprint == request.fingerprint)
            if expected is None:
                _validate(request, compiled, reviewer)
            else:
                _require(len(expected) == len(compiled.manifest))
            return self._current(request, compiled, reviewer, expected)
        except RightsError as exc:
            reason = (
                "permission_unavailable"
                if exc.args == ("ledger_unavailable",)
                else "permission_denied"
            )
        except (ValueError, AttributeError, TypeError, KeyError, IndexError, PermissionError):
            reason = "permission_denied"
        except Exception:
            # Never relay the authority's internal diagnostics, references or text.
            reason = "permission_unavailable"
        raise Denied(reason)

    def _current(self, request, packet, reviewer, expected):
        target = packet.receiver
        external = iter(())
        reading = packet.reading
        if reading is not None:
            _require(type(self.reader) is Reader and self.reader.project == request.book_id)
            use = Use(
                self.reader.subject,
                request.book_id,
                packet.purpose,
                reading.use.mode,
                target,
                reviewer,
            )
            if expected is None:
                self.reader.recheck(reading, reading.fingerprint, use)
            else:
                _require(use == reading.use and reading.selections)
                # No reading receipt, package access or parsing in the book transaction.
                grants = tuple(s.grant for s in reading.selections)
                _require(self.reader.authority.require_active(grants) is None)
                now = self.reader.now()
                for item in reading.selections:
                    authorize(item.grant, use, item.bounds, now)
            external = iter(reading.selections)

        def pin(block, receiver):
            value = self.lookup(request, block, receiver, packet.purpose)
            digest(value)
            return value

        pins = []
        for i, block in enumerate(packet.manifest):
            static = block.scope == "tools" or (
                block.scope == "question" and block.text == packet.template.task_question
            )
            if expected is not None and static:
                digest(expected[i])
                pins.append(expected[i])
                continue
            if block.scope == "external":
                pins.append(next(external).grant.fingerprint)
                continue
            current = pin(block, target)
            if reviewer is not None:
                _require(block.audience is None or reviewer.role in block.audience)
                pair = [current, pin(block, reviewer), asdict(reviewer)]
                current = sha256(canonical(pair).encode()).hexdigest()
            pins.append(current)
        return tuple(pins)


def _validate(request, packet, reviewer):
    key = packet.template.key
    target = packet.receiver
    _require(
        type(request) is Request
        and type(packet) is Compiled
        and type(target) is Receiver
        and target.role == key.card
        and (
            allows(key, packet.template.route)
            or lookup.eligible(key, packet.template.route, packet.purpose)
            or seam.is_cut(packet)
        )
        and target.provider == packet.template.route.provider
        and packet.manifest
        and packet.user == "\n".join(display(packet.manifest))
    )
    if reviewer is not None:
        _require(
            type(reviewer) is Receiver
            and reviewer.role == "W01"
            and key.card != "W01"
            and (
                independent(RoundKey("W01"), target.provider, reviewer.provider)
                # Both readers inspect the writer's work in independent requests.
                # Neither authors the text, nor receives any external example.
                or archived()
                and packet.template.route.model != FLASH
                and key in (RoundKey("W06"), RoundKey("W05", "revision"))
                and packet.purpose == "review"
                and packet.reading is None
                and target.provider == reviewer.provider == "deepseek"
            )
        )

    local, sources = [], []
    for block in packet.manifest:
        if block.scope == "external":
            source = block.source
            _require(
                type(source) is Citation
                and source.source.domain is Domain.EXTERNAL
                and source.quote == block.text
            )
            sources.append(source)
        elif type(block.source) is RoundKey:
            _require(block.source == key and block.scope in ("question", "tools", "repair"))
        else:
            local.append(block)
    _require(
        visible(request, key, local, packet.purpose, packet.cutoff, packet.moment) == tuple(local)
    )

    if packet.reading is None:
        _require(not sources and "L08" not in packet.template.parts)
    elif "B04" in packet.template.parts:
        # Repair-block lookup follows the original packet by its fingerprint.
        _require(all(b.scope == "repair" for b in packet.manifest))
    else:
        _require(tuple(sources) == packet.reading.citations)
