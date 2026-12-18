# QueryDesk

QueryDesk is a local document assistant. Upload PDF, DOCX, PPTX, or TXT files, then generate summaries and ask questions using Gemini. Phase 1 stores files and extracted text locally.

## Requirements

Python 3.11+ and Node.js 20+. A Gemini API key is needed for summaries and answers. Uploads and document management work without one.

## Start on Windows PowerShell

In the project folder, set up and start the backend:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set GEMINI_API_KEY to your key
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```

In a second terminal, start the frontend:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The frontend defaults to http://localhost:8000 for API calls. To change it, copy `frontend/.env.example` to `frontend/.env` and edit `VITE_API_URL`.

## Structure and flow

- `frontend/src/`: React, TypeScript, Tailwind CSS interface and API client
- `backend/routes/`: document and chat endpoints
- `backend/services/`: extraction, Gemini calls, and future RAG services
- `backend/data/`: ignored local uploads, extracted text, and JSON metadata

Current flow: upload → validate → extract text → store locally → send document context to Gemini → show answer. Documents are limited to 10 MB. Summaries and answers require the document text to fit within `max_context_chars` in `backend/config.py` (100,000 characters by default). Scanned PDFs require OCR and are not supported.

Future RAG flow: extraction → chunking → Gemini embeddings → Supabase pgvector storage → similarity search → relevant chunk retrieval → Gemini answer generation. The chunking, embeddings, and retrieval files remain unimplemented until that phase.
