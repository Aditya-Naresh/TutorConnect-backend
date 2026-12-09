# TutorConnect Backend

API and realtime server for TutorConnect, a management app for tuition centres. Built with Django 6.1, Django Ninja, Channels and Celery on Python 3.14.

The frontend lives in [TutorConnect-frontend](https://github.com/Aditya-Naresh/TutorConnect-frontend).

## Roles

There is no public sign-up. Accounts are created inside the app, and each new user receives an email invite to set a password.

| Role | What they do | Can create |
| --- | --- | --- |
| **Admin** | Everything: all accounts, blocking, assignments, fees, reports | Any role |
| **Sales** | Enrol students and assign them to tutors | Students |
| **Coordinator** | Fee due dates (including moving them), payments, student performance, exam reviews | — |
| **Tutor** | Schedule and run sessions (video and whiteboard), set post-session tests, share notes, review exam papers | — |
| **Student** | Join sessions, take tests, read notes, upload exam papers, see their progress and fees | — |

## Features

- **Sessions.** Tutors schedule sessions with their assigned students. A live room provides WebRTC video and a shared whiteboard. Sessions can be started, completed (with a summary) or cancelled, and participants are notified each time.
- **Post-session tests.** Multiple-choice tests linked to a session or a student. They are auto-marked on submit, and students only see the answers after submitting.
- **Notes.** Text, links and files shared with selected students (or all of them), and pinnable to the student dashboard.
- **Exam papers.** Students upload a marked school paper with their marks. A tutor or coordinator reviews it, can correct the marks, and adds remarks.
- **Performance categories.** Overall score = 60% exam-paper average + 40% test average. Categories:
  - **Excellent:** 85% and above
  - **Good:** 70% and above
  - **Average:** 50% and above
  - **Needs attention:** below 50%
  - **Not assessed:** no data yet

  The score is recomputed automatically whenever a test or exam paper changes.
- **Fees.**
  - Monthly fee records can be generated in bulk.
  - Overdue and due-soon views.
  - **Due-date flipping:** a pending fee's due date can be moved, and a full history of who changed it, when, and why is kept.
  - Payment recording and reminders.
- **Chat and notifications.** WebSocket chat with attachments, following role rules: tutors can only chat with their own students, while admins and coordinators can chat with anyone. Notifications are pushed live.

## Tech

- Django 6.1 with **Django Ninja** (Pydantic 2). OpenAPI docs are at `/api/docs`.
- JWT auth via PyJWT: access + refresh tokens with rotation and revocation.
- Channels 4 + Daphne for WebSockets. Redis is optional in development.
- Celery 5 for email jobs. Tasks run inline when Redis is off.
- SQLite locally, PostgreSQL in production. Local or Azure Blob file storage.

## Quick start (no Docker, no Redis)

Requires Python 3.14 and [uv](https://docs.astral.sh/uv/) (or plain `venv` + `pip`).

```sh
uv venv --python 3.14 .venv
uv pip install -r requirements.txt     # or: .venv/bin/pip install -r requirements.txt
cp .env.example .env                   # USE_REDIS=False and SQLite by default
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo   # optional demo data
.venv/bin/python manage.py runserver 8000
```

### Running Celery

Celery sends the invite, password-reset and reminder emails in the background. It needs Redis, so for development it's optional:

- **Without Redis** (`USE_REDIS=False`, the default): don't start a worker. Tasks run inline inside the web process.
- **With Redis** (`USE_REDIS=True`): start Redis, then run a worker in a second terminal next to the web server:

```sh
redis-server                                                     # or: docker run -p 6379:6379 redis:8-alpine
.venv/bin/celery -A tutorconnect worker --loglevel=info
```

If the broker can't be reached, tasks fall back to running inline, so emails still go out. Docker Compose starts its own worker (the `celery` service). Check it with `docker compose logs -f celery`.

With `USE_REDIS=False`, WebSockets use an in-memory channel layer (single process) and Celery tasks run inline. Invite and reset emails are printed to the terminal.

### Demo accounts (`seed_demo`)

All demo accounts use the password `Demo@12345`:

| Role | Email |
| --- | --- |
| Admin | `admin@demo.tutorconnect.app` |
| Sales | `sales@demo.tutorconnect.app` |
| Coordinator | `coordinator@demo.tutorconnect.app` |
| Tutor | `tutor@demo.tutorconnect.app` |
| Student | `student@demo.tutorconnect.app`, `student2@demo.tutorconnect.app` |

The command is idempotent: run it again any time to top the demo data back up. To create your own first admin instead, run `python manage.py createsuperuser`; superusers get the Admin role.

## Docker Compose

```sh
cp .env.example .env
docker compose up --build
```

This starts Daphne, a Celery worker, PostgreSQL 18 and Redis 8, and runs migrations on start-up. Postgres and Redis are published on host ports `5433` and `6380`.

> **Upgrading an existing setup:** PostgreSQL 18 cannot open a data volume created by an older major version. Either dump and restore your data, or remove the old volume with `docker compose down -v` (this deletes its data).

## Configuration

All settings come from environment variables; see [.env.example](.env.example). The most important ones:

| Variable | Purpose |
| --- | --- |
| `USE_REDIS` | `False` for local development without Redis; `True` in production |
| `FRONTEND` | Frontend URL used in invite and reset links |
| `CORS_ALLOWED_ORIGINS` | Frontend origins allowed to call the API |
| `DB_HOST`, `DB_*` | Use PostgreSQL when `DB_HOST` is set |
| `EMAIL_BACKEND`, `EMAIL_*` | Real SMTP email (the console backend is the default) |
| `USE_AZURE_STORAGE`, `AZURE_*` | Store uploads in Azure Blob |
| `JWT_ACCESS_MINUTES`, `JWT_REFRESH_DAYS` | Token lifetimes |

## API

- REST lives under `/api/`. Interactive docs are at `http://localhost:8000/api/docs`.
- Every error has the same shape: `{"detail": "...", "errors": {"field": ["message"]} | null}`.
- Authenticate with `Authorization: Bearer <access>`. Refresh tokens via `POST /api/accounts/token/refresh/`.
- WebSockets authenticate with `?token=<access>`:
  - `/ws/notifications/`
  - `/ws/chat/<user_id>/`
  - `/ws/chat-notifications/`
  - `/ws/session/<session_id>/`

| Router | Covers |
| --- | --- |
| `/api/accounts/` | Login, refresh, logout, forgot or set password, profile, tutor subjects and certificates |
| `/api/users/` | Account management, my-students |
| `/api/assignments/` | Student ↔ tutor assignments |
| `/api/dashboard/` | Role-specific dashboard data |
| `/api/sessions/` | Sessions and their start, complete and cancel actions |
| `/api/tests/`, `/api/notes/`, `/api/exam-papers/` | Academics |
| `/api/performance/` | Category overview and per-student reports |
| `/api/fees/` | Fee records, summary, generate, flip due date, mark paid, remind |
| `/api/notifications/`, `/api/chat/` | Messaging |

## Tests

```sh
USE_REDIS=False .venv/bin/python manage.py test tests
```

CI (`.github/workflows/ci.yml`) runs the suite on Python 3.14. Render deploys from `main` using `./build.sh`.
