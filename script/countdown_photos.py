#!/usr/bin/env python3

"""Manage the countdown's published encrypted JPEGs and local photo copies."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

register_heif_opener()

ROOT = Path(__file__).resolve().parents[1]
PHOTO_DIR = ROOT / "images" / "countdown"
LOCAL = PHOTO_DIR / "_local"
INBOX = LOCAL / "inbox"
ORIGINALS = LOCAL / "originals"
PENDING = LOCAL / ".pending"
SUPPORTED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff",
    ".avif", ".heic", ".heif",
}
PASSWORD = "obscurity"
SALT = b"my-blog-photo-obfuscation-v1"
ITERATIONS = 100_000
STAGED_PHOTO = re.compile(r"images/countdown/([0-9]{2,})\.enc\Z")


def cipher() -> AESGCM:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=SALT, iterations=ITERATIONS,
    )
    return AESGCM(kdf.derive(PASSWORD.encode("utf-8")))


def encrypt_bytes(jpeg: bytes, aes: AESGCM) -> bytes:
    iv = os.urandom(12)
    return iv + aes.encrypt(iv, jpeg, None)


def decrypt_bytes(payload: bytes, aes: AESGCM) -> bytes:
    if len(payload) < 28:
        raise ValueError("Encrypted file is too short")
    jpeg = aes.decrypt(payload[:12], payload[12:], None)
    with Image.open(BytesIO(jpeg)) as image:
        if image.format != "JPEG":
            raise ValueError("Encrypted content must be a JPEG")
        image.verify()
    return jpeg


def read_photo(path: Path, aes: AESGCM) -> bytes:
    try:
        return decrypt_bytes(path.read_bytes(), aes)
    except (InvalidTag, OSError, ValueError) as error:
        raise ValueError(f"Cannot decrypt or validate {path.name}") from error


def to_jpeg(path: Path, quality: int) -> bytes:
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        if "A" in image.getbands() or "transparency" in image.info:
            image = image.convert("RGBA")
            background = Image.new("RGB", image.size, "white")
            background.paste(image, mask=image.getchannel("A"))
            image = background
        else:
            image = image.convert("RGB")

        # Save pixels into a fresh image to drop EXIF (including GPS) and other metadata.
        clean = Image.new("RGB", image.size)
        clean.paste(image)
        output = BytesIO()
        clean.save(output, format="JPEG", quality=quality, optimize=True, progressive=True)
        return output.getvalue()


def atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, prefix=".", delete=False) as temporary:
        temp_path = Path(temporary.name)
        try:
            temporary.write(data)
            temporary.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def prepare_local() -> None:
    for directory in (INBOX, ORIGINALS, PENDING):
        directory.mkdir(parents=True, exist_ok=True)


@contextmanager
def local_lock():
    """Serialize imports and edits; the OS releases the lock on exit."""
    prepare_local()
    with (LOCAL / ".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("Another countdown photo command is already running") from error
        yield


def encrypted_photos() -> list[Path]:
    paths = list(PHOTO_DIR.glob("*.enc"))
    for path in paths:
        match = STAGED_PHOTO.fullmatch(path.relative_to(ROOT).as_posix())
        if not path.is_file() or not match or path.stem != f"{int(path.stem):02d}":
            raise ValueError(f"Invalid encrypted photo name: {path.name}")
    return sorted(paths, key=lambda path: int(path.stem))


def image_files(directory: Path) -> list[Path]:
    if not directory.exists():
        return []
    return sorted(
        (path for path in directory.iterdir()
         if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS),
        key=lambda path: path.name.casefold(),
    )


def next_slot() -> str:
    paths = encrypted_photos() + image_files(LOCAL) + image_files(ORIGINALS)
    numbers = [int(path.stem) for path in paths if path.stem.isascii() and path.stem.isdecimal()]
    numbers.extend(int(path.stem.split("-")[0]) for path in image_files(PENDING))
    return f"{max(numbers, default=-1) + 1:02d}"


def decrypt_all(aes: AESGCM, overwrite: bool) -> int:
    conflicts = 0
    restored = 0
    for encrypted in encrypted_photos():
        jpeg = read_photo(encrypted, aes)
        preview = LOCAL / f"{encrypted.stem}.jpg"
        if preview.exists():
            if preview.read_bytes() == jpeg:
                continue
            if not overwrite:
                print(f"Local edits in {preview.name}; use encrypt to publish or decrypt --overwrite to restore.")
                conflicts += 1
                continue
        atomic_write(preview, jpeg)
        restored += 1
        print(f"Restored {preview.name}")
    print(f"Restored {restored} photos. Browse {LOCAL.relative_to(ROOT)}.")
    return int(conflicts > 0)


def finish_import(pending: Path, jpeg: bytes, aes: AESGCM) -> None:
    slot, _quality = pending.stem.split("-")
    encrypted = PHOTO_DIR / f"{slot}.enc"
    preview = LOCAL / f"{slot}.jpg"
    archive = ORIGINALS / f"{slot}{pending.suffix}"
    if archive.exists():
        raise ValueError(f"Original archive already exists: {archive.name}")
    if encrypted.exists() and read_photo(encrypted, aes) != jpeg:
        raise ValueError(f"Photo slot already in use: {encrypted.name}")
    if preview.exists() and preview.read_bytes() != jpeg:
        raise ValueError(f"Local photo slot already in use: {preview.name}")

    if not preview.exists():
        atomic_write(preview, jpeg)
    if not encrypted.exists():
        atomic_write(encrypted, encrypt_bytes(jpeg, aes))
    pending.rename(archive)
    print(f"Imported {archive.name} as {encrypted.name}")


def encrypt_all(aes: AESGCM, quality: int) -> int:
    # Finish interrupted imports before assigning any new slots.
    for pending in image_files(PENDING):
        pending_quality = int(pending.stem.split("-")[1])
        finish_import(pending, to_jpeg(pending, pending_quality), aes)

    updated = 0
    for encrypted in encrypted_photos():
        preview = LOCAL / f"{encrypted.stem}.jpg"
        existing = read_photo(encrypted, aes)
        if not preview.exists() or preview.read_bytes() == existing:
            continue
        jpeg = to_jpeg(preview, quality)
        if jpeg != existing:
            atomic_write(encrypted, encrypt_bytes(jpeg, aes))
        atomic_write(preview, jpeg)
        print(f"Updated {encrypted.name}")
        updated += 1

    imported = 0
    failures = 0
    for source in image_files(INBOX):
        try:
            jpeg = to_jpeg(source, quality)
            slot = next_slot()
            pending = PENDING / f"{slot}-{quality}{source.suffix.lower()}"
            source.rename(pending)
            finish_import(pending, jpeg, aes)
            imported += 1
        except (OSError, ValueError) as error:
            print(f"Failed {source.name}: {error}", file=sys.stderr)
            failures += 1

    print(f"Imported {imported}, updated {updated}, total {len(encrypted_photos())} encrypted photos.")
    return int(failures > 0)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def git_paths(*args: str) -> list[str]:
    return [os.fsdecode(path) for path in git(*args).split(b"\0") if path]


def check_staged(aes: AESGCM) -> int:
    tracked = git_paths("ls-files", "-z", "--", "images/countdown/")
    invalid = []
    for path in tracked:
        match = STAGED_PHOTO.fullmatch(path)
        if not match or match[1] != f"{int(match[1]):02d}":
            invalid.append(path)

    changed = git_paths("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT", "--", "images/countdown/")
    for path in changed:
        if path in invalid:
            continue
        try:
            decrypt_bytes(git("show", f":{path}"), aes)
        except (InvalidTag, OSError, ValueError, subprocess.CalledProcessError):
            invalid.append(path)

    for path in invalid:
        print(f"Invalid staged countdown photo: {path}", file=sys.stderr)
    if invalid:
        print("Only authenticated, numbered .enc photos may be committed in images/countdown/.", file=sys.stderr)
    return int(bool(invalid))


def check_local(aes: AESGCM) -> int:
    photos = encrypted_photos()
    edits = 0
    for encrypted in photos:
        jpeg = read_photo(encrypted, aes)
        preview = LOCAL / f"{encrypted.stem}.jpg"
        if preview.exists() and preview.read_bytes() != jpeg:
            print(f"Pending local edit: {preview.name}")
            edits += 1

    pending = len(image_files(INBOX)) + len(image_files(PENDING))
    print(f"Verified {len(photos)} encrypted photos; {pending} imports and {edits} edits pending.")
    return int(bool(pending or edits))


def install_hook() -> int:
    path = ROOT / os.fsdecode(git("rev-parse", "--git-path", "hooks/pre-commit")).strip()
    hook = b'#!/bin/sh\nexec python script/countdown_photos.py check --staged\n'
    if path.exists() and path.read_bytes() != hook:
        raise ValueError(f"A pre-commit hook already exists at {path}; add the staged check to it manually.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(hook)
    path.chmod(0o755)
    print(f"Installed countdown pre-commit hook at {path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    encrypt = commands.add_parser("encrypt", help="Import inbox photos and publish local edits")
    encrypt.add_argument("--quality", type=int, default=90, choices=range(1, 101), metavar="1-100")
    decrypt = commands.add_parser("decrypt", help="Create viewable local JPEG copies")
    decrypt.add_argument("--overwrite", action="store_true", help="Discard conflicting local edits")
    check = commands.add_parser("check", help="Validate encrypted photos and report pending changes")
    check.add_argument("--staged", action="store_true", help="Validate the Git index for pre-commit")
    commands.add_parser("install-hook", help="Install the local Git pre-commit validation hook")
    args = parser.parse_args()

    try:
        if args.command == "install-hook":
            return install_hook()
        aes = cipher()
        if args.command == "encrypt":
            with local_lock():
                return encrypt_all(aes, args.quality)
        if args.command == "decrypt":
            with local_lock():
                return decrypt_all(aes, args.overwrite)
        if args.staged:
            return check_staged(aes)
        return check_local(aes)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
