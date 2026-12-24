# QueryDesk

This stage contains the FastAPI foundation, Supabase schema, authenticated document API, and durable document ingestion worker. The React/Vite toolchain is initialized; the UI and RAG/chat endpoints belong to later prompts.

## Configure Supabase

Create a Supabase project, then run `supabase/migrations/001_initial_schema.sql` in its SQL editor. The migration creates the private `documents` Storage bucket, pgvector tables, RLS policies, indexes, and job RPCs. Do not use a production database for tests.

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

The API provides `/health`, `/ready`, and authenticated `/api/v1/documents` routes. Send a Supabase access token in `Authorization: Bearer <token>`. The frontend toolchain can be checked with `cd frontend`, `npm install`, and `npm run build`; no application UI is provided in this stage.

## Processing

Upload → validate → private Storage → PostgreSQL job → extract → structure-aware chunk → batch Gemini embeddings → atomic pgvector write → completed status. The worker claims jobs with a lease, retries failures up to three times, and recovers expired leases. Only completed documents should be used for retrieval in the next phase. Original files are limited to 25 MB. Estimated chunk token counts use a conservative character heuristic, not Gemini's exact token count.

Run backend tests from `backend` with `.\.venv\Scripts\python.exe -m pytest -q`. Live Supabase migration and RLS verification require a configured test project. Authentication flows and the frontend UI are scheduled for Prompt 3; the backend validates Supabase tokens now.
