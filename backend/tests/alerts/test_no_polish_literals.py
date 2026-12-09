import ast
from pathlib import Path

ALERTS = Path(__file__).resolve().parents[2] / "app" / "alerts"
DIACRITICS = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")


def test_no_polish_string_literal_in_alert_code():
    files = sorted(ALERTS.rglob("*.py"))
    assert files
    offenders = []
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if DIACRITICS & set(node.value):
                    offenders.append(f"{path.relative_to(ALERTS)}:{node.lineno}")
    assert offenders == []
