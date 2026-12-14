"""Create a user account from the command line.

Use it to create the first admin, who can then manage everyone else through
the API:

    python -m app.create_user admin1 --role admin

The password is asked for twice and never echoed. For scripts, pipe it in
with --password-stdin.
"""

import argparse
import getpass
import sys

from app.db import SessionLocal
from app.models import UserRole
from app.users import UserError, create_user


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    password = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise UserError("the two passwords differ")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("username")
    parser.add_argument("--role", choices=[r.value for r in UserRole], required=True)
    parser.add_argument("--department", help="department code, for department users")
    parser.add_argument("--full-name")
    parser.add_argument(
        "--password-stdin", action="store_true", help="read the password from standard input"
    )
    args = parser.parse_args(argv)

    with SessionLocal() as session:
        try:
            password = _read_password(args.password_stdin)
            user = create_user(
                session,
                username=args.username,
                password=password,
                role=UserRole(args.role),
                department_code=args.department,
                full_name=args.full_name,
                actor=None,
            )
        except UserError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        session.commit()
        print(f"created {user.role.value} user '{user.username}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
