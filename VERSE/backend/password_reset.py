"""Administrator password reset links.

After verifying the account owner's identity, an operator can hand out a link:
    docker compose exec backend-api python -m backend.password_reset user@example.com
"""
import sys
from urllib.parse import urlencode

from sqlalchemy import select

from backend.config import settings
from backend.models import User
from backend.security import create_password_reset_token


def reset_link(user: User) -> str:
    query = urlencode({"type": "reset_password", "token": create_password_reset_token(user.id, user.password_hash)})
    return f"{settings.public_base_url}/pswd_transit?{query}"


def main(email: str) -> int:
    from backend.db import SessionLocal

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None or user.is_guest or not user.is_active:
            print("No active registered account uses that email", file=sys.stderr)
            return 1
        link = reset_link(user)
    print(link if settings.public_base_url else f"<site address>{link}  (set PUBLIC_BASE_URL for a full link)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m backend.password_reset <email>")
    sys.exit(main(sys.argv[1]))
