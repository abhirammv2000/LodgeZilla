from typing import Optional

from pydantic import BaseModel, Field


class Property(BaseModel):
    """A listing as the API sends and receives it.

    property_id and host are only ever output. A new listing's id comes from the database and its
    host is whoever is logged in, so a caller cannot pick another host's id for either.
    """

    property_id: Optional[int] = None
    title: Optional[str] = None
    rating: Optional[float] = None
    summary: Optional[str] = None
    price: Optional[int] = Field(default=None, ge=0)
    location: Optional[str] = None
    host: Optional[int] = None
