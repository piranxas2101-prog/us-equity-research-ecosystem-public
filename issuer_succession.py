"""A ticker whose company moved to a new legal entity with a new SEC number (CIK).

The control plane binds each listing to one issuer and refuses another one, because a ticker can also pass to an
unrelated company. NVGS (Navigator Holdings -> Navigator Gas plc) and PBT (Permian Basin Royalty Trust -> PBT Land &
Minerals) failed for that reason every night of December 2026. The new number is accepted only when the SEC index holds
a merger filing (425, S-4, F-4) that names both companies; then the listing gets a second key and the old binding stays
as history. Without such a filing the change is unconfirmed: it is reported, never bound (unknown stays unknown).
"""
from __future__ import annotations

from pathlib import Path
import sqlite3

import research_control_plane


class IssuerChangeUnconfirmed(RuntimeError):
    """The ticker's SEC number changed and no filing connects the two companies."""

    def __init__(self, listing_id: str, previous: list[str], current: str) -> None:
        super().__init__(f"Issuer of {listing_id} changed from {', '.join(previous)} to {current}: "
                         "no merger filing names both")
        self.previous, self.current = previous, current


def _cik(subject_id: str) -> int | None:
    prefix, _, number = str(subject_id).rpartition(":")
    return int(number) if prefix == "sec:cik" and number.isdigit() else None


def shared_merger_filing(registry_db: Path, first: str, second: str) -> str | None:
    """The accession number of a merger filing that names both issuers; None when there is none or it is unknown."""
    a, b = _cik(first), _cik(second)
    if a is None or b is None or a == b or not Path(registry_db).is_file():
        return None
    db = sqlite3.connect(f"{Path(registry_db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        # the index writes the number as text, with or without leading zeros
        forms = [(str(n), f"{n:010d}") for n in (a, b)]
        row = db.execute(
            "SELECT x.accession FROM sec_filing_event x JOIN sec_filing_event y ON y.accession=x.accession "
            "WHERE x.cik IN (?,?) AND y.cik IN (?,?) AND x.category='merger' AND y.category='merger' "
            "ORDER BY x.filed_date DESC, x.accession DESC LIMIT 1", (*forms[0], *forms[1])).fetchone()
    except sqlite3.OperationalError:  # no filing index in this registry: nothing confirms the change
        return None
    finally:
        db.close()
    return str(row[0]) if row else None


def listing_key(conn: sqlite3.Connection, registry_db: Path, listing_id: str, issuer: str) -> str:
    """The key under which ``listing_id`` may be bound to ``issuer``. Reads only; raises IssuerChangeUnconfirmed."""
    research_control_plane.init_schema(conn)
    bound = {str(row[0]): str(row[1]) for row in conn.execute(
        "SELECT alias_subject_id,canonical_subject_id FROM ecosystem_subject_alias "
        "WHERE alias_subject_id=? OR substr(alias_subject_id,1,?)=?",
        (listing_id, len(listing_id) + 1, listing_id + ":"))}
    if bound.get(listing_id, issuer) == issuer:
        return listing_id
    successor = f"{listing_id}:{issuer}"
    if bound.get(successor) == issuer:
        return successor
    previous = sorted(set(bound.values()))
    if any(shared_merger_filing(registry_db, old, issuer) for old in previous):
        return successor
    raise IssuerChangeUnconfirmed(listing_id, previous, issuer)
