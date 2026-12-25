# QueryDesk

QueryDesk is a focused document question-answering workspace. Upload PDF, DOCX, PPTX, TXT, or Markdown files, select the ready documents to search, and ask questions with source citations. The React frontend talks only to FastAPI. FastAPI uses Supabase PostgreSQL with pgvector and full-text search, private Supabase Storage for originals, and the official Google Gen AI SDK for embeddings and grounded answers.

**Shared workspace warning:** QueryDesk has no authentication. Anyone who can reach a public deployment can view, download, ask about, and delete its documents. The private Storage bucket blocks direct browser access, but it does not make the application private. Do not upload confidential material or deploy publicly unless this shared access is acceptable.

## Architecture

```mermaid
flowchart LR
  UI[React workspace] --> API[FastAPI]
  API --> DB[(Supabase PostgreSQL + pgvector)]
  API --> Storage[Private documents bucket]
  API --> Gemini[Gemini API]
  Worker[In-process durable job worker] --> Storage
  Worker --> Gemini
  Worker --> DB
```

**Ingestion:** upload → validate and hash → private Storage → PostgreSQL processing job → extract → normalize → structure-aware chunks → batch Gemini document embeddings → atomic pgvector write → ready. The API starts an in-process worker backed by durable PostgreSQL jobs; a restart or idle period may delay jobs until the service is running again. The worker claims jobs with leases and bounded retries. Processing stages are shown without invented percentages.

**Question answering:** explicit selected document IDs → validate ready status and embedding model → rewrite a follow-up query when useful → Gemini query embedding → exact cosine and PostgreSQL keyword search → reciprocal rank fusion → bounded source context → grounded Gemini answer → citation validation → persisted chat. Only selected, ready documents are searched. Empty selection returns an error rather than searching everything. Streaming emits `status`, `token`, `citations`, `done`, or `error`; `done` contains the authoritative saved answer.

Originals are stored in the private Supabase Storage `documents` bucket at paths like `<document-id>/<filename>`. Extracted text, chunk metadata, and 768-dimensional embeddings are stored in PostgreSQL; no permanent document files are kept on Vercel or Render. The frontend always lists documents from Supabase through FastAPI, so uploaded files remain visible after refreshes and deployments until explicitly deleted. A duplicate content hash reuses an existing document.

Individual deletion marks a document as deleting, removes its Storage object, then deletes its database row. Foreign-key cascades remove chunks, embeddings, jobs, summaries, and active conversation-document links. If Storage or database cleanup fails, the deleting row remains available for retry. **Clear All Files** runs that operation for every document and reports partial failures; it does not delete the bucket or old chat answers. **Clear Chat** deletes only the current conversation. Previous answers and citation excerpts may still contain information from deleted documents until that chat is cleared.

## Project layout

- `frontend/src/`: single React workspace, sidebar, chat, preview, source panel, API client, and tests
- `backend/routes/`: document, conversation, and chat endpoints under `/api/v1`
- `backend/services/`: extraction, chunking, embeddings, durable ingestion, retrieval, and generation
- `backend/tests/`: deterministic tests with external services mocked
- `supabase/migrations/`: versioned SQL schema and shared-workspace conversion
- `render.yaml`, `frontend/vercel.json`: deployment configuration

## Supabase and Gemini setup

1. Create a Supabase project. Apply `001_initial_schema.sql`, `002_retrieval.sql`, then `003_shared_workspace.sql` from `supabase/migrations/` in that order. Migration 003 preserves prior document and conversation rows, removes their Auth foreign keys and policies, and exposes those rows through the shared backend. **Review any existing private user data before applying it**: those rows become visible to everyone who can access QueryDesk. Do not apply it to a live database without accepting that change.
2. Verify the `documents` Storage bucket is private. The migrations create it if absent. Browser clients do not need Supabase credentials; the service role key remains server-side.
3. Obtain `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `GEMINI_API_KEY`. Copy `backend/.env.example` to `backend/.env` and fill them. Copy `frontend/.env.example` to `frontend/.env`; set `VITE_API_BASE_URL` to the API origin. Never put private keys in a `VITE_` variable.
4. The default `gemini-embedding-001` model uses 768-dimensional vectors. Changing embedding model or dimensions requires compatible migration and re-indexing; embeddings from different models must not be mixed.

## Local setup on Windows PowerShell

In one terminal, from the project root:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Fill in backend/.env before starting
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```

The API starts its durable ingestion worker automatically. In another terminal:

```powershell
cd frontend
npm ci
Copy-Item .env.example .env
# Set VITE_API_BASE_URL in frontend/.env
npm run dev
```

Open `http://localhost:5173`. `/health` reports liveness; `/ready` reports whether required configuration and Supabase connectivity are available. API documentation is at `http://localhost:8000/docs`. Set `CORS_ORIGINS=http://localhost:5173` for local development.

## Checks

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
cd ..\frontend
npm test
npm run typecheck
npm run lint
npm run build
```

The automated suite uses mocks for Supabase and Gemini. It does not prove live Storage, migration, retrieval, or model behavior. Run live end-to-end tests only against a dedicated test project and disposable documents. Never use Clear All Files to test against real stored data.

## Deployment preparation

`render.yaml` defines a single Render Python web service rooted at `backend/`. Its build command installs `requirements.txt`; its start command binds Uvicorn to `$PORT`; `/health` is the health check. Supply Supabase URL, service role key, Gemini key, and the exact Vercel frontend origin in `CORS_ORIGINS` in Render settings. The worker runs inside the web process. A sleeping or stopped service cannot process pending jobs; jobs resume after the service restarts and expired leases become claimable. Do not assume a free plan runs continuously.

For Vercel, use `frontend/` as the root, Vite as the framework, `npm ci` to install, `npm run build` to build, and `dist` as output. Set `VITE_API_BASE_URL` to the deployed Render API origin using HTTPS. `frontend/vercel.json` records the build settings. No client-side routing fallback is needed for the single-page workspace. Deployments are not performed by this repository.

## Limits

- Scanned image-only PDFs require OCR, which is not implemented. Empty, corrupted, encrypted, and unsupported files fail validation or processing.
- Original uploads are limited to 25 MB by default. Preview text is bounded; PDF preview uses the browser's built-in viewer with page navigation and cited-page jumps.
- Chunk token counts are estimates. Citation validation verifies source identifiers, not every factual statement. Model mistakes and prompt injection attempts remain possible.
- The simple AI quota is per backend process. Public shared deployments can incur Gemini and Supabase usage from any visitor; use a private network or other external access restriction if needed, without assuming CORS provides protection.
