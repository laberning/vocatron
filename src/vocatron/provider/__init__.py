"""The song provider server: an HTTP application for a karaoke party server (ADR-0058).

This layer holds the web part only. It needs the extra ``provider`` (Starlette and uvicorn);
everything that decides lives in ``vocatron.core.provider``. Only this package imports the HTTP
libraries, and the command ``vocatron serve`` imports ``vocatron.provider.serve`` only when it
runs, so every other command works without them.
"""
