from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from docksmith.storage import Store
from docksmith.types import RunOptions


def effective_workdir(working_dir: str | None) -> str:
    return working_dir or "/"


def run_isolated_command(rootfs: Path, workdir: str, env: dict[str, str], command: list[str]) -> int:
    script = (
        "import json, os, subprocess; "
        f"root={str(rootfs)!r}; "
        f"cmd=json.loads({json.dumps(command)!r}); "
        f"env=json.loads({json.dumps(env)!r}); "
        f"workdir={workdir!r}; "
        "os.chroot(root); os.chdir(workdir); "
        "proc=subprocess.run(cmd, env=env); "
        "raise SystemExit(proc.returncode)"
    )
    proc = subprocess.run([sys.executable, "-c", script])
    return proc.returncode


def run_container(store: Store, options: RunOptions) -> int:
    manifest = store.load_image(options.image_ref)
    command = options.command_override or manifest["config"].get("cmd")
    if not command:
        raise ValueError("No CMD is defined in the image and no runtime command override was provided")

    rootfs = store.fresh_run_root()
    try:
        store.extract_layers(manifest["layers"], rootfs)
        env = {"PATH": "/usr/bin:/bin"}
        env.update(manifest["config"].get("env", {}))
        env.update(options.env_overrides)
        workdir = effective_workdir(manifest["config"].get("working_dir"))
        exit_code = run_isolated_command(rootfs, workdir, env, command)
        print(f"Container exited with code {exit_code}")
        return exit_code
    finally:
        store.cleanup_root(rootfs)
