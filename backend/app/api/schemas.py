"""Request bodies for the HTTP API."""
from pydantic import BaseModel, Field


class SessionIn(BaseModel):
    customer_id: str


class ChatIn(BaseModel):
    session_id: str
    message: str = Field(default="", max_length=5000)


class DecisionIn(BaseModel):
    session_id: str
    pending_id: str
    decision: str = Field(pattern="^(confirm|cancel)$")
