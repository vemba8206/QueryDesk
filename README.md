# QueryDesk

QueryDesk now includes the FastAPI foundation, Supabase schema, authenticated document API, durable ingestion worker, hybrid retrieval, grounded chat, SSE streaming, conversations, and cached summaries. The React/Vite toolchain is initialized; the full UI belongs to Prompt 3.

## Configure Supabase

Create a Supabase project, then run `supabase/migrations/001_initial_schema.sql` followed by `supabase/migrations/002_retrieval.sql` in its SQL editor. The migrations create the private `documents` Storage bucket, pgvector tables, RLS policies, indexes, job RPCs, retrieval RPCs, and summary cache fields. Do not use a production database for tests.

Copy `backend/.env.example` to `backend/.env`. Set the Supabase URL, anon key, service role key, and Gemini API key. Keep this file private. The service role key is only for the backend and worker. Copy `frontend/.env.example` to `frontend/.env` when Prompt 3 begins; its values are public client configuration.

The migration uses `vector(768)` and the backend requests 768 dimensions from `gemini-embedding-001`. Changing the model or dimensions requires a compatible schema migration and re-indexing documents. Scanned PDFs require OCR, which is not included.

## Run on Windows PowerShell

Start the API from `backend`:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```

Start the durable worker in another terminal from `backend`:

```powershell
cd backend
.\.venv\Scripts\python.exe -m services.ingestion
```

The API provides `/health`, `/ready`, and authenticated `/api/v1/documents`, `/api/v1/conversations`, and `/api/v1/chat` routes. Send a Supabase access token in `Authorization: Bearer <token>`. The frontend toolchain can be checked with `cd frontend`, `npm install`, and `npm run build`; no application UI is provided in this stage.

## RAG API contracts

- `POST /api/v1/conversations` accepts `title` and `document_ids`; `PUT /api/v1/conversations/{id}/documents` changes the selection. Selected documents must be owned and completed.
- `POST /api/v1/chat` accepts `conversation_id`, `question`, and optional `client_request_id` UUID. It returns a persisted `message` with validated `citations`.
- `POST /api/v1/chat/stream` accepts the same body and sends SSE `status`, `token`, `citations`, `done`, or `error` events. The `done.message` is authoritative after citation validation and persistence. Abort the HTTP request to stop generation.
- `POST /api/v1/chat/regenerate` accepts `conversation_id` and `user_message_id`. It adds an assistant answer linked to the existing user message.
- `POST /api/v1/documents/{id}/summaries` accepts `summary_type`: `brief`, `detailed`, `key_takeaways`, `important_concepts`, or `executive`. `GET` on the same path lists cached summaries.

Hybrid retrieval fuses exact cosine and keyword rankings from only the selected user's completed documents. The generation prompt receives retrieved chunks, not whole documents. Citations refer to structured source metadata saved with each assistant message. Invalid model citations cause a bounded retry or a generation error. Streaming emits an error without saving an unvalidated answer. The system remains subject to model mistakes and document prompt injection risk; citation validation checks source identifiers, not the factual correctness of every sentence.

## Processing

Upload → validate → private Storage → PostgreSQL job → extract → structure-aware chunk → batch Gemini embeddings → atomic pgvector write → completed status. The worker claims jobs with a lease, retries failures up to three times, and recovers expired leases. Only completed documents should be used for retrieval in the next phase. Original files are limited to 25 MB. Estimated chunk token counts use a conservative character heuristic, not Gemini's exact token count.

Run backend tests from `backend` with `.\.venv\Scripts\python.exe -m pytest -q`. Live Supabase migration, retrieval, and RLS verification require a configured test project. Authentication UI and the full frontend are scheduled for Prompt 3; the backend validates Supabase tokens now.
