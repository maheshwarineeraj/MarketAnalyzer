"""Market Analyzer — a modular analysis toolkit for NSE equities.

Layout:

    core/      shared infrastructure — config, market data, indicators, the
               tradeable universe. Anything a second analysis module would
               also need lives here.
    swing/     the swing trading module: market regime, the layered entry
               checks, ranking, position sizing, scanning and reporting.
    journal/   trade log and the performance analytics built on it.
    web/       local dashboard. Its module registry is what the navigation
               renders, so a new analysis module plugs in without touching
               the shell.

Swing trading is the first module, not the whole application.
"""

__version__ = "0.1.0"
__app_name__ = "Market Analyzer"
