# Oota CFO

AI-powered financial intelligence assistant for restaurant businesses.

## Monorepo Structure

```text
OotaCFO/
├── frontend/   # React + TypeScript + TanStack Start (Nitro SSR) + Tailwind CSS v4
├── backend/    # Python + FastAPI + SQLAlchemy 2.x + Alembic + Celery
├── docs/       # Architecture, API contract, data dictionary, financial integrity rules
└── render.yaml # Render multi-service deployment blueprint
```

## Frontend (`frontend/`)

Requires Node.js 20+ and npm.

```sh
cd frontend
npm ci
npm run dev
```

Verification commands:

```sh
cd frontend
npm test
npm run lint
npx tsc --noEmit
npm run build
```

See [frontend/.env.example](frontend/.env.example) for public `VITE_*` configuration. Leave `VITE_API_BASE_URL` unset to run in preview mode.

## Backend (`backend/`)

Requires Python 3.12+.

```sh
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Verification commands:

```sh
cd backend
pytest
```

See [backend/.env.example](backend/.env.example) for backend environment variables. Backend secrets must never be placed in `frontend/`.

## Documentation (`docs/`)

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — System boundaries and component responsibilities
- [docs/API_CONTRACT.md](docs/API_CONTRACT.md) — Async upload, status polling, history, and admin auth contract
- [docs/DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md) — Workbook/CSV schema mapping template (pending workbook review)
- [docs/FINANCIAL_INTEGRITY.md](docs/FINANCIAL_INTEGRITY.md) — Non-negotiable financial accuracy and SQL security rules
