from __future__ import annotations

import argparse
from pathlib import Path

from docksmith.builder import build_image
from docksmith.runtime import run_container
from docksmith.storage import Store
from docksmith.types import BuildOptions, RunOptions
from docksmith.utils import short_digest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="docksmith")
    parser.add_argument(
        "--store-root",
        default=".docksmith",
        help="Directory used to store images, layers, cache, and temp roots",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    build = subparsers.add_parser("build")
    build.add_argument("-t", "--tag", required=True)
    build.add_argument("-f", "--file", default="Docksmithfile")
    build.add_argument("--no-cache", action="store_true")
    build.add_argument("context")

    subparsers.add_parser("images")

    rmi = subparsers.add_parser("rmi")
    rmi.add_argument("image_ref")

    run = subparsers.add_parser("run")
    run.add_argument("-e", "--env", action="append", default=[])
    run.add_argument("image_ref")
    run.add_argument("cmd_override", nargs=argparse.REMAINDER)

    import_base = subparsers.add_parser("import-base")
    import_base.add_argument("image_ref")
    import_base.add_argument("rootfs_dir")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store = Store(Path(args.store_root).resolve())

    if args.subcommand == "build":
        build_image(
            store,
            BuildOptions(
                tag=args.tag,
                context_dir=Path(args.context).resolve(),
                file_path=(Path(args.context) / args.file).resolve(),
                no_cache=args.no_cache,
            ),
        )
        return 0

    if args.subcommand == "images":
        images = store.list_images()
        if not images:
            print("No images found")
            return 0
        print(f"{'NAME':20} {'TAG':15} {'IMAGE ID':15} CREATED")
        for manifest in images:
            print(
                f"{manifest['name']:20} {manifest['tag']:15} "
                f"{short_digest(manifest['digest']):15} {manifest['created']}"
            )
        return 0

    if args.subcommand == "rmi":
        store.remove_image(args.image_ref)
        print(f"Removed {args.image_ref}")
        return 0

    if args.subcommand == "run":
        overrides = dict(parse_env_item(item) for item in args.env)
        command_override = args.cmd_override or None
        return run_container(
            store,
            RunOptions(
                image_ref=args.image_ref,
                env_overrides=overrides,
                command_override=command_override,
            ),
        )

    if args.subcommand == "import-base":
        manifest = store.import_base_rootfs(args.image_ref, Path(args.rootfs_dir).resolve())
        print(f"Imported {args.image_ref} as {manifest['digest']}")
        return 0

    parser.error(f"Unknown command {args.subcommand}")
    return 1


def parse_env_item(text: str) -> tuple[str, str]:
    if "=" not in text:
        raise ValueError("Environment overrides must use KEY=VALUE syntax")
    return text.split("=", 1)
