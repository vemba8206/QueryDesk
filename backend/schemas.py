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
    processing_stage: str | None = None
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
    blocks: list[dict] = []

class ConversationCreate(BaseModel):
    title: str = Field(default='New conversation', min_length=1, max_length=200)
    document_ids: list[UUID] = Field(default_factory=list, max_length=20)

class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)

class DocumentSelection(BaseModel):
    document_ids: list[UUID] = Field(max_length=20)

class ChatRequest(BaseModel):
    conversation_id: UUID
    question: str = Field(min_length=1, max_length=4000)
    document_ids: list[UUID] = Field(min_length=1, max_length=20)
    client_request_id: UUID | None = None

class RegenerateRequest(BaseModel):
    conversation_id: UUID
    user_message_id: UUID
    document_ids: list[UUID] = Field(min_length=1, max_length=20)

