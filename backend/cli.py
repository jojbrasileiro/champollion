"""
CLI de admin. Use:

  python -m backend.cli create-user user@example.com senha-aqui
  python -m backend.cli list-users
  python -m backend.cli delete-user user@example.com
  python -m backend.cli reset-password user@example.com nova-senha
"""
import sys
from getpass import getpass

from .auth import create_user, get_user_by_email, hash_password
from .db import get_conn, init_db


def cmd_create_user(args: list[str]) -> int:
    if not args:
        print("uso: create-user <email> [senha]")
        return 2
    email = args[0]
    password = args[1] if len(args) > 1 else getpass("senha (>=8 chars): ")
    if get_user_by_email(email):
        print(f"erro: '{email}' já existe")
        return 1
    try:
        uid = create_user(email, password)
    except ValueError as exc:
        print(f"erro: {exc}")
        return 1
    print(f"criado · id={uid} · email={email}")
    return 0


def cmd_list_users(_: list[str]) -> int:
    with get_conn() as c:
        rows = c.execute("SELECT id, email, created_at FROM users ORDER BY id").fetchall()
    if not rows:
        print("(nenhum usuário)")
        return 0
    for r in rows:
        print(f"  {r['id']:>3}  {r['email']}")
    return 0


def cmd_delete_user(args: list[str]) -> int:
    if not args:
        print("uso: delete-user <email>")
        return 2
    email = args[0]
    user = get_user_by_email(email)
    if not user:
        print(f"erro: '{email}' não encontrado")
        return 1
    confirm = input(f"apagar '{email}' e TODOS os jobs dele? (s/N): ").strip().lower()
    if confirm != "s":
        print("cancelado")
        return 0
    with get_conn() as c:
        c.execute("DELETE FROM users WHERE id = ?", (user["id"],))
    print(f"apagado · {email}")
    return 0


def cmd_reset_password(args: list[str]) -> int:
    if not args:
        print("uso: reset-password <email> [nova-senha]")
        return 2
    email = args[0]
    user = get_user_by_email(email)
    if not user:
        print(f"erro: '{email}' não encontrado")
        return 1
    password = args[1] if len(args) > 1 else getpass("nova senha (>=8 chars): ")
    if len(password) < 8:
        print("erro: senha precisa de pelo menos 8 caracteres")
        return 1
    with get_conn() as c:
        c.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(password), user["id"]),
        )
        c.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
    print(f"senha redefinida · {email} (sessões anteriores invalidadas)")
    return 0


COMMANDS = {
    "create-user": cmd_create_user,
    "list-users": cmd_list_users,
    "delete-user": cmd_delete_user,
    "reset-password": cmd_reset_password,
}


def main() -> int:
    init_db()
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = sys.argv[1]
    if cmd not in COMMANDS:
        print(f"comando desconhecido: {cmd}")
        print(__doc__)
        return 2
    return COMMANDS[cmd](sys.argv[2:])


if __name__ == "__main__":
    raise SystemExit(main())
