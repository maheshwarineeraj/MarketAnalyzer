"""Check results, and what happens when a required input is missing.

The spec's third design principle is "fail loud, never silent": a missing field
is a `REJECT_DATA`, never a skipped check. Implemented literally against the
data that exists in a free stack, that rejects every stock forever — five of
the manifest's fourteen fields have no free source, so `R102`, `R104`, `R105`
and `R106` would never have anything to read.

The resolution is not to weaken the principle but to make the exception
explicit and visible. Every check that depends on a suppliable field carries a
policy:

    require   missing input -> REJECT_DATA. The spec's literal behaviour, and
              the default for every check.
    flag      missing input -> the check does not reject, but the stock is
              marked unverified on that rule and the rule id travels with it
              onto the screen and into the journal.
    skip      the check is not evaluated at all, and says so.

`flag` is not "assume it passes". A stock that reaches a setup with an
unverified gate is labelled as such everywhere it appears, and `Verdict.
unverified` is what the UI reads to refuse to present it as a clean pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PASS = "PASS"
REJECT = "REJECT"
REJECT_DATA = "REJECT_DATA"
FLAG = "FLAG"
SKIPPED = "SKIPPED"
UNVERIFIED = "UNVERIFIED"

REQUIRE, POLICY_FLAG, POLICY_SKIP = "require", "flag", "skip"
POLICIES = (REQUIRE, POLICY_FLAG, POLICY_SKIP)

#: Checks whose inputs cannot be fetched and must be supplied. Only these may
#: have their policy relaxed — a policy on a check with a computable input
#: would be a way to switch off a rule that has no excuse for failing.
SUPPLIABLE = ("R102", "R104", "R105", "R106")


@dataclass
class Check:
    """One rule's verdict, with the reading that produced it."""

    id: str
    name: str
    state: str
    value: str = ""
    detail: str = ""
    #: The manifest field that was missing, when the state is REJECT_DATA or
    #: UNVERIFIED. Section 8 step 14 reports on exactly this.
    missing_field: str | None = None
    policy: str | None = None

    @property
    def rejects(self) -> bool:
        return self.state in (REJECT, REJECT_DATA)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "state": self.state,
            "value": self.value, "detail": self.detail,
            "missing_field": self.missing_field, "policy": self.policy,
        }


@dataclass
class Verdict:
    """The accumulated result of running a group of checks over one stock."""

    checks: list[Check] = field(default_factory=list)
    score: int = 0
    size_mult: float = 1.0
    flags: list[str] = field(default_factory=list)

    def add(self, check: Check) -> Check:
        self.checks.append(check)
        return check

    @property
    def rejected(self) -> bool:
        return any(c.rejects for c in self.checks)

    @property
    def rejected_by(self) -> Check | None:
        return next((c for c in self.checks if c.rejects), None)

    @property
    def unverified(self) -> list[Check]:
        """Checks that passed only because their policy allowed them to."""
        return [c for c in self.checks if c.state == UNVERIFIED]

    @property
    def missing_fields(self) -> list[str]:
        seen: list[str] = []
        for c in self.checks:
            if c.missing_field and c.missing_field not in seen:
                seen.append(c.missing_field)
        return seen

    def to_dict(self) -> dict[str, Any]:
        return {
            "checks": [c.to_dict() for c in self.checks],
            "score": self.score,
            "size_mult": self.size_mult,
            "flags": self.flags,
            "rejected": self.rejected,
            "rejected_by": (self.rejected_by.id if self.rejected_by else None),
            "unverified": [c.id for c in self.unverified],
            "missing_fields": self.missing_fields,
        }


def policy_for(rule_id: str, cfg: dict) -> str:
    """The data policy in force for one check.

    Anything outside `SUPPLIABLE` is pinned to `require` whatever the config
    says: those checks read the price feed or the NSE archive, so a missing
    input is a broken fetch and must not be configurable away.
    """
    if rule_id not in SUPPLIABLE:
        return REQUIRE
    configured = ((cfg.get("ipo", {}) or {}).get("data_policy", {}) or {})
    value = str(configured.get(rule_id, REQUIRE)).lower()
    return value if value in POLICIES else REQUIRE


def missing(rule_id: str, name: str, field_name: str, cfg: dict,
            how_to_fix: str = "") -> Check:
    """Build the right Check for a rule whose input is not available.

    One place decides what "missing" means so the three policies cannot drift
    apart between the four checks that use them.
    """
    policy = policy_for(rule_id, cfg)
    tail = f" {how_to_fix}" if how_to_fix else ""
    if policy == POLICY_SKIP:
        return Check(id=rule_id, name=name, state=SKIPPED,
                     value="not evaluated",
                     detail=f"Policy for {rule_id} is 'skip', so this rule was "
                            f"not applied.{tail}",
                     missing_field=field_name, policy=policy)
    if policy == POLICY_FLAG:
        return Check(id=rule_id, name=name, state=UNVERIFIED,
                     value="unverified",
                     detail=f"{field_name} is not available, and the policy for "
                            f"{rule_id} is 'flag' — this rule did not reject, "
                            f"but it also did not pass.{tail}",
                     missing_field=field_name, policy=policy)
    return Check(id=rule_id, name=name, state=REJECT_DATA,
                 value="missing",
                 detail=f"{field_name} is required by {rule_id} and is not "
                        f"available.{tail}",
                 missing_field=field_name, policy=policy)
