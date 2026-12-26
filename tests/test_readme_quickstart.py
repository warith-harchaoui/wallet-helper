"""The first quick-start block runs as written, in both languages.

The DX review of 2026-12-21 found it calling ``call_some_paid_api`` on
``meeting.wav``, neither of which exists: pasted as is, it raised
``NameError`` before showing what the package does. The block now stands on
its own; this test runs it twice against a fresh store and checks the promise
it prints, one real call for three, then none.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_SECTIONS = {"README.md": "## Quick start", "LISEZMOI.md": "## Prise en main rapide"}


@pytest.mark.parametrize("name", sorted(_SECTIONS))
def test_first_block_runs_and_memoizes(name: str, tmp_path: Path) -> None:
    text = (_ROOT / name).read_text(encoding="utf-8")
    start = text.index(_SECTIONS[name])
    code = re.search(r"```python\n(.*?)```", text[start:], flags=re.S).group(1)  # type: ignore[union-attr]
    script = tmp_path / "quickstart.py"
    script.write_text(code, encoding="utf-8")
    env = {"WALLET_HELPER_DIR": str(tmp_path / "store"), "PATH": "", "HOME": str(tmp_path)}
    outputs = [
        subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env=env, timeout=120)
        for _ in range(2)
    ]
    assert [o.returncode for o in outputs] == [0, 0], [o.stderr for o in outputs]
    assert outputs[0].stdout.strip() == "1 real call(s) for 3 calls"
    assert outputs[1].stdout.strip() == "0 real call(s) for 3 calls"
