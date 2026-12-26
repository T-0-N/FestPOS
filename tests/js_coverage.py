"""JS-Abdeckung der Browser-Tests (R115), nur auf Wunsch: Ist FESTPOS_JS_COVERAGE gesetzt (Ordner), misst Chromium in
jeder Seite, welche Teile des JavaScripts liefen (Profiler, «precise coverage»), und legt beim Schliessen des
Kontexts eine JSON-Datei pro Seite in den Ordner. Den Bericht pro Datei macht tools/abdeckung.py. Ohne die Variable
ändert sich nichts (die CI misst nicht)."""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

ENV = "FESTPOS_JS_COVERAGE"


def _start(page, sessions: list) -> None:
    try:
        cdp = page.context.new_cdp_session(page)
        cdp.send("Profiler.enable")
        cdp.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True})
        sessions.append(cdp)
    except Exception:                                      # noqa: BLE001 – Messen darf keinen Test stören
        pass


def _take(sessions: list, out: Path) -> None:
    for cdp in sessions:
        try:
            res = cdp.send("Profiler.takePreciseCoverage")["result"]
        except Exception:                                  # noqa: BLE001 – Seite schon zu
            continue
        keep = [s for s in res if "/static/" in s.get("url", "") or s.get("url", "").endswith(".js")]
        if keep:
            (out / f"{uuid.uuid4().hex}.json").write_text(json.dumps(keep))
    sessions.clear()


class _Context:
    """Kontext wie von Playwright; misst jede neue Seite, schreibt beim Schliessen."""

    def __init__(self, ctx, out: Path):
        self._ctx, self._out, self._sessions = ctx, out, []

    def new_page(self, *a, **kw):
        page = self._ctx.new_page(*a, **kw)
        _start(page, self._sessions)
        return page

    def close(self, *a, **kw):
        _take(self._sessions, self._out)                   # zweimal schliessen: beim zweiten Mal leer
        return self._ctx.close(*a, **kw)

    def __getattr__(self, name):
        return getattr(self._ctx, name)


class _Browser:
    def __init__(self, browser, out: Path):
        self._b, self._out, self._contexts = browser, out, []

    def new_context(self, *a, **kw):
        ctx = _Context(self._b.new_context(*a, **kw), self._out)
        self._contexts.append(ctx)
        return ctx

    def close(self, *a, **kw):
        """Vor dem Browser: die Messung jedes Kontexts schreiben, auch eines, den ein Test offen liess."""
        for ctx in self._contexts:
            _take(ctx._sessions, self._out)
        self._contexts.clear()
        return self._b.close(*a, **kw)

    def new_page(self, *a, **kw):                           # eigener Kontext pro Seite (wie Playwright)
        ctx = self.new_context(*a, **kw)
        page = ctx.new_page()
        orig = page.close

        def close(*x, **y):
            ctx.close()
            return orig(*x, **y) if not page.is_closed() else None
        page.close = close                                   # type: ignore[method-assign]
        return page

    def __getattr__(self, name):
        return getattr(self._b, name)


def wrap(browser):
    """Browser-Fixture: unverändert, ausser FESTPOS_JS_COVERAGE ist gesetzt."""
    d = os.environ.get(ENV)
    if not d:
        return browser
    out = Path(d)
    out.mkdir(parents=True, exist_ok=True)
    return _Browser(browser, out)
