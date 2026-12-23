#!/usr/bin/env python3
import argparse
import json
import shutil
import subprocess
from pathlib import Path

MAGIC = {b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}


def run(*args):
    subprocess.run(args, check=True)


def notarize(path, profile, receipt):
    report = json.loads(receipt.read_text()) if receipt.exists() else {}
    if report.get("status") == "Accepted":
        return
    if "id" not in report:
        result = subprocess.run(
            [
                "xcrun",
                "notarytool",
                "submit",
                str(path),
                "--keychain-profile",
                profile,
                "--no-wait",
                "--no-s3-acceleration",
                "--output-format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode:
            raise SystemExit(result.stderr or result.stdout)
        report = json.loads(result.stdout)
        receipt.write_text(json.dumps(report))
    print(f"Apple 공증 처리 중: {path.name}, {report['id']}", flush=True)
    result = subprocess.run(
        [
            "xcrun",
            "notarytool",
            "wait",
            report["id"],
            "--keychain-profile",
            profile,
            "--timeout",
            "20m",
            "--output-format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise SystemExit(
            (result.stderr or result.stdout)
            + "\n제출 번호를 저장했습니다. --resume으로 다시 업로드하지 않고 이어갈 수 있습니다."
        )
    report = json.loads(result.stdout)
    receipt.write_text(json.dumps(report))
    if report.get("status") != "Accepted":
        run(
            "xcrun",
            "notarytool",
            "log",
            report["id"],
            "--keychain-profile",
            profile,
            str(receipt.with_suffix(".log.json")),
        )
        raise SystemExit("Apple 공증에 실패했습니다. 로컬 공증 로그를 확인하세요.")


def main():
    parser = argparse.ArgumentParser(description="로컬에서 서명과 공증을 거쳐 Mac DMG 생성")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--identity", required=True)
    parser.add_argument("--keychain-profile", required=True)
    parser.add_argument(
        "--resume", action="store_true", help="기존 서명과 제출 번호로 끝나지 않은 공증 계속"
    )
    args = parser.parse_args()
    workspace = args.archive.parent / (args.archive.stem + "-signed")
    app = workspace / "tmux Image Paste.app"
    submission = workspace / "notarize.zip"
    if not args.resume:
        if workspace.exists():
            shutil.rmtree(workspace)
        workspace.mkdir()
        run("ditto", "-x", "-k", str(args.archive), str(workspace))
        for path in app.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as file:
                magic = file.read(4)
            if magic in MAGIC:
                run(
                    "codesign",
                    "--force",
                    "--options",
                    "runtime",
                    "--timestamp",
                    "--sign",
                    args.identity,
                    str(path),
                )
        bundles = [*app.rglob("*.app"), *app.rglob("*.framework")]
        for framework in sorted(bundles, key=lambda p: len(p.parts), reverse=True):
            run(
                "codesign",
                "--force",
                "--options",
                "runtime",
                "--timestamp",
                "--sign",
                args.identity,
                str(framework),
            )
        run(
            "codesign",
            "--force",
            "--options",
            "runtime",
            "--timestamp",
            "--sign",
            args.identity,
            str(app),
        )
        run("ditto", "-c", "-k", "--keepParent", str(app), str(submission))
    run("codesign", "--verify", "--deep", "--strict", str(app))
    notarize(submission, args.keychain_profile, workspace / "notary-result.json")
    run("xcrun", "stapler", "staple", str(app))
    dmg = args.archive.with_suffix(".dmg")
    if not args.resume or not dmg.exists():
        staging = workspace / "disk"
        staging.mkdir(exist_ok=True)
        run("ditto", str(app), str(staging / app.name))
        (staging / "Applications").symlink_to("/Applications")
        run(
            "hdiutil",
            "create",
            "-ov",
            "-volname",
            "tmux Image Paste",
            "-srcfolder",
            str(staging),
            "-format",
            "UDZO",
            str(dmg),
        )
        run("codesign", "--force", "--timestamp", "--sign", args.identity, str(dmg))
    notarize(dmg, args.keychain_profile, workspace / "disk-notary-result.json")
    run("xcrun", "stapler", "staple", str(dmg))
    run("xcrun", "stapler", "validate", str(dmg))
    run("xcrun", "stapler", "validate", str(app))
    run("spctl", "--assess", "--type", "execute", "--verbose", str(app))
    print(f"서명과 공증을 마친 설치 파일: {dmg}")


if __name__ == "__main__":
    main()
