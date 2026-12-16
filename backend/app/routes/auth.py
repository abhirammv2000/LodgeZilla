from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_session
from ..model.tables import UserRow
from ..model.user import User

router = APIRouter()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")
_hasher = PasswordHasher()


class LoginRequest(BaseModel):
    name: str
    password: str


def create_jwt_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "sub": str(data.get("sub"))})
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def _is_hashed(password: str) -> bool:
    """Argon2 hashes always start with this prefix; a legacy plaintext
    password from the original seed data never will."""
    return password.startswith("$argon2")


def get_user(session: Session, name: str, password: str):
    """Look up a user by name and verify the password.

    Accounts carried over from the original seed data store a plaintext password. Rather than a
    one-off migration that would have to run first, a successful legacy login upgrades that
    account's stored password to an Argon2 hash on the spot: verifying the password is already
    proof the caller knows it, so this is the standard lazy-migration pattern, not a new trust
    decision.
    """
    user = session.scalar(select(UserRow).where(UserRow.name == name))
    if user is None:
        return None

    if _is_hashed(user.password):
        try:
            _hasher.verify(user.password, password)
        except VerifyMismatchError:
            return None
    else:
        if user.password != password:
            return None
        user.password = _hasher.hash(password)
        session.commit()
    return user


def get_current_user(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception
    return user_id


@router.post("/token")
def login_for_access_token(credentials: LoginRequest, session: Session = Depends(get_session)):
    user = get_user(session, credentials.name, credentials.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = create_jwt_token({"sub": user.user_id, "userType": user.user_type or ""})
    return {"access_token": token, "token_type": "bearer"}


@router.post("/create")
def create_user(user_data: User, session: Session = Depends(get_session)):
    if not user_data.name or not user_data.password:
        raise HTTPException(status_code=422, detail="name and password are required")

    user = UserRow(
        name=user_data.name,
        password=_hasher.hash(user_data.password),
        user_type=user_data.userType,
    )
    session.add(user)
    try:
        session.commit()
    except IntegrityError:
        # The unique constraint on name, which also covers two sign-ups racing for one name.
        session.rollback()
        raise HTTPException(status_code=409, detail="That name is already taken")
    return {"user_id": user.user_id, "name": user.name, "userType": user.user_type}
