from typing import Optional

from pydantic import BaseModel


class User(BaseModel):
    """Sign-up input. user_id is assigned by the database, so any value sent here is ignored."""

    user_id: Optional[int] = None
    name: Optional[str] = None
    password: Optional[str] = None
    userType: Optional[str] = None
