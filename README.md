# QueryDesk

QueryDesk is a planned full-stack AI document assistant built around Retrieval-Augmented Generation (RAG). This repository currently contains only the initial project scaffold.

## Planned stack

- Frontend: React, TypeScript, and Tailwind CSS
- Backend: Python and FastAPI
- Database: Supabase PostgreSQL with pgvector
- AI: Gemini API and Gemini Embedding API
- Document processing: pypdf, python-docx, and python-pptx
- Future deployment: Vercel and Render

## Structure

- `backend/main.py`: minimal FastAPI app with a `/health` endpoint
- `backend/routes/`: future document and chat API endpoints
- `backend/services/`: future extraction, chunking, embeddings, retrieval, answer generation, and summarization
- `backend/config.py`, `database.py`, `models.py`, and `schemas.py`: future settings, persistence, and API data definitions
- `backend/tests/`: reserved for backend tests
- `frontend/`: reserved for the React application

## Intended data flow

Document extraction → chunking → Gemini embeddings → vector storage in Supabase PostgreSQL with pgvector → retrieval of relevant chunks → Gemini answer generation. The future frontend will call the FastAPI routes, which will coordinate these services and return answers grounded in the uploaded documents.
