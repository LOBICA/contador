"""Run bounded integration tests against an owned disposable PostgreSQL16 container."""

import argparse
import os
import subprocess
import sys
import time
from uuid import uuid4


def main() -> int:
    """Run tests in an owned loopback database and remove its container."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--poetry", default="poetry")
    args, pytest_args = parser.parse_known_args()
    name = f"contador-test-{uuid4().hex}"
    try:
        subprocess.run(
            [
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                name,
                "--publish",
                "127.0.0.1::5432",
                "--env",
                "POSTGRES_USER=contador_test",
                "--env",
                "POSTGRES_PASSWORD=synthetic-test-only",
                "--env",
                "POSTGRES_DB=contador_test",
                "postgres:16",
            ],
            check=True,
            timeout=120,
            stdout=subprocess.DEVNULL,
        )
        for _ in range(40):
            ready = subprocess.run(
                [
                    "docker",
                    "exec",
                    name,
                    "pg_isready",
                    "-U",
                    "contador_test",
                    "-d",
                    "contador_test",
                ],
                check=False,
                timeout=5,
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Disposable PostgreSQL did not become ready")
        binding = subprocess.run(
            ["docker", "port", name, "5432/tcp"],
            check=True,
            text=True,
            capture_output=True,
            timeout=10,
        ).stdout.strip()
        port = int(binding.rsplit(":", 1)[1])
        environment = dict(os.environ)
        environment["CONTADOR_TEST_DATABASE_URL"] = (
            "postgresql+psycopg://contador_test:synthetic-test-only@"
            f"127.0.0.1:{port}/contador_test"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--postgres",
                "tests/postgres",
                *pytest_args,
            ],
            env=environment,
            timeout=180,
            check=False,
        )
        if result.returncode:
            return result.returncode
        subprocess.run(
            [
                sys.executable,
                "scripts/smoke_wheel.py",
                "--postgres",
                "--poetry",
                args.poetry,
            ],
            env=environment,
            timeout=300,
            check=True,
        )
        return 0
    finally:
        owned = subprocess.run(
            ["docker", "container", "inspect", "--format", "{{.Id}}", name],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if owned.returncode == 0:
            subprocess.run(
                ["docker", "rm", "--force", owned.stdout.strip()],
                check=True,
                timeout=15,
                stdout=subprocess.DEVNULL,
            )


if __name__ == "__main__":
    raise SystemExit(main())
