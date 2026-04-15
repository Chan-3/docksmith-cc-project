from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Instruction:
    keyword: str
    argument: str
    line_no: int
    raw: str


@dataclass
class ImageConfig:
    env: dict[str, str] = field(default_factory=dict)
    cmd: list[str] | None = None
    working_dir: str = ""


@dataclass
class LayerRecord:
    digest: str
    size: int
    created_by: str


@dataclass
class BuildState:
    base_image: str | None = None
    base_digest: str | None = None
    config: ImageConfig = field(default_factory=ImageConfig)
    layers: list[LayerRecord] = field(default_factory=list)
    last_layer_digest: str | None = None


@dataclass
class BuildOptions:
    tag: str
    context_dir: Path
    file_path: Path
    no_cache: bool = False


@dataclass
class RunOptions:
    image_ref: str
    env_overrides: dict[str, str]
    command_override: list[str] | None
