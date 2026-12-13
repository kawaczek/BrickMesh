"""Aktualizacja z GitHuba musi pobierać wszystkie moduły aplikacji.

Regresja 2026-12-11: brak modułów na liście wyłożył start bety.
Po merge bety do main lista stabilna (main) też musi je zawierać.
"""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _update_file_lists():
    tree = ast.parse((ROOT / "brickmesh.py").read_text(encoding="utf-8"))
    beta_extra = None
    base_files = None
    always_extra = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "BETA_EXTRA_FILES":
                    beta_extra = ast.literal_eval(node.value)
                if isinstance(target, ast.Name) and target.id == "files":
                    try:
                        base_files = ast.literal_eval(node.value)
                    except Exception:
                        pass
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.BinOp):
            src = ast.dump(node.value)
            if "BETA_EXTRA_FILES" in src:
                always_extra = True
    return base_files, beta_extra, always_extra


def test_update_list_covers_all_modules():
    base_files, beta_extra, always_extra = _update_file_lists()
    assert base_files and beta_extra
    assert always_extra, "BETA_EXTRA_FILES musi być dokładane zawsze (też dla main)"
    downloaded = set(base_files) | set(beta_extra)
    modules = {p.name for p in ROOT.glob("brickmesh_*.py")} | {
        "brickmesh.py",
        "usb_cdc_serial.py",
    }
    missing = modules - downloaded
    assert not missing, f"moduły poza listą aktualizacji: {sorted(missing)}"
    assert "brickmesh_asyncio_fix.py" in downloaded
