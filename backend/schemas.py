from datetime import datetime
from pydantic import BaseModel, Field


class DocumentInfo(BaseModel):
    id: str
    name: str
    file_type: str
    size: int
    created_at: datetime


class ChatRequest(BaseModel):
    document_id: str
    question: str = Field(min_length=1, max_length=4000)


class TextResponse(BaseModel):
    text: str
