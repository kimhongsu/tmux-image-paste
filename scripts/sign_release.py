#!/usr/bin/env python3
"""Create the release signing key and sign latest.json."""

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import sys
from pathlib import Path

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    sys.exit("cryptography package가 필요합니다: poetry sync --only dev")

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(0|[1-9]\d*)"
IDENTIFIER = r"(0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(-{IDENTIFIER}(\.{IDENTIFIER})*)?", re.ASCII)


def outside_repo(value):
    path = Path(value).expanduser().resolve()
    if path.is_relative_to(ROOT) or any((parent / ".git").exists() for parent in path.parents):
        raise argparse.ArgumentTypeError("비밀 key는 git repo 밖에 두어야 합니다")
    return path


def version(value):
    if not VERSION.fullmatch(value):
        raise argparse.ArgumentTypeError("버전은 0.3.0 형식이어야 합니다")
    return value


def https_url(value):
    if not re.fullmatch(r"https://[^\s/]+(/\S*)?", value):
        raise argparse.ArgumentTypeError("https:// 주소여야 합니다")
    return value


def release_file(value):
    platform, separator, name = value.partition("=")
    # OS, optional package format, CPU: windows-x86_64, linux-arch-x86_64.
    if not separator or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)?-[a-z0-9_]+", platform):
        raise argparse.ArgumentTypeError("windows-x86_64=<파일 경로> 형식이어야 합니다")
    path = Path(name)
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"파일이 없습니다: {path}")
    # GitHub renames assets with other characters, which would break the URL.
    if not re.fullmatch(r"[A-Za-z0-9._-]+", path.name):
        raise argparse.ArgumentTypeError(
            f"파일 이름에는 영문, 숫자, '.', '_', '-'만 쓸 수 있습니다: {path.name}"
        )
    return platform, path


def keygen(args):
    if args.out.exists():
        sys.exit(f"이미 파일이 있어 덮어쓰지 않습니다: {args.out}")
    passphrase = getpass.getpass("비밀 key의 passphrase (비우면 암호화하지 않음): ")
    if getpass.getpass("passphrase 다시 입력: ") != passphrase:
        sys.exit("passphrase가 서로 다릅니다")
    private = Ed25519PrivateKey.generate()
    encryption = (
        serialization.BestAvailableEncryption(passphrase.encode())
        if passphrase
        else serialization.NoEncryption()
    )
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
    )
    try:
        descriptor = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as error:
        sys.exit(f"비밀 key를 저장하지 못했습니다: {error}")
    with os.fdopen(descriptor, "wb") as file:
        file.write(pem)
    public = [f"0x{byte:02x}" for byte in private.public_key().public_bytes_raw()]
    print(f"비밀 key를 저장했습니다: {args.out}")
    print("잃어버리면 기존 앱에 업데이트를 보낼 수 없으니 안전한 곳에 백업하세요.")
    if not passphrase:
        print("주의: passphrase가 없어 이 파일을 읽는 누구나 서명할 수 있습니다.")
    print("\n앱에 넣을 공개 key:\n")
    print("const PUBLIC_KEY: [u8; 32] = [")
    for start in range(0, 32, 8):
        print(f"    {', '.join(public[start : start + 8])},")
    print("];")


def load_key(path):
    try:
        data = path.read_bytes()
    except OSError as error:
        sys.exit(f"비밀 key를 읽지 못했습니다: {error}")
    try:
        try:
            private = serialization.load_pem_private_key(data, None)
        except TypeError:
            passphrase = getpass.getpass("비밀 key의 passphrase: ")
            private = serialization.load_pem_private_key(data, passphrase.encode())
    except (TypeError, ValueError):
        sys.exit("비밀 key를 열지 못했습니다. passphrase와 파일을 확인하세요")
    if not isinstance(private, Ed25519PrivateKey):
        sys.exit("Ed25519 비밀 key가 아닙니다")
    return private


def sign(args):
    files = {}
    for platform, path in args.file:
        if platform in files:
            sys.exit(f"같은 플랫폼을 두 번 지정했습니다: {platform}")
        data = path.read_bytes()
        files[platform] = {
            "url": f"{args.base_url.rstrip('/')}/{path.name}",
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        }
    manifest = {"version": args.version, "notes_url": args.notes_url, "files": files}
    latest = (json.dumps(manifest, indent=2) + "\n").encode()
    signature = base64.b64encode(load_key(args.key).sign(latest)) + b"\n"
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "latest.json").write_bytes(latest)
    (args.out / "latest.json.sig").write_bytes(signature)
    print(f"서명했습니다: {args.out / 'latest.json'}, {args.out / 'latest.json.sig'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    command = commands.add_parser("keygen", help="서명 key 생성")
    command.add_argument("--out", type=outside_repo, required=True)
    command.set_defaults(run=keygen)
    command = commands.add_parser("sign", help="latest.json 생성과 서명")
    command.add_argument("--key", type=outside_repo, required=True)
    command.add_argument("--version", type=version, required=True)
    command.add_argument("--notes-url", type=https_url, required=True)
    command.add_argument("--file", type=release_file, action="append", required=True)
    command.add_argument("--base-url", type=https_url, required=True)
    command.add_argument("--out", type=Path, required=True)
    command.set_defaults(run=sign)
    args = parser.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
