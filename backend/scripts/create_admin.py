"""Create a tenant's first admin (or another login), or give a login a new password.

The password is typed at a hidden prompt, twice. It is never an argument, so it does not end
up in the shell history, and it is never written to a file: only its argon2 hash is stored.

Production needs this script: only development creates the ``demo`` tenant by itself. The
tenant is created here if it does not exist yet.

Run it in PowerShell or cmd (Git Bash's terminal cannot hide what is typed). From backend/:
    .\\.venv\\Scripts\\python.exe scripts\\create_admin.py --email admin@example.com
    .\\.venv\\Scripts\\python.exe scripts\\create_admin.py --email ana@example.com --role user
    .\\.venv\\Scripts\\python.exe scripts\\create_admin.py --tenant acme --tenant-name "Acme" \\
        --email boss@acme.example
    .\\.venv\\Scripts\\python.exe scripts\\create_admin.py --email admin@example.com \\
        --reset-password
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import re
import sys
from collections.abc import Callable, Sequence

from kbbot.application.tenants.ensure_tenant import EnsureTenant
from kbbot.core.config import get_settings
from kbbot.core.container import Container, build_container
from kbbot.core.errors import DomainError, ValidationFailed
from kbbot.core.logging import DEFAULT_TENANT_ID, configure_logging
from kbbot.domain.models import UserRole, check_password, normalize_email
from kbbot.domain.models.user import MIN_PASSWORD_LENGTH

_TENANT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,35}$")
ATTEMPTS = 3

Prompt = Callable[[str], str]


def _tenant(value: str) -> str:
    if not _TENANT_ID.match(value):
        raise argparse.ArgumentTypeError("1-36 lowercase letters, digits, - or _")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--email", required=True, help="the login's e-mail address")
    parser.add_argument("--tenant", type=_tenant, default=DEFAULT_TENANT_ID)
    parser.add_argument("--tenant-name", help="name of a new tenant (default: its id)")
    parser.add_argument("--role", choices=[r.value for r in UserRole], default=UserRole.ADMIN.value)
    parser.add_argument(
        "--reset-password", action="store_true", help="give an existing login a new password"
    )
    return parser.parse_args(argv)


def ask_password(prompt: Prompt) -> str | None:
    """A password typed twice the same and long enough, or None after a few failed tries."""
    for _ in range(ATTEMPTS):
        password = prompt(f"Password (at least {MIN_PASSWORD_LENGTH} characters): ")
        try:
            check_password(password)
        except ValidationFailed as exc:
            print(exc.message)
            continue
        if prompt("Type it again: ") != password:
            print("The two passwords are not the same.")
            continue
        return password
    return None


async def run(args: argparse.Namespace, prompt: Prompt, container: Container) -> int:
    if (db := await container.app_db_status()) != "ok":
        print(
            f"The app database is {db}. Run: .\\.venv\\Scripts\\python.exe -m alembic upgrade head"
        )
        return 1
    email = normalize_email(args.email)
    existing = await container.users.get_by_email(email)
    # Said before the password is typed, not after.
    if args.reset_password and existing is None:
        print(f"No login has the e-mail {email}.")
        return 1
    if not args.reset_password and existing is not None:
        print(f"{email} already has a login. Use --reset-password to give it a new password.")
        return 1
    password = ask_password(prompt)
    if password is None:
        print("No password set.")
        return 1
    if args.reset_password:
        user = await container.set_password.execute(email, password)
        print(f"New password set for {user.email} (tenant {user.tenant_id!r}).")
        return 0
    default_name = "Demo shop" if args.tenant == DEFAULT_TENANT_ID else args.tenant
    tenant = await EnsureTenant(container.tenants).execute(
        args.tenant, args.tenant_name or default_name
    )
    user = await container.create_user.execute(tenant.id, email, password, role=UserRole(args.role))
    print(f"Created {user.role.value} {user.email} for tenant {tenant.id!r} ({tenant.name}).")
    return 0


async def create(args: argparse.Namespace, prompt: Prompt) -> int:
    container = await build_container(get_settings())
    try:
        return await run(args, prompt, container)
    except DomainError as exc:
        print(f"FAILED: {exc.message or exc.code}")
        return 1
    finally:
        await container.aclose()


def main(argv: Sequence[str] | None = None, *, prompt: Prompt = getpass.getpass) -> int:
    args = parse_args(argv)
    configure_logging("WARNING", json=False)
    try:
        return asyncio.run(create(args, prompt))
    except (KeyboardInterrupt, EOFError):
        print("\nStopped; nothing was changed.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
