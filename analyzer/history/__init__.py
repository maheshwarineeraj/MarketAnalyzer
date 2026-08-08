"""Scan archive: what the scanner saw, and what happened next.

A scan used to be a fact about the current minute. The web server held results
in a dict and the CLI printed them, so a name that survived four sessions
running looked identical to one that appeared this morning, and a scan that
returned nothing looked like a bug rather than a regime.

This keeps every scan. Three things fall out of that:

    compare    what is new, what dropped out, how long a name has held up
    track      forward returns for every setup the scanner emitted, traded
               or not
    analytics  whether the rankings, the A/B gate and the quality score
               actually predicted anything

The third is the reason the other two exist. The journal answers the same
question from real trades, but a few trades a month will not reach a useful
sample for years — `journal.analytics` says so itself and refuses to draw
conclusions below thirty. Every scan emits a handful of setups whether or not
any are taken, and each `Evaluation` already carries its position under *all*
ranking modes, so marking them forward settles empirically what the journal
can only get to eventually.

Nothing here knows about the swing module specifically; it stores what a
`ScanResult` exposes.
"""

from .store import ScanHistory, ScanRecord, SetupRecord

__all__ = ["ScanHistory", "ScanRecord", "SetupRecord"]
