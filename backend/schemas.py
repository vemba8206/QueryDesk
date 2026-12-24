from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, Field

class DocumentInfo(BaseModel):
    id: UUID
    original_filename: str
    file_type: str
    mime_type: str
    file_size: int
    status: str
    error_message: str | None = None
    page_count: int | None = None
    chunk_count: int = 0
    processing_attempts: int = 0
    created_at: datetime
    updated_at: datetime
    processed_at: datetime | None = None

class DocumentPage(BaseModel):
    items: list[DocumentInfo]
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)

class Preview(BaseModel):
    text: str
