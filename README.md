# TriageHub

[![CI](https://github.com/quietwithsuborno/triagehub/actions/workflows/ci.yml/badge.svg)](https://github.com/quietwithsuborno/triagehub/actions/workflows/ci.yml)

An AI-powered helpdesk and ticket management system built with Django and Django REST Framework.

Users submit support tickets, agents handle them, and admins manage everything. When a customer submits a ticket, an AI reads it and fills in the category, the priority and a one-sentence summary. If the AI is slow, down or gives an unusable answer, the ticket is still created with default values.

A knowledge assistant answers questions about PrismERP from its public documentation ([docs.prismerp.net](https://docs.prismerp.net/)), with links to the pages it used. It also drafts replies to tickets for agents, and gives each module a short overview with a flowchart.

## Status

Phase 1 (core backend), Phase 2 (PostgreSQL and Docker), Phase 3 (JWT authentication and API docs), Phase 4 (AI triage), Phase 5 (knowledge assistant) and Phase 6 (ticket history, reopen, re-triage, dashboard numbers, soft delete, more documentation) are complete.

Phase 7 (a web interface in plain HTML, CSS and JavaScript) and Phase 8 (fixes from two code audits, production settings, Docker hardening, continuous integration and deployment) are complete as well.

The app runs at https://triagehub.onrender.com/app/ (free plan, so the first visit after a quiet spell can take about a minute while the server wakes up). See "Deployment" below.

## Features

- User registration and login with three roles: user, agent, admin
- Ticket create, list, update and delete, with status and priority. Deleting is a soft delete: an admin can restore the ticket, and its history is kept
- A history of every change to a ticket (status, priority, category, assignee, delete and restore), with who made it and when
- Comments on tickets, with private internal notes for agents
- Role-based permissions: users see only their own tickets, agents and admins see all
- Filtering (status, priority, category), search and pagination
- Django admin panel at an address set in `.env`, with a limit on wrong passwords. Tickets and comments are read-only there, so nobody can change or erase them without a trace
- Automated tests, run by GitHub Actions on every pull request
- JWT authentication with access and refresh tokens
- Interactive API documentation with Swagger (OpenAPI 3)
- AI triage of new tickets: category, priority and summary
- Questions answered from the PrismERP documentation, in English, Bangla or Banglish, with source links
- Reply drafts for agents, written from the documentation (never sent to the customer automatically)
- Module overviews: a summary in English and Bangla and a Mermaid flowchart for each module
- Works with any AI provider that has an OpenAI-compatible API, chosen in `.env`
- A log of every AI call (result, tokens, time, errors) in the admin panel
- Rate limits on login, registration, ticket creation, questions and reply drafts
- A web interface for customers and support staff (see "Web Interface" below)
- Logging out cancels the refresh token on the server, and a strict Content Security Policy lets the pages run only their own scripts

## Tech Stack

- Python, Django, Django REST Framework
- django-filter
- PostgreSQL with pgvector (vector search)
- Docker and Docker Compose
- Simple JWT
- drf-spectacular
- openai (Python library, used to talk to any OpenAI-compatible AI provider)
- requests and Beautiful Soup (reading the documentation pages)
- Web interface: plain HTML, CSS and JavaScript served by Django, no framework and no build step
- gunicorn and WhiteNoise in production
- GitHub Actions (CI), Render (web server) and Neon (PostgreSQL) for the live app

## Getting Started

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and running.

1. Clone the repository and go into the folder.
2. Create your `.env` file from the example, then open it and set a new `SECRET_KEY`:

```bash
   copy .env.example .env
```

3. Build and start the containers:

```bash
   docker compose up --build -d
```

4. Create the database tables and an admin account:

```bash
   docker compose exec web python manage.py migrate
   docker compose exec web python manage.py createsuperuser
```

5. Log in to the admin panel and add the ticket categories, for example Account, Billing, Bug, Feature Request and General. The AI can only choose from the categories that exist here.

The web interface is at `http://127.0.0.1:8000/app/`, the API at `http://127.0.0.1:8000/api/v1/` and the admin panel at `http://127.0.0.1:8000/admin/`.

## Web Interface

Open http://127.0.0.1:8000/app/ and log in. New customers can create an account from the login page.

What each person sees depends on their role:

| Page | Address | Customer (user) | Support staff (agent, admin) |
|---|---|---|---|
| Dashboard | `/app/dashboard/` | no | ticket numbers by status, priority and category, resolution time, AI triage results |
| Tickets | `/app/tickets/` | their own tickets | every ticket, with who opened it and who it is assigned to |
| New ticket | `/app/tickets/new/` | yes, and the AI's category, priority and summary are shown right after saving | yes |
| One ticket | `/app/tickets/<id>/` | description, public comments, status history, reopen a resolved ticket | everything, plus internal notes, changing status, priority, category and assignee, delete, and AI help (suggested category and priority, reply draft) |
| Assistant | `/app/assistant/` | questions about PrismERP, module overviews and flowcharts | the same |

Notes:

- An account made with `createsuperuser` gets the role `user`. To see the staff pages, open the account in the admin panel and set its role to `agent` or `admin`.
- AI triage of new tickets and the "Suggest category and priority" button work only when `AI_TRIAGE_ENABLED=True` in `.env`. After changing `.env`, run `docker compose up -d web` (a plain `restart` keeps the old values). The assistant and reply drafts use the AI whenever they are asked.
- The login is kept in the browser tab (`sessionStorage`): closing the tab logs you out, and each tab logs in on its own.
- The flowcharts are drawn with Mermaid. Its script is part of this project (`frontend/static/frontend/vendor/`), so no outside site is needed.
- After changing a CSS or JavaScript file, reload the page with Ctrl+F5 so the browser does not keep the old file.
- With `DEBUG=True` the pages come from Django's development server. With `DEBUG=False` (on a server) gunicorn runs the app and WhiteNoise serves the CSS and JavaScript.

## API Documentation

Open http://127.0.0.1:8000/api/docs/ to see all endpoints in Swagger UI and try them in the browser.

The API map is shown only when `DEBUG=True`, or when `.env` says `API_DOCS=True`. On the live server it is off, so `/api/docs/` returns 404.

## Authentication

The API uses JWT tokens.

1. Log in to get an access token and a refresh token:

   ```
   POST /api/v1/auth/login/
   {"username": "your-username", "password": "your-password"}
   ```

2. Send the access token with every request:

   ```
   Authorization: Bearer <access-token>
   ```

3. The access token expires after about 5 minutes. Get a new one with the refresh token:

   ```
   POST /api/v1/auth/refresh/
   {"refresh": "<refresh-token>"}
   ```

In Swagger, log in with `/api/v1/auth/login/`, then click **Authorize** and paste the access token.

## AI Triage

AI triage is off by default, so the project runs without any API key. To turn it on, set these lines in your `.env` and restart the web container:

```
AI_TRIAGE_ENABLED=True
AI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
AI_API_KEY=your-key
AI_MODEL=gemini-flash-lite-latest
AI_TIMEOUT_SECONDS=10
```

```bash
docker compose up -d --force-recreate web
```

The example uses Google Gemini. Any provider with an OpenAI-compatible API works (for example OpenAI or Groq): change `AI_BASE_URL`, `AI_API_KEY` and `AI_MODEL` only. No code change is needed. Never commit a real key; `.env` is in `.gitignore`.

How it works:

- **Customer tickets** get category, priority and summary from the AI.
- **Agent and admin tickets** keep the category and priority the agent chose; the AI only writes the summary.
- **If the AI fails** (timeout, network, wrong key, or an answer that does not pass validation), the ticket is still created with the defaults: priority medium, no category, empty summary.
- **Every AI call is logged** in the admin panel under **AI logs**, with the status, the AI's raw answer, token counts and the time it took. Check there first when something looks wrong.

Common errors in the AI log:

| Error | Meaning | What to do |
| --- | --- | --- |
| 404 | The model name does not exist at this URL | Check `AI_MODEL` and `AI_BASE_URL` |
| 401 or 403 | The key is wrong or not allowed | Check `AI_API_KEY` |
| 429 | The provider's rate limit was reached | Wait, or use a paid plan |
| 503 | The provider is busy right now | Try again later, or use a less busy model |

Cost: one ticket uses about 325 input and 40 output tokens. With a small model such as Gemini Flash-Lite on a paid plan, that is roughly 5 US cents per 1,000 tickets. The free tier of Gemini is enough for testing, but Google may use free-tier data to improve its products, so use a paid plan for real customer data.

## Knowledge Assistant

The assistant uses the same `AI_BASE_URL`, `AI_API_KEY` and `AI_MODEL` as triage (it does not need `AI_TRIAGE_ENABLED`), plus an embedding model. Add this line to `.env`:

```
EMBEDDING_MODEL=gemini-embedding-2
```

### How it works

1. **Fetch:** the documentation pages are read and saved, split into chunks by heading. Images on the pages are described by the AI and saved as chunks too.
2. **Embed:** every chunk gets an embedding (a list of 768 numbers that stands for its meaning), stored in PostgreSQL with pgvector.
3. **Search:** a question is embedded the same way, and the 5 chunks closest in meaning are found.
4. **Answer:** the AI writes the answer from those chunks only. The code checks the answer before anyone sees it: the sources must be real chunks, the text must use only Bangla or Latin letters, and the links are built by the code, never written by the AI. If a check fails, the AI is asked once more.

The answer is in the language of the question: English, Bangla, or Banglish (Bangla written in Latin letters). When the documentation has no answer, the user gets a fixed message suggesting they send the question to the support team.

### Filling the knowledge base

Run these once, in this order:

```bash
docker compose exec web python manage.py fetch_docs https://docs.prismerp.net/ --limit 50
docker compose exec web python manage.py describe_images --limit 20
docker compose exec web python manage.py embed_chunks --limit 200
docker compose exec web python manage.py build_overviews
```

- `fetch_docs` reads up to `--limit` pages, starting from the given address and following its links, with a pause between pages.
- `describe_images` and `embed_chunks` do a limited number at a time because of free-tier limits. Run them again until they report nothing left.
- Running any of them again is safe: pages, images, chunks and modules that have not changed are skipped.

To check the quality:

```bash
docker compose exec web python manage.py search_docs "How do I create a purchase invoice?"
docker compose exec web python manage.py evaluate_answers --output evaluation_results.csv
```

`search_docs` shows which chunks a question finds, without asking the AI. `evaluate_answers` asks the 23 test questions in `knowledge/evaluation_questions.json` (20 about the documentation, 3 that must get "not found") and writes the answers to a CSV file. Last full run (3 December 2026): 22 of 23 passed; the other one failed because the AI provider returned an error.

A question whose closest chunk is not similar enough (score below `MIN_SCORE` in `knowledge/answer.py`) gets "not found" at once, without calling the AI.

### Endpoints

| Method | URL | Who | What |
| --- | --- | --- | --- |
| POST | `/api/v1/knowledge/ask/` | Logged-in users | Ask a question; returns `found`, `answer` and `sources` |
| GET | `/api/v1/knowledge/modules/` | Logged-in users | All module overviews |
| GET | `/api/v1/knowledge/modules/{module}/` | Logged-in users | One module: summary in English and Bangla, and a Mermaid flowchart |
| POST | `/api/v1/tickets/{id}/suggested-reply/` | Agents and admins | A reply draft for a ticket, from the documentation |

The reply draft is never sent to the customer. The agent reads it, changes it if needed, and posts it as a comment. Customers get `403`.

When the AI is busy or its answer fails the checks twice, these endpoints return `503`. Every AI call (answers, embeddings, image descriptions, overviews) is in the admin panel under **AI logs**.

### Known limitations

- **Two questions in one message:** the question is split into its parts and each part is searched (Phase 6), but three or more topics in one message can still miss a part.
- **Free-tier model:** `gemini-flash-lite-latest`. Bigger free models timed out or reached the daily limit. Answers should be tested again with a paid key.
- **Part of the documentation only:** 4 of the 10 modules of docs.prismerp.net are loaded so far. Questions about other modules get "not found" until the rest is fetched.
- **Data:** with the free tier, only the public documentation and sample tickets go to the AI. Real customer data only with a paid plan.

## Rate Limits

Too many requests in a short time get `429 Too Many Requests`:

| What | Limit |
| --- | --- |
| Requests without login (login, register), per IP address | 20 per minute |
| Requests by one logged-in user | 120 per minute |
| New tickets by one user | 30 per hour |
| Questions to the knowledge assistant by one user | 20 per hour |
| Reply drafts by one agent | 60 per hour |
| AI re-triage by one agent | 30 per hour |
| Login tries on the admin panel, per IP address | 10 per hour |

The limits are in `REST_FRAMEWORK` in `config/settings.py`.

Limits per IP address work only when `NUM_PROXIES` in `.env` matches the number of proxies in front of the app: 0 on your own computer, 3 on Render today (measured from the server's logs). Too low, and every user shares one limit; too high, and anyone can get around it by sending a fake `X-Forwarded-For` header.

## Running Tests

```bash
docker compose exec web python manage.py test
```

Tests never call a real AI or read real web pages, even when the AI is turned on in `.env`; they use fakes instead.

On Windows, `.\check.ps1` runs almost the same checks as CI inside Docker: it formats the code with Black, then runs the missing-migrations check, all tests and the deploy check. `.\check.ps1 -Audit` adds `pip-audit`.

## Continuous Integration

Every pull request and every push to `main` runs `.github/workflows/ci.yml` on GitHub Actions:

- Black formatting check
- missing migrations check
- all tests, against PostgreSQL with pgvector
- `manage.py check --deploy` with production settings
- `pip-audit` for known security problems in the packages
- a Docker image build, started the way a server starts it, which must answer `/health/`

`main` is protected: changes go through a branch and a pull request, and are merged only when CI is green.

## Deployment

The live app runs on two free services:

- **Render** builds the `Dockerfile` and runs it. Every merge to `main` deploys again on its own. At start, `start.sh` runs `migrate` and `createcachetable`, then starts gunicorn.
- **Neon** is the PostgreSQL database, with pgvector. Render's own free database is deleted after 30 days, so it is not used.

The settings live in Render's Environment page, never in the repository. On top of the local `.env` values, a server needs `DEBUG=False`, `HTTPS=True`, its own `SECRET_KEY`, `ALLOWED_HOSTS`, a hard-to-guess `ADMIN_URL`, `NUM_PROXIES=3`, `DB_SSLMODE=require` and the Neon database settings. `/health/` answers `ok` for Render's health check.

Backups: Neon's free plan can restore only the last 6 hours. On Windows, `.\check.ps1 -NeonBackup` saves a full copy of the Neon database into `backups\`, restores it into a throwaway container and compares the row counts of both. Run it every week, before merging any pull request that has a migration (Render runs migrations on its own when it deploys), and the day before a demo.

Free plan limits: the web service sleeps after 15 minutes without visitors and takes about a minute to wake up, and only public documentation and sample tickets are used with the free AI key.
