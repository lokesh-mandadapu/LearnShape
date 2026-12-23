# LearnShape Backend

FastAPI modular-monolith backend for **LearnShape** (*"Turn learning material into the form that helps you understand it best."*).

## Architecture Overview

```text
app/
├── api/v1/          # Thin REST routers (auth, users, documents, health)
├── core/            # Env config, logging, Argon2/JWT security, errors, auth deps
├── db/              # SQLAlchemy 2.0 base, PostgreSQL/JSONB mixins, session factory
├── models/          # Relational ORM entities (users, documents, knowledge, learning, games, learner)
├── repositories/    # User-scoped data access (UserRepository, DocumentRepository, KnowledgeRepository)
├── schemas/         # Pydantic v2 DTOs
├── services/        # Business logic & Document Intelligence pipeline
└── storage/         # StorageBackend protocol (LocalDiskStorage now, AzureBlobStorage stub)
```

Preserved baseline modules:
- `document_processing.py` — core conservative heading detection and chunking
- `test_processing.py` — 14 unit tests covering structure & chunking invariants
- `uploads/*.pdf` — original uploaded PDFs (never modified or overwritten)

## Document Intelligence Pipeline

```text
PDF Upload -> Validation -> Storage (UUID key + SHA-256) -> Document Record (QUEUED)
  -> EXTRACTING (PyMuPDF + page-level Tesseract OCR fallback)
  -> STRUCTURING (document_processing + conservative list/code/table classification)
  -> CHUNKING (document_processing + tiny-chunk merge + full provenance)
  -> ORGANIZING (deterministic Subject -> Chapter -> Topic -> Concept -> SourceReference)
  -> COMPLETED | PARTIALLY_COMPLETED | FAILED
```

### OCR Behavior
- Uses `TESSERACT_CMD` from `.env` (or falls back to `tesseract` on `PATH`); no hardcoded machine paths.
- Digital pages meeting `OCR_MIN_TEXT_CHARS` (default `30`) skip OCR completely.
- Sparse/scanned pages trigger OCR using `OCR_DPI` (default `200`) and `TESSERACT_LANG` (default `eng`).
- Mixed digital + scanned PDFs are supported; each page records `extraction_method` (`pymupdf` or `ocr`) and `page_metadata`.
- OCR failures are isolated per page: if healthy pages succeed, the document completes as `PARTIALLY_COMPLETED` rather than losing all extracted content.

### Knowledge Organization & Provenance
- Organizes extracted structure deterministically into:
  `Document -> Subject -> Chapter -> Topic -> Concept -> SourceReference`
- Every `Topic` and `Concept` stores real `SourceReference` rows pointing to `document_chunks.id`, `page_number`, `excerpt`, and `extraction_method`.
- Uncertain/duplicate concepts with matching normalized names are **never merged** — both rows are preserved with `is_duplicate_candidate=True`.
- **No AI fabrication:** When `AI_PROVIDER=none` (default in Prompt 5), `semantic_status` is explicitly reported as `PENDING_AI`, chapter/topic summaries remain `null`, concept `explanation` remains `null`, and structural anchor concepts / explicit `Term: Definition` lines are clearly tagged with their `origin`.

### Processing States
`UPLOADED`, `QUEUED`, `PROCESSING`, `EXTRACTING`, `EXTRACTED`, `STRUCTURING`, `CHUNKING`, `ORGANIZING`, `ANALYZING`, `COMPLETED`, `PARTIALLY_COMPLETED`, `FAILED`.

Retries (`POST /api/v1/documents/{id}/retry`) reuse the original PDF, clear derived child rows inside a transaction so no duplicates are created, increment `processing_attempts`, and retain the `processing_jobs` audit trail.

## API Endpoints (`/api/v1`)

| Method | Endpoint | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/auth/register` | Public | Register account (Argon2id + JWT) |
| `POST` | `/auth/login` | Public | Authenticate user |
| `POST` | `/auth/guest` | Public | Create a short-lived, isolated guest session |
| `POST` | `/auth/guest/refresh` | Bearer | Refresh an active guest token |
| `POST` | `/auth/logout` | Bearer | Revoke current token (`jti`) |
| `GET` | `/users/me` | Bearer | Get current profile |
| `PATCH` | `/users/me` | Bearer | Update current profile |
| `POST` | `/users/me/change-password` | Bearer | Change password & revoke all active sessions |
| `POST` | `/documents` | Bearer | Upload PDF, validate, queue background pipeline |
| `GET` | `/documents` | Bearer | Paginated list of current user's documents |
| `GET` | `/documents/{id}` | Bearer | Document metadata & summary counts |
| `GET` | `/documents/{id}/status` | Bearer | Current stage, progress counts, job history |
| `GET` | `/documents/{id}/structure` | Bearer | Section tree, block counts, layout limitations |
| `GET` | `/documents/{id}/knowledge` | Bearer | Hierarchy with provenance & `semantic_extraction` status |
| `GET` | `/documents/{id}/pages` | Bearer | Extracted pages with extraction method metadata |
| `GET` | `/documents/{id}/chunks` | Bearer | Ordered chunks with page & section provenance |
| `POST` | `/documents/{id}/retry` | Bearer | Retry processing without duplicating records |

Legacy prototype routes (`/`, `/upload`, `/extract/{file_id}`) remain available for backward compatibility.

## Setup, Migrations & Tests

```powershell
cd "B:\My Projects\LearnShape\backend"

# Install dependencies
.\venv\Scripts\python.exe -m pip install -r requirements.txt

# Apply PostgreSQL migrations (non-destructive)
.\venv\Scripts\alembic.exe upgrade head
.\venv\Scripts\alembic.exe current

# Run dev server
.\venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000

# Run full test suite
.\venv\Scripts\python.exe -m pytest -v
.\venv\Scripts\python.exe -m unittest test_processing.py -v
```

## Public demo deployment

The public demo keeps the existing `user_id` ownership boundary. Guest sessions use a random session identifier, expire after 24 hours of inactivity by default, allow at most two active PDF uploads, and have a configurable per-hour Gemini request budget. Guest records and their derived learning/game data are deleted by the periodic cleanup task; guest PDFs also expire 24 hours after upload. The cleanup schedule can delay physical deletion by up to its configured interval.

### Render backend

Create a Render Web Service from this repository using the root `render.yaml`. It builds `backend/Dockerfile` with `backend/` as the Docker context. The image installs Tesseract OCR and English language data, applies migrations, then starts Uvicorn. No database is provisioned by the blueprint: create/select a managed PostgreSQL database separately and set its connection string in `DATABASE_URL`.

The equivalent commands from the `backend/` directory are:

```sh
docker build -t learnshape-api .
python -m alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}" --proxy-headers --forwarded-allow-ips='*'
```

`Dockerfile` runs `python -m alembic upgrade head` before Uvicorn at container start. The readiness check is `/health/ready`.

Set these Render values before the service starts:

- Required secrets/manual values: `DATABASE_URL` (remote managed PostgreSQL URL), `JWT_SECRET_KEY` (at least 32 random characters), `CORS_ORIGINS` (the exact Vercel origin), and `AI_API_KEY`.
- Provider: `AI_PROVIDER=gemini`, `AI_MODEL=gemini-2.5-flash`, `AI_MAX_RETRIES=1`.
- Resource controls: `MAX_UPLOAD_SIZE_MB=15`, `MAX_ACTIVE_UPLOADS_PER_GUEST=2`, `GUEST_SESSION_EXPIRY_HOURS=24`, `GUEST_DOCUMENT_EXPIRY_HOURS=24`, `GUEST_AI_REQUESTS_PER_HOUR=10`, `GUEST_SESSIONS_PER_IP_PER_HOUR=5`, and `GUEST_CLEANUP_INTERVAL_MINUTES=15`.
- Runtime: `APP_ENV=production`, `DEBUG=false`, `STORAGE_BACKEND=local`, `STORAGE_LOCAL_DIR=/tmp/learnshape-uploads`, `TESSERACT_CMD=/usr/bin/tesseract`, and `TESSERACT_LANG=eng`.

Render's local filesystem is ephemeral. Uploaded PDFs may disappear after a restart or redeploy; the database retains derived records only until their guest expiry, and retrying a document whose source file is missing returns an explicit error. Do not mount or configure a persistent disk unless long-term document storage is intentionally introduced later.

### Vercel frontend

Set the Vercel project root directory to `frontend`, use `npm run build` as the build command, and `dist` as the output directory. Set `VITE_API_BASE_URL` to the public backend API root, for example `https://<render-service>.onrender.com/api/v1`. This value is public; do not put Gemini, database, or JWT secrets in any `VITE_` variable. `frontend/vercel.json` provides SPA route fallback.

### Fresh PostgreSQL database

The additive migration chain can be applied with:

```sh
cd backend
python -m alembic upgrade head
python -m alembic current
```

The Docker startup runs the same upgrade automatically. Never use the local development `DATABASE_URL` for the Render service.

## Current Limitations & Prompt 6 Scope
- Semantic concept extraction, rich summaries, explanations, analogies, stories, questions, and adaptive content generation require **Prompt 6**'s live AI provider integration.
- Complex multi-column PDFs, nested tables, diagrams, and handwritten math may lose exact spatial formatting during text extraction.
- Detected table-like blocks are stored as linearized text rather than structured cells.
- Background execution currently uses FastAPI `BackgroundTasks` (no Redis/Celery queue).
