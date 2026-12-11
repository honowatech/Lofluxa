"""Chaque module d'entrée s'importe seul, en premier, dans un interpréteur neuf.

Garde-fou de l'intégration V2 : deux importations circulaires (`stock.service` ↔ `availability.service`,
`stock.service` → `planning.versions` → `checking`) n'apparaissaient que dans le worker Celery ou un script,
qui n'importent pas les modules dans le même ordre que l'application.
"""

import pkgutil
import subprocess
import sys
from pathlib import Path

import app

ENTRY_SUFFIXES = (".service", ".router", ".tasks", ".models")


def _entry_modules() -> list[str]:
    names = [m.name for m in pkgutil.walk_packages(app.__path__, "app.")]
    return sorted(n for n in names if n.endswith(ENTRY_SUFFIXES) or n in ("app.worker", "app.main"))


def test_modules_d_entree_importables_seuls():
    backend = Path(app.__file__).parent.parent
    script = (
        "import importlib, sys\n"
        "failed = []\n"
        "for name in sys.argv[1:]:\n"
        "    for loaded in [m for m in sys.modules if m == 'app' or m.startswith('app.')]:\n"
        "        del sys.modules[loaded]\n"
        "    try:\n"
        "        importlib.import_module(name)\n"
        "    except Exception as exc:\n"
        "        failed.append(f'{name}: {exc!r}')\n"
        "print('\\n'.join(failed))\n"
        "sys.exit(1 if failed else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, *_entry_modules()], cwd=backend, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
