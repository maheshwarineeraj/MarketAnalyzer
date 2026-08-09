"""Recently-Listed Breakout module — the spec's rules, implemented.

Rule IDs from the specification are carried through the code verbatim (R101,
R303, R605 …) so a reading of the document and a reading of the source can be
checked against each other line by line.
"""

from .lifecycle import EARLY, GRADUATED, LATE, MATURE, TRACKING, State, state_for

__all__ = ["TRACKING", "EARLY", "MATURE", "LATE", "GRADUATED", "State", "state_for"]
