"""Jede Aktion, die der Server ins Protokoll schreibt, hat in der Verwaltung einen Text (sonst steht dort der rohe
Code, z.B. «ticket_switch»). Gesucht werden alle Aufrufe von audit(), audit_stmt() und audit_if_changed_stmt() in
app/ mit festem Aktionsnamen (auch «a if x else b»); zusammengesetzte Namen (f"…_{x}") prüfen ihre Vorsilbe."""
from __future__ import annotations

import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
FUNCS = {"audit": 2, "audit_stmt": 1, "audit_if_changed_stmt": 1}       # Position des Aktionsnamens


def _names(node: ast.AST) -> tuple[set[str], set[str]]:
    """Feste Namen und Vorsilben (f-Strings) eines Ausdrucks."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}, set()
    if isinstance(node, ast.IfExp):
        a, pa = _names(node.body)
        b, pb = _names(node.orelse)
        return a | b, pa | pb
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return set(), {str(node.values[0].value)}
    return set(), set()


def server_actions() -> tuple[set[str], set[str]]:
    names: set[str] = set()
    prefixes: set[str] = set()
    for f in (ROOT / "app").rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src)):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            pos = FUNCS.get(fn)
            if pos is None or len(node.args) <= pos:
                continue
            n, p = _names(node.args[pos])
            names |= n
            prefixes |= p
        names |= set(re.findall(r"INSERT INTO audit_log\([^)]*\)\s*\"?\s*f?\"?SELECT \?, \?, '([a-z_]+)'", src))
    return names, prefixes


def admin_actions() -> set[str]:
    js = (ROOT / "static/admin/closing.js").read_text(encoding="utf-8")
    start = js.index("const AUDIT_ACTIONS = {")
    block = js[start:js.index("\n};", start)]
    return set(re.findall(r"\b([a-z][a-z0-9_]*):\s*\"admin\.", block))


def test_every_audit_action_has_a_text():
    names, prefixes = server_actions()
    known = admin_actions()
    assert len(names) > 100, "Suche nach audit()-Aufrufen findet zu wenig – Muster veraltet?"
    missing = sorted(a for a in names if a not in known)
    assert not missing, f"Protokoll-Aktionen ohne Text in static/admin/closing.js AUDIT_ACTIONS: {missing}"
    for p in prefixes:                                   # z.B. f"gast_refund_{action}", f"sec_{kind}"
        assert any(k.startswith(p) for k in known), f"keine Texte für Aktionen «{p}…»"
