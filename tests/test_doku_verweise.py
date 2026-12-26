"""tools/doku_verweise.py: «siehe …» in der Doku zeigt auf eine Überschrift oder einen fetten Absatz-Titel."""
import importlib.util
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("doku_verweise", ROOT / "tools" / "doku_verweise.py")
assert _spec and _spec.loader
dv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dv)


def test_repo_docs_have_no_broken_section_refs():
    assert dv.broken() == []


def test_broken_ref_is_reported(tmp_path):
    (tmp_path / "deploy").mkdir()
    (tmp_path / "README.md").write_text("# Titel\n\n## Netz umziehen\n\n**Drucker-Netz:** Text\n", encoding="utf-8")
    (tmp_path / "deploy" / "ANLEITUNG.md").write_text(
        "siehe „Netz umziehen“, Abschnitt «drucker-netz», siehe «Gibt es nicht»\n", encoding="utf-8")
    assert dv.broken(tmp_path) == ["deploy/ANLEITUNG.md:1: «Gibt es nicht»"]


def test_bold_inside_the_ref_is_no_target(tmp_path):
    """«Siehe «**X**»» darf sich nicht selbst als Ziel finden; ein fetter Absatz-Titel bleibt eines."""
    (tmp_path / "README.md").write_text("Siehe «**Nicht vorhanden**».\n", encoding="utf-8")
    assert dv.broken(tmp_path) == ["README.md:1: «**Nicht vorhanden**»"]
    (tmp_path / "README.md").write_text("Siehe «Nicht vorhanden».\n\nDas ist **Nicht vorhanden** hier.\n", encoding="utf-8")
    assert dv.broken(tmp_path) == ["README.md:1: «Nicht vorhanden»"]                  # fett mitten im Satz: kein Ziel
    (tmp_path / "README.md").write_text("Siehe «**Vorhanden**», siehe «Liste», siehe «Zelle».\n\n**Vorhanden:** Text\n"
                                        "- **Liste:** Text\n| **Zelle** | Text |\n", encoding="utf-8")
    assert dv.broken(tmp_path) == []



def test_partial_title_needs_word_boundaries(tmp_path):
    """«Test» darf nicht in «Protest» oder «Testlauf» stecken; «Test:» und «Test-Drucker» passen."""
    (tmp_path / "README.md").write_text("Siehe «Test».\n\n# Protest\n\n## Testlauf\n", encoding="utf-8")
    assert dv.broken(tmp_path) == ["README.md:1: «Test»"]
    (tmp_path / "README.md").write_text("Siehe «Test», siehe «Netz».\n\n**Test:** Text\n\n## Netz-Umzug\n", encoding="utf-8")
    assert dv.broken(tmp_path) == []

def _struktur(top: str) -> str:
    """Block «top/» unter «## Projektstruktur» im README (bis zur nächsten Zeile ohne Einzug)."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    blk = text[text.index("## Projektstruktur"):text.index("## API (Auszug)")].split("\n")
    start = next(i for i, line in enumerate(blk) if line.startswith(top + "/"))
    out = []
    for line in blk[start + 1:]:
        if re.match(r"^\S", line):
            break
        out.append(line)
    return "\n".join(out)


def test_readme_structure_lists_every_app_and_deploy_file():
    """Jede Datei in app/ und deploy/ steht in der Projektstruktur (Unterordner: der Ordnername genügt)."""
    files = subprocess.run(["git", "ls-files", "app", "deploy"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    assert files
    missing = []
    for f in files:
        top, rest = f.split("/", 1)
        name = rest.split("/")[0]
        if name == "__init__.py":
            continue
        if not re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", _struktur(top)):
            missing.append(f)
    assert missing == [], "in README.md › Projektstruktur nachtragen: " + ", ".join(missing)


def test_project_key_fingerprint_is_published():
    """Der Fingerabdruck des Projekt-Schlüssels steht in README und SECURITY.md und passt zur Datei."""
    spec = importlib.util.spec_from_file_location("image_pruefen", ROOT / "tools" / "image_pruefen.py")
    assert spec and spec.loader
    ip = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ip)
    key = ip.parse_key(ROOT / "deploy" / "festpos-update-projekt.pub")
    assert key
    fp = ip.fingerprint(key[1])
    assert fp.startswith("SHA256:") and len(fp) == 50
    for doc in ("README.md", "SECURITY.md"):
        assert f"`{fp}`" in (ROOT / doc).read_text(encoding="utf-8"), doc
