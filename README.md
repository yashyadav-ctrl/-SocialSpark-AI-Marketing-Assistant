# AI-Powered Social Media Marketing Assistant (Day 1)

A modular FastAPI web application that helps business owners and marketing professionals generate AI-powered social media content calendars using **Groq Cloud** and store them in **MySQL**.

This repository contains the **Day 1** implementation: project foundation + **Module A: Content Calendar Generator**.

---

## Day 1 Implementation Scope

Day 1 delivers a working end-to-end prototype for generating and managing social media content calendars:

- FastAPI backend with modular architecture
- MySQL database integration (SQLAlchemy ORM)
- Groq Cloud API integration for real calendar generation
- Jinja2 + HTML/CSS dashboard (no Streamlit, no frontend framework)
- Calendar generation, validation, persistence, history, and detail views
- Automated tests with mocked Groq-compatible OpenAI client calls

> **Not included on Day 1 (planned for later):** Caption & Hashtag Generator, Sentiment Analysis, automatic social media publishing.

---

## Features Implemented

- **Content Calendar Generator (Module A)**
  - Accepts real business inputs (name, niche, audience, platform, goal, date range, frequency, tone, optional campaign focus)
  - Supported platforms: Instagram, Facebook, LinkedIn, and X
  - Generates a structured content calendar using Groq Cloud via the official OpenAI Python SDK
  - Validates Groq JSON output before saving
  - Saves business profile + generated calendar to MySQL
- **Dashboard UI (HTML/CSS/Jinja2)**
  - Professional SaaS-style layout with sidebar navigation
  - Stats cards (total calendars, total business profiles, recent activity) from real DB data
  - Calendar generation form with client-side + server-side validation
  - Generated calendar results table
  - Recent calendars section
- **Calendar History**
  - Paginated history page with saved calendar records
  - Calendar detail page for each saved calendar
- **API Endpoints**
  - Generate calendar, retrieve calendar, list history, health check
- **Reliability & Safety**
  - Pydantic input/output validation
  - Centralized logging
  - Graceful error handling (missing API key, Groq API errors, DB errors, malformed AI response)
  - No secrets hardcoded; environment-variable configuration
  - No fake calendar data is generated when the API is unavailable

---

## Technology Stack

| Component | Technology |
|---|---|
| Programming language | Python 3.11 / 3.12 |
| Backend | FastAPI |
| Frontend | HTML5, CSS3, Jinja2 (Bootstrap 5 via CDN for layout utilities) |
| Generative AI | Groq Cloud API (official `openai` Python SDK, OpenAI-compatible endpoint) |
| Database | MySQL |
| ORM | SQLAlchemy |
| DB Driver | PyMySQL |
| Validation | Pydantic / pydantic-settings |
| Env management | python-dotenv |
| Package management | uv |
| Testing | Pytest, HTTPX |

---

## Project Architecture

The app follows a modular, layered structure:

- **API layer** (`app/api/routes`): HTTP endpoints and request/response handling
- **Service layer** (`app/modules/content_calendar/service.py`): business logic, prompt orchestration, AI response validation
- **Core layer** (`app/core`): Groq client, prompts, logging config
- **Data layer** (`app/database`): SQLAlchemy engine/session, ORM models, repository
- **UI layer** (`app/templates`, `app/static`): Jinja2 pages and CSS
- **Schemas** (`app/modules/content_calendar/schemas.py`): Pydantic request/response models

This separation makes it straightforward to add Day 2 modules (Caption & Hashtag Generator, Sentiment Analysis) without rewriting existing code.

---

## Prerequisites

- **Python 3.11 or 3.12**
- **uv** (Python package manager)
- **MySQL Server** (local or remote)
- A **Groq Cloud API key** (for real calendar generation)

---

## Python and uv Setup (Windows PowerShell)

Check versions:

```powershell
python --version
uv --version
```

If `uv` is not installed, install it (see the official uv docs) and reopen PowerShell.

---

## MySQL Database Setup

1. Make sure MySQL Server is running.
2. Create a database user/password you can use locally (or use an existing one).
3. The app will attempt to create the database automatically on startup if it does not exist.

Default database name (from config):

```text
social_media_assistant_db
```

You can also create it manually in MySQL:

```sql
CREATE DATABASE IF NOT EXISTS social_media_assistant_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
```

---

## Environment Variable Configuration

1. Copy the example file to `.env`:

```powershell
Copy-Item .env.example .env
```

2. Edit `.env` and set your values:

```env
# Environment
APP_ENV=development
DEBUG=True

# Groq Cloud
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-120b
GROQ_REQUEST_TIMEOUT_SECONDS=60

# MySQL
DB_HOST=localhost
DB_PORT=3306
DB_USER=root
DB_PASSWORD=your_mysql_password
DB_NAME=social_media_assistant_db
```

### Getting a Groq Cloud API key

1. Go to the [Groq Console](https://console.groq.com/).
2. Sign in (or create a Groq account).
3. Open the API keys section and create a new API key.
4. Copy the key immediately and store it securely.
5. Put the key in `GROQ_API_KEY` in `.env`, then restart the app.

`GROQ_MODEL` controls which Groq model is used. The default is `openai/gpt-oss-120b`.

`GROQ_REQUEST_TIMEOUT_SECONDS` controls the request timeout (in seconds) for Groq API calls.

The app talks to Groq's OpenAI-compatible endpoint at:

```text
https://api.groq.com/openai/v1
```

If the key is missing, the app will still start, but calendar generation will return a clear configuration error (no fake calendar data is generated).

---

## Installation Instructions

From the project root (`D:\social_media`):

```powershell
uv sync --extra dev
```

This creates/uses a virtual environment and installs runtime + dev dependencies, including the official `openai` SDK used for Groq API calls.

---

## Application Startup Commands

Run the FastAPI app (development):

```powershell
uv run uvicorn app.main:app --reload
```

Or use the convenience script:

```powershell
uv run python run.py
```

Open the dashboard:

- http://127.0.0.1:8000/

---

## API Endpoint Documentation

### 1. Dashboard
- **GET** `/`
- **Purpose:** Render the main dashboard UI.

### 2. Generate Content Calendar
- **POST** `/api/calendar/generate`
- **Purpose:** Validate input, generate a calendar via Groq Cloud, validate the AI response, save to MySQL, return the saved result.
- **Request body (JSON):**

```json
{
  "business_name": "Urban Brew Cafe",
  "business_description": "Cafe serving coffee, desserts and breakfast.",
  "target_audience": "Students and working professionals aged 18-35",
  "platform": "Instagram",
  "marketing_goal": "Increase local awareness and store visits",
  "start_date": "2026-12-18",
  "end_date": "2026-12-31",
  "posting_frequency": 5,
  "brand_tone": "Friendly and youthful",
  "special_focus": "New cold coffee menu"
}
```

- **Success response:** `201 Created` with saved calendar ID and generated calendar JSON.

### 3. Get Calendar Detail (API)
- **GET** `/api/calendar/{calendar_id}`
- **Purpose:** Retrieve one saved calendar by ID.

### 4. Calendar History (API)
- **GET** `/api/history/calendars?limit=10&offset=0`
- **Purpose:** List previously generated calendars (paginated).

### 5. Calendar Detail Page (UI)
- **GET** `/calendar/{calendar_id}`
- **Purpose:** Render a saved calendar detail page.

### 6. History Page (UI)
- **GET** `/history?limit=10&offset=0`
- **Purpose:** Render calendar history page.

### 7. Health Check
- **GET** `/health`
- **Purpose:** Check app status, DB connectivity, and Groq configuration.

---

## Testing Instructions

Run all tests:

```powershell
uv run pytest -q
```

Notes:
- Tests mock the Groq-compatible OpenAI client (no real Groq key required) and make no real API calls.
- Tests use mocked repository operations for automation so no external production database is required (the real app uses MySQL only).

---

## Version Control

The project uses Git. To initialize a repository:

```powershell
git init
git add .
git commit -m "Implement Day 1 content calendar generator"
```

The `.env` file and virtual environment are ignored by `.gitignore`.

---

## Troubleshooting

### App starts but calendar generation fails with "GROQ_API_KEY is not configured"
- Add your Groq API key to `.env` (`GROQ_API_KEY=...`) and restart the app.

### "Groq API authentication failed"
- Verify that `GROQ_API_KEY` is correct and has not been revoked.

### "Groq API credits or quota are insufficient"
- Check your Groq account billing/credits and available quota.

### "Groq API rate limit exceeded"
- Wait and retry. Reduce the number of simultaneous generation requests.

### Timeout or connection errors
- Increase `GROQ_REQUEST_TIMEOUT_SECONDS` in `.env` and restart the app.
- Verify network access to `https://api.groq.com/openai/v1`.

### MySQL connection errors
- Confirm MySQL is running.
- Verify `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, and `DB_NAME` in `.env`.
- Ensure the MySQL user has permission to create databases/tables (or create the DB manually).

### `Access denied for user ...`
- Check credentials in `.env`.
- Avoid special quoting issues in passwords; the app URL-encodes the password.

### Port already in use
- Run on a different port:

```powershell
uv run uvicorn app.main:app --reload --port 8001
```

### Groq response errors / malformed JSON
- The service validates AI output and retries once with a repair prompt.
- If it still fails, the API returns a clear error and does not save malformed data.

---

## Current Limitations (Day 1)

- Only the **Content Calendar Generator** module is implemented.
- No user authentication/multi-user accounts.
- No automatic posting to social media platforms.
- Calendar quality depends on Groq output and the clarity of user inputs.
- Local development setup assumes a reachable MySQL server.

---

## Upcoming Day 2 and Day 3 Features

### Day 2 (planned)
- **Caption & Hashtag Generator** module
- **Sentiment Analysis** module
- UI/API integration for both modules

### Day 3 (planned)
- Analytics and optimization features
- Improved recommendations and reporting
- Workflow polish and deployment hardening

---

## Notes

- Do not commit `.env` or secrets.
- The application is designed to be extended with additional modules under `app/modules/`.
#   - S o c i a l S p a r k - A I - M a r k e t i n g - A s s i s t a n t  
 