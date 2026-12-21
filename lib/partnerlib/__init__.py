"""The partner's own state and rules, independent of any model, agent runtime or chat tool.

Everything here is fixed rules over SQLite. Bots call it through bin/partner; timers call it directly.
See docs/PARTNER.md for the objects and docs/PARTNER.md#contracts for what each module may rely on.
"""
