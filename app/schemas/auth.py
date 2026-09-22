from pydantic import BaseModel, Field

from app.core.constants import GOOGLE_CREDENTIAL_MAX_LENGTH


class GoogleSignInIn(BaseModel):
    credential: str = Field(min_length=1, max_length=GOOGLE_CREDENTIAL_MAX_LENGTH)
