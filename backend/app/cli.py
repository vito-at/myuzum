"""Служебные команды.

  python -m app.cli create-owner --org "Pixelon" --login admin --password '...'
  python -m app.cli gen-fernet-key
"""
import argparse
import asyncio
import getpass

from cryptography.fernet import Fernet
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Organization, User
from app.security import hash_password


async def create_owner(org_name: str, login: str, password: str, full_name: str) -> None:
    async with SessionLocal() as session:
        if await session.scalar(select(User).where(User.login == login.lower())):
            print(f"Пользователь {login} уже существует")
            return
        org = await session.scalar(select(Organization).where(Organization.name == org_name))
        if org is None:
            org = Organization(name=org_name)
            session.add(org)
            await session.flush()
        session.add(User(org_id=org.id, login=login.lower(), password_hash=hash_password(password),
                         full_name=full_name, role="owner"))
        await session.commit()
        print(f"Владелец {login} создан (организация «{org_name}», id={org.id})")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-owner")
    c.add_argument("--org", default="Pixelon")
    c.add_argument("--login", required=True)
    c.add_argument("--password")
    c.add_argument("--name", default="")
    sub.add_parser("gen-fernet-key")
    a = p.parse_args()
    if a.cmd == "gen-fernet-key":
        print(Fernet.generate_key().decode())
    elif a.cmd == "create-owner":
        pwd = a.password or getpass.getpass("Пароль: ")
        if len(pwd) < 8:
            raise SystemExit("Пароль должен быть не короче 8 символов")
        asyncio.run(create_owner(a.org, a.login, pwd, a.name))


if __name__ == "__main__":
    main()
