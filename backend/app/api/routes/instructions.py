"""Plain-text study instructions for the annotation and review dashboards."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import Connection, CurrentUser, require_roles
from app.schemas.text import DatabaseText
from app.schemas.user import Role

router = APIRouter(prefix="/api/instructions", tags=["instructions"])
Audience = Literal["annotator", "reviewer"]


class Instructions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: DatabaseText = Field(max_length=10000)
    version: int = Field(strict=True, ge=0, le=2147483647)


@router.get("/{role}")
def get_instructions(role: Audience, connection: Connection, user: CurrentUser) -> Instructions:
    if user["role"] not in (role, Role.ADMINISTRATOR):
        raise HTTPException(403, "These instructions are for a different role.")
    row = connection.execute(
        "SELECT body AS text, version FROM role_instructions WHERE role = %s", (role,)
    ).fetchone()
    if row is None:
        raise HTTPException(503, "Instructions are temporarily unavailable.")
    return Instructions(**row)


@router.put("/{role}", dependencies=[Depends(require_roles(Role.ADMINISTRATOR))])
def update_instructions(role: Audience, payload: Instructions, connection: Connection) -> Instructions:
    """Save plain text or clear it with an empty string, using the last read version."""
    with connection:
        row = connection.execute(
            """
            UPDATE role_instructions SET body = %s, version = version + 1
            WHERE role = %s AND version = %s
            RETURNING body AS text, version
            """,
            (payload.text.strip(), role, payload.version),
        ).fetchone()
        if row is None:
            raise HTTPException(409, "Instructions changed in another session. Reload before saving.")
        return Instructions(**row)
