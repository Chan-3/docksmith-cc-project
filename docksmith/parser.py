from __future__ import annotations

from pathlib import Path

from docksmith.types import Instruction


SUPPORTED = {"FROM", "WORKDIR", "COPY", "RUN", "ENV", "CMD"}


def parse_build_file(path: Path) -> list[Instruction]:
    instructions: list[Instruction] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(maxsplit=1)
        keyword = parts[0].upper()
        argument = parts[1] if len(parts) > 1 else ""
        if keyword not in SUPPORTED:
            raise ValueError(f"Unsupported instruction '{keyword}' on line {line_no}")
        instructions.append(
            Instruction(keyword=keyword, argument=argument, line_no=line_no, raw=stripped)
        )
    if not instructions:
        raise ValueError("Build file contains no instructions")
    if instructions[0].keyword != "FROM":
        raise ValueError("Build file must begin with FROM")
    return instructions
