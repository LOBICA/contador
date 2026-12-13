"""Build and verify the library in a clean non-editable installation."""

import argparse
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path


def main() -> None:
    """Resolve public runtime dependencies and exercise the installed library."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--poetry", default="poetry")
    parser.add_argument("--postgres", action="store_true")
    args = parser.parse_args()
    if args.postgres and not os.environ.get("CONTADOR_TEST_DATABASE_URL"):
        parser.error("Run the postgres smoke through make test-postgres")
    project = Path(__file__).resolve().parents[1]
    metadata = tomllib.loads((project / "pyproject.toml").read_text())["tool"]["poetry"]
    wheel = project / "dist" / f"contador-{metadata['version']}-py3-none-any.whl"
    subprocess.run(
        [args.poetry, "lock", "--no-update"],
        cwd=project,
        check=True,
        timeout=120,
    )
    subprocess.run(
        [args.poetry, "build", "--format", "wheel"],
        cwd=project,
        check=True,
        timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="contador-wheel-") as directory:
        root = Path(directory)
        requirements = root / "runtime.txt"
        export = [
            args.poetry,
            "export",
            "--only",
            "main",
            "--format",
            "requirements.txt",
            "--output",
            str(requirements),
        ]
        if args.postgres:
            export.extend(["--extras", "postgres"])
        subprocess.run(
            export,
            cwd=project,
            check=True,
            timeout=30,
        )
        subprocess.run(
            [sys.executable, "-m", "venv", str(root / "venv")],
            check=True,
            timeout=30,
        )
        python = root / "venv" / "bin" / "python"
        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--require-hashes",
                "--no-deps",
                "-r",
                str(requirements),
            ],
            check=True,
            timeout=120,
        )
        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--no-deps",
                f"{wheel}[postgres]" if args.postgres else str(wheel),
            ],
            check=True,
            timeout=30,
        )
        environment = {
            key: value for key, value in os.environ.items() if key != "PYTHONPATH"
        }
        subprocess.run(
            [
                str(python),
                "-I",
                str(project / "scripts/check_installed_bookkeeping.py"),
            ],
            cwd=root,
            env=environment,
            check=True,
            timeout=15,
        )
        if args.postgres:
            subprocess.run(
                [
                    str(python),
                    "-I",
                    str(project / "scripts/check_installed_postgres.py"),
                ],
                cwd=root,
                env=environment,
                check=True,
                timeout=30,
            )


if __name__ == "__main__":
    main()
