from __future__ import annotations

import io
import os
import shutil
import tarfile
import tempfile
from pathlib import Path

from docksmith.types import LayerRecord
from docksmith.utils import canonical_json_bytes, dump_json, ensure_dir, load_json, sha256_bytes, utc_now


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.images_dir = ensure_dir(root / "images")
        self.layers_dir = ensure_dir(root / "layers")
        self.cache_dir = ensure_dir(root / "cache")
        self.bases_dir = ensure_dir(root / "bases")
        self.build_roots_dir = ensure_dir(root / "build_roots")
        self.run_roots_dir = ensure_dir(root / "run_roots")

    def image_path(self, name: str, tag: str) -> Path:
        return self.images_dir / f"{name}_{tag}.json"

    def cache_path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def layer_path(self, digest: str) -> Path:
        return self.layers_dir / f"{digest.replace(':', '_')}.tar"

    def base_root(self, base_ref: str) -> Path:
        return self.bases_dir / base_ref.replace(":", "_")

    def save_image(self, manifest: dict) -> None:
        dump_json(self.image_path(manifest["name"], manifest["tag"]), manifest)

    def try_load_image(self, image_ref: str) -> dict | None:
        name, tag = split_image_ref(image_ref)
        path = self.image_path(name, tag)
        if not path.exists():
            return None
        return load_json(path)

    def load_image(self, image_ref: str) -> dict:
        manifest = self.try_load_image(image_ref)
        if manifest is None:
            raise FileNotFoundError(f"Image '{image_ref}' not found in the local store")
        return manifest

    def list_images(self) -> list[dict]:
        return [load_json(path) for path in sorted(self.images_dir.glob("*.json"))]

    def remove_image(self, image_ref: str) -> None:
        manifest = self.load_image(image_ref)
        self.image_path(manifest["name"], manifest["tag"]).unlink(missing_ok=True)
        for layer in manifest.get("layers", []):
            self.layer_path(layer["digest"]).unlink(missing_ok=True)

    def write_cache(self, key: str, payload: dict) -> None:
        dump_json(self.cache_path(key), payload)

    def read_cache(self, key: str) -> dict | None:
        path = self.cache_path(key)
        if not path.exists():
            return None
        return load_json(path)

    def import_base_rootfs(self, image_ref: str, rootfs_dir: Path) -> dict:
        if not rootfs_dir.exists():
            raise FileNotFoundError(f"Base rootfs '{rootfs_dir}' does not exist")
        layer = self.write_layer_from_dir(rootfs_dir, f"IMPORTED ROOTFS {image_ref}")
        name, tag = split_image_ref(image_ref)
        manifest = {
            "name": name,
            "tag": tag,
            "digest": "",
            "created": utc_now(),
            "config": {"env": {}, "cmd": None, "working_dir": ""},
            "layers": [
                {"digest": layer.digest, "size": layer.size, "created_by": layer.created_by}
            ],
        }
        manifest["digest"] = compute_manifest_digest(manifest)
        self.save_image(manifest)
        return manifest

    def write_layer_from_dir(self, source_dir: Path, created_by: str) -> LayerRecord:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".tar") as temp_file:
            temp_tar = Path(temp_file.name)
        try:
            with tarfile.open(temp_tar, "w") as archive:
                for item in sorted(source_dir.rglob("*"), key=lambda path: path.relative_to(source_dir).as_posix()):
                    add_path_to_tar(archive, item, source_dir)
            data = temp_tar.read_bytes()
            digest = sha256_bytes(data)
            final_path = self.layer_path(digest)
            if not final_path.exists():
                shutil.move(str(temp_tar), final_path)
            size = final_path.stat().st_size
            return LayerRecord(digest=digest, size=size, created_by=created_by)
        finally:
            if temp_tar.exists():
                temp_tar.unlink()

    def extract_layers(self, layers: list[dict] | list[LayerRecord], target_dir: Path) -> None:
        ensure_dir(target_dir)
        for layer in layers:
            digest = layer["digest"] if isinstance(layer, dict) else layer.digest
            layer_path = self.layer_path(digest)
            if not layer_path.exists():
                raise FileNotFoundError(f"Layer '{digest}' is missing from disk")
            with tarfile.open(layer_path, "r") as archive:
                for member in archive.getmembers():
                    extract_member(target_dir, archive, member)

    def fresh_build_root(self) -> Path:
        path = self.build_roots_dir / next_temp_name()
        ensure_dir(path)
        return path

    def fresh_run_root(self) -> Path:
        path = self.run_roots_dir / next_temp_name()
        ensure_dir(path)
        return path

    def cleanup_root(self, path: Path) -> None:
        if path.exists():
            shutil.rmtree(path)


def add_path_to_tar(archive: tarfile.TarFile, item: Path, root: Path) -> None:
    name = item.relative_to(root).as_posix()
    if not name:
        return
    if item.is_symlink():
        info = tarfile.TarInfo(name)
        info.type = tarfile.SYMTYPE
        info.linkname = os.readlink(item)
        info.mode = 0o777
        info.mtime = 0
        info.uid = 0
        info.gid = 0
        info.uname = ""
        info.gname = ""
        archive.addfile(info)
        return
    if item.is_dir():
        info = tarfile.TarInfo(f"{name}/")
        info.type = tarfile.DIRTYPE
        info.mode = item.stat().st_mode & 0o777
        info.mtime = 0
        info.uid = 0
        info.gid = 0
        info.uname = ""
        info.gname = ""
        archive.addfile(info)
        return
    info = tarfile.TarInfo(name)
    info.size = item.stat().st_size
    info.mode = item.stat().st_mode & 0o777
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    with item.open("rb") as handle:
        archive.addfile(info, handle)


def extract_member(target_dir: Path, archive: tarfile.TarFile, member: tarfile.TarInfo) -> None:
    name = member.name.rstrip("/")
    if not name:
        return
    destination = safe_extract_path(target_dir, name)
    if destination.name.startswith(".wh."):
        target = destination.with_name(destination.name[4:])
        remove_existing(target)
        return
    if member.isdir():
        if destination.exists() and not destination.is_dir():
            remove_existing(destination)
        destination.mkdir(parents=True, exist_ok=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    remove_existing(destination)
    if member.issym():
        os.symlink(member.linkname, destination)
        return
    source = archive.extractfile(member)
    if source is None:
        return
    with destination.open("wb") as handle:
        shutil.copyfileobj(source, handle)
    os.chmod(destination, member.mode or 0o644)


def safe_extract_path(root: Path, member_name: str) -> Path:
    destination = (root / member_name).resolve()
    root_resolved = root.resolve()
    if os.path.commonpath([str(root_resolved), str(destination)]) != str(root_resolved):
        raise ValueError(f"Unsafe tar entry '{member_name}'")
    return destination


def remove_existing(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def compute_manifest_digest(manifest: dict) -> str:
    canonical = dict(manifest)
    canonical["digest"] = ""
    return sha256_bytes(canonical_json_bytes(canonical))


def split_image_ref(image_ref: str) -> tuple[str, str]:
    if ":" not in image_ref:
        raise ValueError("Image reference must be in the form name:tag")
    return image_ref.split(":", 1)


def next_temp_name() -> str:
    return next(tempfile._get_candidate_names())
