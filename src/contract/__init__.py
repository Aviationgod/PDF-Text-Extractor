"""AI Mode: judge whether keywords are used as contract terms.

The extractor still finds every occurrence. This package rebuilds the clause
around each one, sets obvious non-terms aside by rule, and asks a model about
each remaining clause once.
"""
