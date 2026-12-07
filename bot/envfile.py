"""Lê e grava o arquivo .env local preservando comentários e outras linhas."""
from __future__ import annotations

import os
import re
import tempfile

KEY_RE = re.compile(r"^\s*([A-Z0-9_]+)\s*=")


def update_env_file(path: str, values: dict[str, str], template: str | None = None) -> None:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    elif template and os.path.exists(template):
        with open(template, encoding="utf-8") as f:
            lines = f.read().splitlines()
    else:
        lines = []
    pending = dict(values)
    out = []
    for line in lines:
        m = KEY_RE.match(line)
        if m and m.group(1) in pending:
            out.append(f"{m.group(1)}={pending.pop(m.group(1))}")
        else:
            out.append(line)
    out.extend(f"{k}={v}" for k, v in pending.items())
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".env.")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, path)
    os.environ.update(values)
