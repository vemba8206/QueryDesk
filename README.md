# QueryDesk

QueryDesk is a document question-answering workspace. Upload PDF, DOCX, PPTX, TXT, or Markdown files; select the ready documents; ask questions; and inspect citations and originals. React calls FastAPI. FastAPI stores original files in Supabase Storage, stores extracted text and 768-dimensional embeddings in Supabase PostgreSQL, and calls Gemini for embeddings and grounded answers.

**Shared-workspace warning:** QueryDesk has no login or user isolation. Anyone who can reach a public frontend or backend can view, download, query, and delete its documents. A private Supabase bucket prevents direct anonymous Storage access, but FastAPI deliberately serves the shared workspace without authentication. Do not upload confidential files to a public deployment. CORS is a browser restriction, not access control. Visitors can consume Gemini and Supabase quota.

This guide assumes you already have Supabase, Google AI Studio, Render, and Vercel accounts. It does not create accounts or deploy services for you. Dashboard labels may change; official documentation is linked throughout.

## 1. Architecture and project files

```text
Browser (Vercel: React/Vite)
    → FastAPI (Render)
        → Supabase Storage: original files in private documents bucket
        → Supabase PostgreSQL: documents, chunks, vectors, jobs, chat
        → Gemini API: embeddings, query rewriting, answer generation
```

**Ingestion:** upload → stream to a temporary file, validate type and SHA-256 hash → store original → create document and durable processing job → extract text → structure-aware chunks → Gemini document embeddings → batched PostgreSQL/pgvector writes → Ready. Each batch is committed separately; the document becomes Ready only after the final chunk count is checked. The worker runs inside FastAPI and resumes due jobs after a restart. A retry clears partial chunks before writing them again. Duplicate content hashes reuse an existing document. Uploaded files are listed from Supabase, so they survive browser refreshes and redeployments.

PDF text is extracted page by page in the worker. Chunks flow into embedding and database batches (32 by default), and originals are streamed on upload/download. DOCX and PPTX parsing still relies on their document libraries, which may consume substantial memory for very large Office files. No pages or chunks are intentionally skipped. Processing stages appear in the sidebar; completed batch counts appear in Render logs. A job interrupted mid-index is retried after its lease expires, and partial chunks are replaced on retry.

**Question answering:** explicitly selected, ready document IDs → rewrite follow-up query when useful → Gemini query embedding → pgvector cosine and PostgreSQL full-text searches → reciprocal-rank fusion → bounded evidence → Gemini answer → citation ID validation → saved chat. Empty selection never searches all documents. The browser receives streamed status and answer events.

**Deletion:** individual deletion marks a file `deleting`, removes its Storage object, then deletes the database row. Foreign-key cascades remove chunks, embeddings, processing jobs, cached summaries, and conversation-document links. Failures leave a row for retry. **Clear All Files** applies this to every file and reports partial failures. It does not remove the bucket or old chat answers/citation excerpts. **Clear Chat** removes only the current conversation.

| Location | Purpose |
| --- | --- |
| `frontend/src/` | Workspace, previews, source panel, API client, UI tests |
| `frontend/package.json`, `package-lock.json` | Scripts and locked frontend dependencies |
| `frontend/vercel.json` | Vercel framework/build/output settings |
| `backend/main.py`, `routes/`, `services/` | API, processing, retrieval, generation |
| `backend/.env.example`, `requirements.txt` | Backend settings and dependencies |
| `backend/tests/` | Deterministic tests using mocks |
| `supabase/migrations/001_initial_schema.sql` | pgvector, tables, indexes, bucket, initial job functions |
| `supabase/migrations/002_retrieval.sql` | Retrieval and conversation additions |
| `supabase/migrations/003_shared_workspace.sql` | Shared-workspace conversion and current search functions |
| `supabase/migrations/004_batched_processing.sql` | Retry-safe batched indexing and unrestricted document selection |
| `render.yaml` | Render Blueprint for one Python web service |

## 2. Supabase setup

### 2.1 Create the project and find credentials

1. In the [Supabase Dashboard](https://supabase.com/dashboard), select your existing organization and **New project**. Enter a name such as `querydesk`, choose a region close to your planned Render region, choose a plan, set and securely retain the database password, and create the project. Wait until it is healthy. The database password is **not** an application environment variable; QueryDesk uses the Supabase API. [Supabase project quickstart](https://supabase.com/docs/guides/getting-started/quickstarts/flask).
2. In the project, open **Connect** to copy the Project URL, usually `https://<project-ref>.supabase.co`, as `SUPABASE_URL`. Open **Settings → API Keys** to find the keys. [Supabase API-key locations](https://supabase.com/docs/guides/getting-started/api-keys).
3. Copy the **legacy `service_role` JWT** to `SUPABASE_SERVICE_ROLE_KEY`. This codebase's SQL functions check the `service_role` JWT role. Do **not** substitute an `anon`, publishable (`sb_publishable_…`), or newer secret (`sb_secret_…`) key. Keep the key only in `backend/.env` or Render's server-side Environment page, never Vercel or a `VITE_` variable. Supabase is [moving away from legacy keys](https://supabase.com/docs/guides/getting-started/migrating-to-new-api-keys); this version will need a code/SQL migration before that key can be disabled.

### 2.2 Apply the four migrations

For easiest setup use a new, empty project. Open **SQL Editor → New query**. Open each local file in an editor, copy its **entire contents** into a new SQL Editor query, click **Run**, and wait for success before proceeding:

1. `supabase/migrations/001_initial_schema.sql`
2. `supabase/migrations/002_retrieval.sql`
3. `supabase/migrations/003_shared_workspace.sql`
4. `supabase/migrations/004_batched_processing.sql`

These are the required SQL instructions; the checks below are not substitutes for the migration files. Migration 001 enables `vector` in the `extensions` schema; creates `documents`, `document_chunks`, `processing_jobs`, `conversations`, `conversation_documents`, `messages`, and a legacy `document_summaries` table; builds full-text and vector indexes; and creates a private `documents` bucket if absent. Migration 002 adds retrieval/conversation support. Migration 003 removes former Auth ownership requirements, limits direct browser database access, and installs retrieval and processing functions. Migration 004 adds `reset_processing_chunks`, `append_processing_chunks`, and `finish_processing_job` for retryable batches, and removes the 20-document selection cap. **Apply migration 004 before deploying this backend code**; the new worker calls these RPCs. It preserves existing rows and objects. `document_chunks.embedding` is `extensions.vector(768)` and `search_vector` is a generated full-text column. [Supabase pgvector guide](https://supabase.com/docs/guides/database/extensions/pgvector).

**Existing data warning:** Migration 003 preserves old user-owned documents and conversations but makes them part of the shared backend workspace. Everyone with access to QueryDesk can then see them. Review or back up older data and accept that disclosure before applying migration 003 to an older project. Do not run the files out of order or rerun the initial table-creation migration against a populated schema.

Run these *read-only* checks in SQL Editor after migration 004:

```sql
select extname, extnamespace::regnamespace as schema_name
from pg_extension where extname = 'vector';

select table_name from information_schema.tables
where table_schema = 'public' and table_name in
  ('documents','document_chunks','processing_jobs','conversations',
   'conversation_documents','messages','document_summaries')
order by table_name;

select column_name, udt_name from information_schema.columns
where table_schema = 'public' and table_name = 'document_chunks'
  and column_name in ('embedding','search_vector');

select indexname from pg_indexes
where schemaname = 'public' and tablename = 'document_chunks'
order by indexname;

select proname from pg_proc join pg_namespace n on n.oid = pronamespace
where n.nspname = 'public' and proname in
  ('search_workspace_vectors','search_workspace_keywords',
   'set_workspace_documents','claim_processing_job','complete_processing_job',
   'reset_processing_chunks','append_processing_chunks','finish_processing_job')
order by proname;
```

Expect `vector` in `extensions`, the seven listed tables, the two chunk columns, indexes including `chunks_fts_idx` and `chunks_vector_idx`, and all eight listed functions. **Database → Extensions** also shows the enabled `vector` extension. [Supabase extension setup](https://supabase.com/docs/guides/database/extensions/pgvector).

### 2.3 Verify the private Storage bucket

Migration 001 normally creates it. Open **Storage** in the project sidebar and find a bucket named exactly `documents`. It must be **Private**, not Public. If absent, choose **New bucket**, name it `documents`, leave Public off, and create it. If an existing `documents` bucket is Public, change its bucket settings to Private before uploading. The backend uses its server-side service-role key for Storage. The bucket is named `documents`; an object path *inside it* looks like `<document-uuid>/<sanitized-filename>`, without a second `documents/` prefix. [Creating buckets](https://supabase.com/docs/guides/storage/buckets/creating-buckets), [private bucket behavior](https://supabase.com/docs/guides/storage/buckets/fundamentals).

```sql
select id, name, public from storage.buckets where id = 'documents';
```

Expect one row with `public = false`. QueryDesk has no application file-size cap. Supabase Free limits each Storage object to **50 MB**; paid projects can configure a higher global or bucket limit. This backend uses standard upload, which Supabase recommends for files **up to 6 MB**. Larger files may work within the project limit, but a dropped connection can require a fresh upload; resumable TUS upload is not implemented. Render's request timeout, memory, and ephemeral disk also matter. [Supabase upload limits](https://supabase.com/docs/guides/storage/uploads/file-limits), [standard versus resumable uploads](https://supabase.com/docs/guides/storage/uploads/standard-uploads).

### 2.4 View files, chunks, and embeddings

After uploading a *disposable* file through the app, open **Table Editor → public → documents**. Note its UUID, original filename, `status`, `storage_path`, and `chunk_count`; `status` should eventually be `completed`. Open **Storage → documents → `<document-uuid>`** to see the original object. Open **Table Editor → public → document_chunks** for extracted text, page/slide/section metadata, and embeddings. **Table Editor → public → processing_jobs** shows the durable job. The file bytes live in Storage; extracted text and vectors live in PostgreSQL.

For a concise read-only inspection, replace both example UUIDs with the document ID shown in `documents`:

```sql
select id, original_filename, status, processing_stage, chunk_count,
       embedding_model, storage_path, error_message
from public.documents order by created_at desc limit 10;

select chunk_index, left(content, 160) as text_sample,
       page_number, slide_number, section_title,
       extensions.vector_dims(embedding) as dimensions
from public.document_chunks
where document_id = '00000000-0000-0000-0000-000000000000'::uuid
order by chunk_index limit 10;

select name from storage.objects where bucket_id = 'documents'
  and name like '00000000-0000-0000-0000-000000000000/%';
```

A ready document should have nonzero chunks with `dimensions = 768` and one original Storage object. An image-only scanned PDF cannot become ready because OCR is not implemented. QueryDesk now opens PDFs whose *user* password is empty even if an owner password restricts edits; a PDF requiring a user password still reports an error.

## 3. Gemini API setup

1. Open [Google AI Studio API keys](https://aistudio.google.com/apikey). Copy an existing Gemini API key or use **Create API key** for the Google project you intend to use. Put it only in backend `GEMINI_API_KEY`. New keys may take a short time to activate. [Gemini key guide](https://aistudio.google.com/docs/api-key).
2. Set `GEMINI_GENERATION_MODEL=gemini-3.5-flash-lite` and `GEMINI_EMBEDDING_MODEL=gemini-embedding-001`. These are the defaults in `backend/config.py` and `backend/.env.example`. Google's docs list `gemini-3.5-flash-lite` as the replacement for the deprecated `gemini-2.5-flash` endpoint. [Generation model](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite), [deprecation notice](https://aistudio.google.com/docs/deprecations#gemini-2.5-flash-models).
3. Keep `EMBEDDING_DIMENSIONS=768`. Python requests and checks that length; SQL stores `vector(768)`. The stable `gemini-embedding-001` supports 768 dimensions and `RETRIEVAL_DOCUMENT`/`RETRIEVAL_QUERY` task types. The backend normalizes reduced-dimensional vectors. `gemini-embedding-2` is **not** a drop-in substitute: its embedding space and task-type behavior differ. Switching models requires code/schema review and re-indexing every document. [Embedding details](https://aistudio.google.com/docs/embeddings).
4. Check your project's actual limits in [AI Studio rate limits](https://aistudio.google.com/rate-limit?timeRange=last-28-days) and costs in [Gemini pricing](https://aistudio.google.com/docs/pricing). Uploading many chunks uses embedding quota; questions use query-embedding and generation quota. Limits depend on model, project, and billing tier. Paid usage can incur charges.

## 4. Local setup on Windows PowerShell

Install a compatible Python (3.12 recommended), Node.js (the frontend requires `>=20.19`), and npm if needed. Run these commands in **PowerShell**. They use this project's current local path; change the first path if you move the folder.

```powershell
Set-Location 'C:\Users\vemba\Desktop\QueryDesk'
python --version
node --version
npm --version
Set-Location .\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

In `backend/.env`, fill `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `GEMINI_API_KEY`. Leave `SUPABASE_STORAGE_BUCKET=documents`, `GEMINI_GENERATION_MODEL=gemini-3.5-flash-lite`, `GEMINI_EMBEDDING_MODEL=gemini-embedding-001`, and `EMBEDDING_DIMENSIONS=768`. For local use, keep `CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173`. Save and close Notepad. `.env` is ignored by Git; do not commit it.

In the **first** PowerShell terminal, from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

In a **second** PowerShell terminal:

```powershell
Set-Location 'C:\Users\vemba\Desktop\QueryDesk\frontend'
npm ci
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Set `VITE_API_BASE_URL=http://localhost:8000` in `frontend/.env` (no trailing slash and no `/api/v1`), save, then run:

```powershell
npm run dev
```

Open `http://localhost:5173`; the workspace should appear without login. In a **third** PowerShell terminal:

```powershell
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod http://localhost:8000/ready
```

`/health` should return `status: ok`. `/ready` should return `status: ready` when required settings and Supabase connectivity work. A 503 response on `/ready` names missing settings or reports a Supabase dependency problem. `/health` alone does **not** test Supabase or Gemini. API routes are at `http://localhost:8000/docs`.

To test the whole flow, create a disposable TXT file **outside the repository** and upload it with **Upload Files**:

```powershell
Set-Content -LiteralPath (Join-Path $env:TEMP 'querydesk-check.txt') -Value 'QueryDesk verification fact: the reference code is BLUE-731.'
```

Confirm the file becomes Ready, select it, ask “What is the reference code?”, inspect its citation and excerpt, preview/download the original, refresh, and confirm it remains listed. Check its Supabase rows and object using section 2.4. Delete this disposable file through the UI and verify removal using section 8. Test **Clear All Files** only in a disposable project whose files you intend to destroy.

The automated tests mock external services; they do not prove a live Supabase/Gemini integration. Run them and build from the project folder:

```powershell
Set-Location 'C:\Users\vemba\Desktop\QueryDesk\backend'
.\.venv\Scripts\python.exe -m pytest -q
Set-Location ..\frontend
npm run typecheck
npm run lint
npm test
npm run build
```

Expect `frontend/dist/` after the build. Restart Vite after changing `frontend/.env`; restart FastAPI after changing `backend/.env`.

## 5. Environment variable reference

`backend/.env.example` and `frontend/.env.example` are the local templates. Render needs backend settings; Vercel needs only the frontend variable. `render.yaml` declares placeholders for four deployment-specific backend settings and pins Python 3.12.8. Backend settings omitted on Render use the `backend/config.py` defaults below.

| Variable | Purpose and value | Where to obtain it | Configure in | Sensitive? |
| --- | --- | --- | --- | --- |
| `SUPABASE_URL` | Project API URL, `https://<ref>.supabase.co` | Supabase project **Connect** | `backend/.env`, Render Environment | No |
| `SUPABASE_SERVICE_ROLE_KEY` | Legacy server-side `service_role` JWT | Supabase **Settings → API Keys → legacy service_role** | `backend/.env`, Render only | **Yes** |
| `GEMINI_API_KEY` | Gemini API credential | [AI Studio API keys](https://aistudio.google.com/apikey) | `backend/.env`, Render only | **Yes** |
| `CORS_ORIGINS` | Comma-separated exact frontend origins, no trailing slash; local defaults `http://localhost:5173,http://127.0.0.1:5173`; production example `https://<project>.vercel.app` | Actual Vercel frontend URL/Domains | `backend/.env`, Render | No |
| `VITE_API_BASE_URL` | FastAPI origin only: local `http://localhost:8000`, production `https://<service>.onrender.com` | Render service URL | `frontend/.env`, Vercel Environment Variables | No; visible in browser build |
| `PYTHON_VERSION` | Render interpreter `3.12.8` | Already declared in `render.yaml` | Render Environment/Blueprint | No |
| `SUPABASE_STORAGE_BUCKET` | Private bucket name, default `documents` | Bucket created by migration 001 | `backend/.env`; Render only if overriding | No |
| `GEMINI_GENERATION_MODEL` | Generation/rewrite model, default `gemini-3.5-flash-lite` | Code default and [model docs](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) | `backend/.env`; Render only if overriding | No |
| `GEMINI_EMBEDDING_MODEL` | Document/query embedding model, default `gemini-embedding-001` | Code default and [embedding docs](https://aistudio.google.com/docs/models/gemini-embedding-001) | `backend/.env`; Render only if overriding | No |
| `EMBEDDING_DIMENSIONS` | Must be `768` for this schema | `backend/config.py` and `vector(768)` in SQL | `backend/.env`; Render only if overriding | No |
| `CHUNK_SIZE`, `CHUNK_OVERLAP`, `MAX_CHUNK_SIZE` | Estimated-token chunk settings, defaults `600`, `100`, `800` | `backend/config.py` | `backend/.env`; Render only if overriding | No |
| `EMBEDDING_BATCH_SIZE` | Embedding batch size, default `32` | `backend/config.py` | `backend/.env`; Render only if overriding | No |
| `VECTOR_TOP_K`, `KEYWORD_TOP_K`, `FINAL_TOP_K`, `RRF_K` | Retrieval/fusion settings, defaults `20`, `20`, `8`, `60` | `backend/config.py` | `backend/.env`; Render only if overriding | No |
| `KEYWORD_SEARCH_ENABLED` | Full-text search branch, default `true` | `backend/config.py` | `backend/.env`; Render only if overriding | No |
| `MAX_CONTEXT_TOKENS`, `MAX_HISTORY_MESSAGES`, `MAX_ANSWER_TOKENS` | Generation bounds, defaults `12000`, `10`, `2048` | `backend/config.py` | `backend/.env`; Render only if overriding | No |
| `APP_ENV`, `APP_NAME` | App labels, defaults `development`, `QueryDesk` | `backend/config.py` | `backend/.env`; Render only if overriding | No |
| `WORKER_POLL_SECONDS`, `JOB_MAX_ATTEMPTS` | Job polling/retry, defaults `5`, `3` | `backend/config.py` | `backend/.env`; Render only if overriding | No |

There is no frontend Supabase key, Auth key, database password, or `PORT` variable to supply manually. Render supplies `PORT`; `render.yaml` binds Uvicorn to it. Do not put credential values in `vercel.json` or `render.yaml`.

## 6. Deploy the FastAPI backend on Render

First place this project in a repository **you** control and connect that repository to Render. This guide does not run Git or connect repositories for you. The deployed branch must contain `render.yaml` at the repository root and the `backend/` folder. Use either the manual Web Service form or the existing Blueprint; choose **one** method to avoid duplicate services. [Render web-service setup](https://render.com/docs/web-services).

### Option A: Create a Web Service manually

1. In the [Render Dashboard](https://dashboard.render.com), choose **+ New → Web Service**, connect/select your QueryDesk repository, and select the branch containing this code. [Render first-deploy guide](https://render.com/docs/your-first-deploy).
2. Enter these exact application settings:

   | Field | Value |
   | --- | --- |
   | Name | `querydesk-api` (or another unique name; the URL will reflect it) |
   | Language / Runtime | `Python 3` / `Python` |
   | Branch | Your branch containing this code |
   | Root Directory | `backend` |
   | Build Command | `pip install -r requirements.txt` |
   | Start Command | `sh -c 'uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}'` |
   | Health Check Path (Advanced / Settings) | `/health` |
   | Instance / Hosting Plan | `Free` for a disposable hobby test if offered, or your chosen paid plan after reviewing charges |

3. In **Advanced → Environment Variables**, or later in the service's **Environment** page, set `PYTHON_VERSION=3.12.8`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, and `CORS_ORIGINS`. Enter only values from your Supabase project and AI Studio. For CORS, use the frontend origin you expect; update it to the actual Vercel URL after that deploys. Do not include quote characters around dashboard values.
4. Select **Deploy Web Service**. Open **Deploys** to watch build/start logs. A successful build installs `backend/requirements.txt`; startup should show Uvicorn on `0.0.0.0`, and `/health` checks should succeed. [Render health-check docs](https://render.com/docs/health-checks).
5. Copy the HTTPS service URL shown near the service name, usually `https://querydesk-api.onrender.com` when that name is available. Test the **actual** URL in PowerShell:

   ```powershell
   $ApiBase = 'https://YOUR-SERVICE.onrender.com'
   Invoke-RestMethod "$ApiBase/health"
   Invoke-RestMethod "$ApiBase/ready"
   ```

   Replace `YOUR-SERVICE`. Expect `{"status":"ok"}` and `{"status":"ready"}`. `/ready` verifies required settings and a Supabase query, but does not call Gemini; test Gemini with the disposable upload and question in section 8. Resolve a 503 `/ready` before connecting the frontend.

In Render **Environment**, use **Edit/Add variable** and choose a save option. **Save, rebuild, and deploy** is appropriate after changing Python or build settings; **Save and deploy** applies changed runtime settings to the existing build. **Save only** leaves the current service using old values until a later deploy. [Render environment variables](https://render.com/docs/configure-environment-variables).

### Option B: Use the existing `render.yaml` Blueprint

In Render, choose **+ New → Blueprint**, select the same repository and branch, and point the Blueprint path at the repository-root `render.yaml`. Review the plan before approving creation. The file declares **one** Python web service named `querydesk-api`, root `backend`, the commands above, `/health`, and `PYTHON_VERSION=3.12.8`. There is no separate worker service; the job worker starts inside FastAPI. [Render Blueprints](https://render.com/docs/infrastructure-as-code), [Blueprint reference](https://render.com/docs/blueprint-spec).

The Blueprint marks `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, and `CORS_ORIGINS` as `sync: false`. Supply their values when Render prompts during **initial** Blueprint creation. For an existing Blueprint, edit new/changed values under the service's **Environment** page; Render does not re-prompt for `sync: false` on updates. The Blueprint does not specify a plan: inspect the proposed instance plan and choose your intended Free or paid option before accepting. [Render placeholder behavior](https://render.com/docs/blueprint-spec).

Render Free web services spin down after 15 minutes without inbound traffic and can take roughly a minute to wake. The Free instance has 512 MB RAM. While the web process sleeps, its in-process ingestion worker also stops; pending jobs resume after it wakes and due/expired leases can be claimed. Its local filesystem is ephemeral: uploads and processing downloads use temporary files that are removed after use, while originals and job state live in Supabase. Very large files can exceed Render memory, temporary disk, request time, or Supabase's per-file limit despite the absence of an application cap. Review current [Render Free limits](https://render.com/docs/free) and paid-plan prices before selecting a plan.

## 7. Deploy the React frontend on Vercel and connect services

1. After obtaining a working Render URL, open the [Vercel Dashboard](https://vercel.com/dashboard). Choose **Add New → Project** (or **New Project**) and import the same repository from your connected Git provider. The initial deployment normally uses the repository's default/production branch; make sure it contains `frontend/` and `frontend/package-lock.json`. After import, verify or change the production branch under **Project → Settings → Environments → Production → Branch Tracking** if your dashboard offers that control. [Vercel Git deployment guide](https://vercel.com/docs/git), [environment behavior](https://vercel.com/docs/deployments/environments).
2. On the import form set:

   | Field | Value |
   | --- | --- |
   | Framework Preset | `Vite` |
   | Root Directory | `frontend` |
   | Install Command | `npm ci` |
   | Build Command | `npm run build` |
   | Output Directory | `dist` |
   | Node.js Version, if asked | A version satisfying `frontend/package.json`: **20.19 or newer** |

   `frontend/vercel.json` declares the Vite framework, `npm run build`, and `dist`. Vercel reads it because `frontend` is the project root. It does **not** set the root directory, install command, Node version, API URL, or secrets; set those in the dashboard. [Vercel project settings](https://vercel.com/docs/project-configuration/project-settings), [Vite on Vercel](https://vercel.com/docs/frameworks/frontend/vite), [`vercel.json` reference](https://vercel.com/docs/project-configuration/vercel-json).
3. Under **Environment Variables**, add `VITE_API_BASE_URL` with the **actual Render HTTPS origin**, for example `https://querydesk-api.onrender.com`. Do not append `/api/v1` or a trailing slash. Apply it to **Production** and, if desired, Preview. Vite exposes this value to browsers, so only a public API URL belongs here. Never add Supabase/Gemini credentials to Vercel.
4. Choose **Deploy**, watch `npm ci` and `npm run build` in the build log, then open the successful deployment. Copy its actual frontend origin, usually `https://<project>.vercel.app` or your custom domain. [Vercel project import](https://vercel.com/new/import).
5. In Render open **querydesk-api → Environment**, set `CORS_ORIGINS` to **that exact Vercel origin**, such as `https://querydesk.vercel.app` without a trailing `/`, and choose **Save and deploy**. If you use Preview URLs, add each stable origin separated by commas; changing Preview URLs require allowlist updates. Localhost defaults are not the production origin.
6. When `VITE_API_BASE_URL` changes, use **Vercel project → Deployments → Redeploy** or create a new branch deployment. Vite embeds variables during build; Vercel changes affect only **new deployments**. When Render settings change, use its Environment save/deploy options. [Vercel env deployment behavior](https://vercel.com/docs/environment-variables/managing-environment-variables), [Render environment behavior](https://render.com/docs/configure-environment-variables).

The connection is: **Vercel `VITE_API_BASE_URL` → Render HTTPS API**; **Render `CORS_ORIGINS` → Vercel HTTPS frontend**; **Render `SUPABASE_*` → Supabase**; **Render `GEMINI_API_KEY` → AI Studio**. The frontend never calls Supabase or Gemini directly.

## 8. Verify the deployed application and stored data

Use only disposable documents in a dedicated project for this checklist. **Clear All Files is permanent** for its shared workspace. Never use it to test against files you need to keep.

1. Open the Render URL's `/health`: expect `status: ok`. Open `/ready`: expect `status: ready`. An initial wait on Render Free can be a cold start.
2. Open the Vercel URL: expect the workspace immediately without login. In browser developer tools → **Network**, confirm document requests target `https://<render-service>/api/v1/documents`, with no CORS error or request to localhost.
3. Upload a small disposable TXT or Markdown file with a unique fact, then a second with a different fact. The sidebar should show Uploading/Pending, then processing stages, then Ready. A file may show Failed with an error if extraction or embedding fails; use **Retry processing** after fixing the cause. Uploading identical bytes again should reuse the existing document. Refresh/reopen: both files should remain visible.
4. In Supabase inspect `public.documents`, `public.processing_jobs`, `public.document_chunks`, and **Storage → documents** as in section 2.4. Expect a completed job, nonzero chunk count, 768-dimensional vectors, and an original Storage object. This tests actual storage/indexing; a green Render `/health` alone does not.
5. Select only the first file, ask for its unique fact, and inspect the `[S#]` citation and supporting excerpt. Ask a follow-up referring to that fact. Select only the second file and ask about its distinct fact. The answer must honor the selected scope. Deselect all: the composer should be disabled. Test preview and original download; for PDF, try a cited-page jump.
6. Note the disposable document's UUID and `storage_path` in `public.documents`. Click its **Delete** control and confirm. Refresh: it should disappear. Replace **all four** example UUIDs below with that document's actual UUID in SQL Editor:

   ```sql
   select count(*) as documents_left from public.documents
   where id = '00000000-0000-0000-0000-000000000000'::uuid;

   select count(*) as chunks_left from public.document_chunks
   where document_id = '00000000-0000-0000-0000-000000000000'::uuid;

   select count(*) as jobs_left from public.processing_jobs
   where document_id = '00000000-0000-0000-0000-000000000000'::uuid;

   select count(*) as objects_left from storage.objects
   where bucket_id = 'documents'
     and name like '00000000-0000-0000-0000-000000000000/%';
   ```

   Expect zero for every count. Asking with only other selected files must not retrieve the deleted document.
7. With **only disposable files** remaining, click **Clear All Files**. Read the displayed count and total size, then confirm. Expect an empty sidebar. In SQL Editor:

   ```sql
   select count(*) as documents_left from public.documents;
   select count(*) as chunks_left from public.document_chunks;
   select count(*) as jobs_left from public.processing_jobs;
   select count(*) as objects_left from storage.objects where bucket_id = 'documents';
   ```

   In a dedicated empty test workspace, expect all zero. In an older/shared project, understand what else may remain before interpreting the totals. If Clear All reports failures, cleanup was partial: inspect Render logs and retry **Clear All Files** or individual deletion after fixing the cause. Never claim success while Storage objects remain. Old chat answers may retain copied facts; use **Clear Chat** separately if desired.

## 9. Troubleshooting

| Symptom | Check and action |
| --- | --- |
| Vercel build fails with Node/Vite error | Check **Root Directory = `frontend`**, **Install Command = `npm ci`**, and Node `>=20.19`. `package-lock.json` is inside `frontend/`. Rebuild after changes. |
| Render cannot find `requirements.txt` or import `main` | Set **Root Directory = `backend`**, build `pip install -r requirements.txt`, and start `sh -c 'uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}'`. Set `PYTHON_VERSION=3.12.8`. Check build/deploy logs. |
| `/health` works but `/ready` returns 503 | `/health` checks only the process. `/ready` lists missing `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, or `GEMINI_API_KEY`, or reports `dependency: supabase`. Correct Render values and deploy. Confirm the Supabase project is active. Use its Project URL, not its database connection string. |
| Browser cannot reach backend, or CORS/preflight fails | Vercel `VITE_API_BASE_URL` must be the Render **HTTPS origin**, with no `/api/v1`; redeploy Vercel after changing it. Render `CORS_ORIGINS` must exactly match the browser's `https://…` origin, no trailing slash; deploy Render. Inspect the failed Network request. CORS is not authentication. |
| Missing table/function or `vector` error | Apply migrations 001, 002, 003, **004** in order to the same project and run section 2.2 checks. For an existing project with 001–003 applied, run only 004. Deploy the new backend only after 004 succeeds. QueryDesk needs `extensions.vector`, `search_workspace_*`, and the three batched-processing RPCs. |
| `permission denied`, `service role required`, or Storage 401/403 | Confirm Render has the **legacy service_role JWT** from the same project as `SUPABASE_URL`. An `anon`, publishable, or new secret key does not match this version's JWT-role check. Confirm the `documents` bucket exists and is Private. |
| Document stays Pending or Processing | Check Render service/worker logs and `public.processing_jobs` (`status`, `attempt_count`, `run_after`, `error_message`). A Free instance may be sleeping; open the app or `/health` to wake it. An expired lease can take up to one hour before retry. After fixing a Failed job, use **Retry processing**. |
| Upload fails or document becomes Failed | Read the specific message under the file in the sidebar, then check its `public.documents.error_message` and Render logs by document UUID. For an HTTP 413, check Supabase global/bucket file limits and Render request limits. Standard upload is least reliable for large files; retry on a stable connection. Corrupt, empty, unsupported, password-required, and image-only PDFs may fail with an extraction reason. An owner-protected PDF with an empty user password can be read. A scanned PDF needs OCR outside QueryDesk before upload. |
| Wrong embedding length or no retrieval after changing models | Use `GEMINI_EMBEDDING_MODEL=gemini-embedding-001` and `EMBEDDING_DIMENSIONS=768`. Verify `extensions.vector_dims(embedding) = 768` and ready rows' `embedding_model`. Changing models requires re-indexing; never truncate/pad vectors. |
| Gemini 401, unavailable model, or quota/429 | Verify `GEMINI_API_KEY` in Render, allow a new key time to activate, and use `gemini-3.5-flash-lite` and `gemini-embedding-001`. Check [AI Studio limits](https://aistudio.google.com/rate-limit?timeRange=last-28-days), billing tier, and Render logs. The embedding client retries transient errors but usage limits may still fail. |
| First request is slow or a job pauses | Render Free sleeps after idle. Wait for wake-up and inspect Deploys/Logs. The worker lives in the web process, so it cannot run while that process sleeps. Continuous paid hosting is an operational choice with charges. |
| Delete/Clear All reports Storage cleanup failure | The row remains `deleting` and is excluded from retrieval. Check the bucket, server key, and Render logs. Retry **Retry deletion** or **Clear All Files**. Check both database rows and `storage.objects`; deleting only the row can leave an orphaned original. |

For recurring problems, record the failing HTTP status and Render request ID (`X-Request-ID`) with the service logs. Never paste API keys into issue reports or browser developer tools.

### Applying this fix to the existing deployment

1. In the **same Supabase project used by Render**, open **SQL Editor → New query**. Copy the entire `supabase/migrations/004_batched_processing.sql`, select **Run**, and confirm success. If 001–003 were already applied, do not rerun them. Run the function check in section 2.2 and confirm the three new processing RPCs appear.
2. Put these local code changes on the repository branch that your existing Render and Vercel projects deploy from, using your own version-control workflow. This guide does not perform Git or deployment actions.
3. In **Render → your existing Web Service → Environment**, check `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, and `CORS_ORIGINS`. For the currently observed frontend origin, the CORS value is `https://query-desk-lyart.vercel.app` (no trailing slash). Keep any other trusted origins comma-separated. Do not expose keys. In **Deploys**, choose **Deploy latest commit** (or **Manual Deploy → Deploy latest commit**, depending on the dashboard) after the migration succeeds. Watch **Logs** for startup and `Processing document=<UUID> stage=...` entries; confirm `/health` and `/ready` return 200.
4. In **Vercel → QueryDesk project → Settings → Environment Variables**, confirm `VITE_API_BASE_URL=https://querydesk-ai3j.onrender.com` for Production (no trailing slash). In **Deployments**, redeploy the commit containing the frontend change. This is needed for the specific processing error and the paged text preview to appear in the browser. Confirm the deployed page's Network tab calls that Render origin.
5. In the app, choose **Retry processing** for a failed document **after** Render serves the new code. A text-based document should reach Ready and have chunks in Supabase. A scanned PDF still fails with `No extractable text; scanned documents require OCR`; OCR conversion is required before it can be indexed. Do not delete the original file unless you intend to remove it.

**What happened to the reported PDF:** the deployed backend recorded `Password-protected PDFs are unsupported`. The file has an encrypted flag but decrypts with an empty user password, so that message was a false positive. Once opened, its only page contains images and no extractable text. The revised backend reports the actual OCR requirement. This observation concerns the reported file, not every PDF upload.

## 10. Free-tier and security limits

- **Supabase:** the current Free plan includes a 500 MB database and 1 GB file storage; low-activity Free projects may pause after about a week. Vector indexes and extracted chunks use database space in addition to original Storage files. Check [current pricing](https://supabase.com/pricing) and [project pausing](https://supabase.com/docs/guides/platform/free-project-pausing) before relying on it.
- **Render:** Free web instances sleep after idle and use ephemeral local storage; paid plans can bill for uptime and traffic. The in-process worker runs only while the web service is awake. See [current Free limits](https://render.com/docs/free).
- **Vercel:** Hobby has usage limits; paid plans/add-ons can incur charges. Vercel hosts only the built frontend here, not uploaded files. See [Hobby limits](https://vercel.com/docs/plans/hobby).
- **Gemini:** free model access has project-specific request/token limits. Paid usage is metered; free-tier data terms may differ from paid terms. Check [limits](https://aistudio.google.com/docs/rate-limits) and [pricing/data terms](https://aistudio.google.com/docs/pricing) before uploading sensitive material.
- **Application:** no OCR for scanned PDFs and no TUS resumable upload. Text preview loads indexed chunks in pages of 100; **Load more text** retrieves subsequent pages without silently discarding them. PDF preview uses the browser viewer. Citation validation checks source IDs, not each statement's truth. Chat history can retain excerpts after files are deleted. The simple AI quota is per backend process. Public access to this unauthenticated shared workspace can result in document loss or unexpected charges.
