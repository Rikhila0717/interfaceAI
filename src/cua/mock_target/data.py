"""In-memory seed data for the mock legacy servicing console (spec FR-047, N2): fabricated
member records only — no real individuals, no real institutions, no database."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MemberRecord:
    member_id: str
    name: str
    savings_balance: str
    checking_balance: str


_SEED_MEMBERS: dict[str, MemberRecord] = {
    "12345": MemberRecord(
        member_id="12345",
        name="Jordan Rivera",
        savings_balance="4,231.09",
        checking_balance="812.44",
    ),
    "67890": MemberRecord(
        member_id="67890",
        name="Casey Nguyen",
        savings_balance="15,002.50",
        checking_balance="220.10",
    ),
    "24680": MemberRecord(
        member_id="24680",
        name="Riley Thompson",
        savings_balance="998.00",
        checking_balance="45.12",
    ),
}


def get_member(member_id: str) -> MemberRecord | None:
    return _SEED_MEMBERS.get(member_id)
