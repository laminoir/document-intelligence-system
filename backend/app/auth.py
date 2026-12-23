"""Sign-in with an httpOnly session cookie, and three roles: viewer < reviewer < admin."""
import time
from collections import defaultdict, deque
from datetime import timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from .config import settings
from .db import User, now, session

COOKIE = "docintel_session"
ROLES = {"viewer": 0, "reviewer": 1, "admin": 2}
_attempts: dict[str, deque] = defaultdict(deque)
_dummy = bcrypt.hashpw(b"x", bcrypt.gensalt())


def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode()[:72], bcrypt.gensalt()).decode()


def check_password(p: str, hashed: str | None) -> bool:
    # Compare against something even for unknown users, so response time does not reveal who exists.
    ok = bcrypt.checkpw(p.encode()[:72], hashed.encode() if hashed else _dummy)
    return ok and hashed is not None


def throttle(ip: str, limit=10, window=300):
    q, t = _attempts[ip], time.monotonic()
    while q and t - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Too many sign-in attempts. Try again in a few minutes.")
    q.append(t)


def make_token(user: User) -> str:
    return jwt.encode({"sub": str(user.id), "exp": now() + timedelta(hours=settings().session_hours)},
                      settings().secret_key, "HS256")


def current_user(request: Request) -> User:
    token = request.cookies.get(COOKIE)
    try:
        sub = jwt.decode(token or "", settings().secret_key, ["HS256"])["sub"]
    except jwt.PyJWTError:
        raise HTTPException(401, "Sign in first.")
    # Browsers do not let other sites add this header without permission, which blocks forged requests.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "docintel":
        raise HTTPException(403, "Missing X-Requested-With header.")
    with session() as s:
        user = s.scalar(select(User).where(User.id == sub))
    if not user:
        raise HTTPException(401, "Sign in first.")
    return user


def require(role: str):
    def check(user: User = Depends(current_user)) -> User:
        if ROLES[user.role] < ROLES[role]:
            raise HTTPException(403, f"This needs the {role} role.")
        return user
    return check
