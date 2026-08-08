"""What is worth interrupting you for, and the record of what already was.

Everything else in this project answers a question when asked. That is the
one structural gap the rest of it cannot close: a stop that is hit on Tuesday
is seen on Thursday if Thursday is when you next look, and of all the things
this tool computes, that is the only one where being late costs money rather
than opportunity.

Three parts, deliberately separate:

    rules    turns a position review and a scan comparison into alerts
    store    the log of what has fired, and what has already been delivered
    notify   getting one in front of you when the dashboard is not open

`analyzer watch` runs the first two and hands the result to the third. A
launchd agent runs `analyzer watch` — see `desktop/launchagent.py`.

The bar for an alert is high on purpose. A notification that fires every day
is one you stop reading within a week, at which point the real one is
indistinguishable from the noise it arrived in. Only two things always
qualify: an exit trigger that fired, and a stop that has already been hit.
"""

from .store import Alert, AlertStore
from .rules import evaluate_book, evaluate_scan

__all__ = ["Alert", "AlertStore", "evaluate_book", "evaluate_scan"]
