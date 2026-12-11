"""Songs on request: the waiting line and the hand-over rules (ADR-0060).

Everything here is a pure function on typed models. Making a song, moving files and the library
database are in ``stages`` and ``engines``; the thread that works through the line comes with the
server.
"""
