from fastapi import APIRouter

from database import text_path
from routes.documents import get_document
from schemas import ChatRequest, TextResponse
from services.rag import generate

router = APIRouter(tags=["chat"])


@router.post("/chat", response_model=TextResponse)
def chat(request: ChatRequest):
    get_document(request.document_id)
    context = text_path(request.document_id).read_text(encoding="utf-8")
    instruction = f"Answer the user's question based only on the document. Do not invent information. If the answer is unavailable, say so clearly. Use readable Markdown. Question: {request.question}"
    return {"text": generate(context, instruction)}
