from __future__ import annotations

import glob
import json
import os
import shutil
import time
from pathlib import Path

from docksmith.parser import parse_build_file
from docksmith.runtime import effective_workdir, run_isolated_command
from docksmith.storage import Store, compute_manifest_digest
from docksmith.types import BuildOptions, BuildState, Instruction, LayerRecord
from docksmith.utils import sha256_bytes, sha256_text, stable_env_pairs, utc_now


def build_image(store: Store, options: BuildOptions) -> dict:
    total_started = time.perf_counter()
    instructions = parse_build_file(options.file_path)
    state = BuildState()
    existing_manifest = store.try_load_image(options.tag)
    all_layer_steps_hit = True
    cascade_miss = options.no_cache

    for step_index, instruction in enumerate(instructions, start=1):
        print(f"Step {step_index}/{len(instructions)}: {instruction.raw}")

        if instruction.keyword == "FROM":
            base_manifest = store.load_image(instruction.argument)
            state.base_image = instruction.argument
            state.base_digest = base_manifest["digest"]
            state.layers = [layer_from_dict(layer) for layer in base_manifest.get("layers", [])]
            state.last_layer_digest = None
            continue

        if instruction.keyword == "WORKDIR":
            state.config.working_dir = normalize_container_path(instruction.argument)
            print("  config updated")
            continue

        if instruction.keyword == "ENV":
            key, value = parse_env(instruction.argument)
            state.config.env[key] = value
            print("  config updated")
            continue

        if instruction.keyword == "CMD":
            state.config.cmd = parse_cmd(instruction.argument)
            print("  config updated")
            continue

        step_started = time.perf_counter()
        cache_key = compute_cache_key(state, instruction, options.context_dir)
        cached = None
        if not options.no_cache and not cascade_miss:
            cached = store.read_cache(cache_key)

        if cached and store.layer_path(cached["layer"]["digest"]).exists():
            layer = layer_from_dict(cached["layer"])
            state.layers.append(layer)
            state.last_layer_digest = layer.digest
            print(f"  CACHE HIT {time.perf_counter() - step_started:.3f}s")
            continue

        all_layer_steps_hit = False
        cascade_miss = True
        if instruction.keyword == "COPY":
            layer = execute_copy(store, state, instruction, options.context_dir)
        elif instruction.keyword == "RUN":
            layer = execute_run(store, state, instruction)
        else:
            raise ValueError(f"Unsupported build step {instruction.keyword}")

        state.layers.append(layer)
        state.last_layer_digest = layer.digest
        if not options.no_cache:
            store.write_cache(
                cache_key,
                {
                    "layer": {
                        "digest": layer.digest,
                        "size": layer.size,
                        "created_by": layer.created_by,
                    }
                },
            )
        print(f"  CACHE MISS {time.perf_counter() - step_started:.3f}s")

    manifest = create_manifest(options.tag, state, existing_manifest, all_layer_steps_hit)
    store.save_image(manifest)
    print(f"Successfully built {manifest['digest']}")
    print(f"Successfully tagged {options.tag}")
    print(f"Build completed in {time.perf_counter() - total_started:.3f}s")
    return manifest


def execute_copy(store: Store, state: BuildState, instruction: Instruction, context_dir: Path) -> LayerRecord:
    sources, destination = resolve_copy_sources(instruction.argument, context_dir)
    layer_root = store.fresh_build_root()
    try:
        for source in sources:
            copy_source_into_layer(source, destination, context_dir, layer_root)
        ensure_workdir(layer_root, state.config.working_dir)
        return store.write_layer_from_dir(layer_root, instruction.raw)
    finally:
        store.cleanup_root(layer_root)


def execute_run(store: Store, state: BuildState, instruction: Instruction) -> LayerRecord:
    before_root = store.fresh_build_root()
    after_root = store.fresh_build_root()
    diff_root = store.fresh_build_root()
    try:
        store.extract_layers(state.layers, before_root)
        ensure_workdir(before_root, state.config.working_dir)
        shutil.copytree(before_root, after_root, dirs_exist_ok=True, symlinks=True)
        ensure_workdir(after_root, state.config.working_dir)

        env = build_process_env(state.config.env)
        result = run_isolated_command(
            rootfs=after_root,
            workdir=effective_workdir(state.config.working_dir),
            env=env,
            command=["/bin/sh", "-lc", instruction.argument],
        )
        if result != 0:
            raise RuntimeError(f"RUN step failed with exit code {result}")

        collect_layer_delta(before_root, after_root, diff_root)
        return store.write_layer_from_dir(diff_root, instruction.raw)
    finally:
        store.cleanup_root(before_root)
        store.cleanup_root(after_root)
        store.cleanup_root(diff_root)


def create_manifest(
    image_ref: str,
    state: BuildState,
    existing_manifest: dict | None,
    all_layer_steps_hit: bool,
) -> dict:
    name, tag = image_ref.split(":", 1)
    created = existing_manifest["created"] if existing_manifest and all_layer_steps_hit else utc_now()
    manifest = {
        "name": name,
        "tag": tag,
        "digest": "",
        "created": created,
        "config": {
            "env": dict(sorted(state.config.env.items())),
            "cmd": state.config.cmd,
            "working_dir": state.config.working_dir,
        },
        "layers": [
            {"digest": layer.digest, "size": layer.size, "created_by": layer.created_by}
            for layer in state.layers
        ],
    }
    manifest["digest"] = compute_manifest_digest(manifest)
    return manifest


def compute_cache_key(state: BuildState, instruction: Instruction, context_dir: Path) -> str:
    payload = {
        "previous_layer": state.last_layer_digest or state.base_digest or "",
        "instruction": instruction.raw,
        "working_dir": state.config.working_dir,
        "env": stable_env_pairs(state.config.env),
    }
    if instruction.keyword == "COPY":
        payload["copy_hash"] = compute_copy_source_hash(instruction.argument, context_dir)
    return sha256_text(json.dumps(payload, sort_keys=True, separators=(",", ":"))).split(":", 1)[1]


def compute_copy_source_hash(argument: str, context_dir: Path) -> str:
    sources, _destination = resolve_copy_sources(argument, context_dir)
    file_bytes: list[bytes] = []
    for source in sorted(sources, key=lambda path: str(path.relative_to(context_dir)).replace("\\", "/")):
        if source.is_dir():
            for nested in sorted(source.rglob("*")):
                if nested.is_file():
                    file_bytes.append(nested.read_bytes())
        elif source.is_file():
            file_bytes.append(source.read_bytes())
    return sha256_bytes(b"".join(file_bytes))


def resolve_copy_sources(argument: str, context_dir: Path) -> tuple[list[Path], str]:
    parts = argument.split()
    if len(parts) != 2:
        raise ValueError("COPY requires exactly two arguments: SRC DEST")
    src_pattern, destination = parts
    matched = sorted(
        Path(path).resolve() for path in glob.glob(str(context_dir / src_pattern), recursive=True)
    )
    if not matched:
        raise FileNotFoundError(f"COPY source '{src_pattern}' did not match any files")
    for source in matched:
        if context_dir.resolve() not in source.parents and source != context_dir.resolve():
            raise ValueError(f"COPY source '{source}' escapes the build context")
    return matched, destination


def copy_source_into_layer(source: Path, destination: str, context_dir: Path, layer_root: Path) -> None:
    dest_is_dir = destination.endswith("/")
    source_name = source.name
    if source.is_dir():
        target_base = layer_root / normalize_container_path(destination).lstrip("/")
        for item in sorted(source.rglob("*")):
            relative = item.relative_to(source)
            target = target_base / relative
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
        return
    if dest_is_dir:
        target = layer_root / normalize_container_path(f"{destination}/{source_name}").lstrip("/")
    else:
        target = layer_root / normalize_container_path(destination).lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def collect_layer_delta(before_root: Path, after_root: Path, diff_root: Path) -> None:
    before_map = snapshot_tree(before_root)
    after_map = snapshot_tree(after_root)

    for relative, digest in after_map.items():
        if before_map.get(relative) == digest:
            continue
        copy_entry(after_root / relative, diff_root / relative)

    for relative in sorted(before_map):
        if relative in after_map:
            continue
        whiteout = diff_root / relative.parent / f".wh.{relative.name}"
        whiteout.parent.mkdir(parents=True, exist_ok=True)
        whiteout.write_bytes(b"")


def snapshot_tree(root: Path) -> dict[Path, str]:
    mapping: dict[Path, str] = {}
    for item in sorted(root.rglob("*"), key=lambda path: path.relative_to(root).as_posix()):
        relative = item.relative_to(root)
        if item.is_symlink():
            mapping[relative] = sha256_text(os.readlink(item))
        elif item.is_file():
            mapping[relative] = sha256_bytes(item.read_bytes())
        else:
            mapping[relative] = "dir"
    return mapping


def copy_entry(source: Path, target: Path) -> None:
    if source.is_symlink():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.unlink(missing_ok=True)
        os.symlink(os.readlink(source), target)
        return
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def build_process_env(image_env: dict[str, str]) -> dict[str, str]:
    env = {"PATH": "/usr/bin:/bin"}
    env.update(image_env)
    return env


def ensure_workdir(rootfs: Path, working_dir: str) -> None:
    if not working_dir:
        return
    (rootfs / effective_workdir(working_dir).lstrip("/")).mkdir(parents=True, exist_ok=True)


def parse_env(argument: str) -> tuple[str, str]:
    if "=" not in argument:
        raise ValueError("ENV requires KEY=VALUE syntax")
    return argument.split("=", 1)


def parse_cmd(argument: str) -> list[str]:
    value = json.loads(argument)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("CMD must use JSON array form, for example CMD [\"python3\", \"app.py\"]")
    return value


def normalize_container_path(path: str) -> str:
    clean = "/" + path.strip().lstrip("/")
    while "//" in clean:
        clean = clean.replace("//", "/")
    return clean


def layer_from_dict(payload: dict) -> LayerRecord:
    return LayerRecord(
        digest=payload["digest"],
        size=payload["size"],
        created_by=payload["created_by"],
    )
