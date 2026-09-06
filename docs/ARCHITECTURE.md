# Architecture complete - PFE Agent

This document describes **physical** (where components run) and **logical** (data flow, responsibilities) architecture for the **PFE** Python backend and **pfe_agent** React dashboard.

---

## 1. Overview

| Component | Role |
|-----------|------|
| **FastAPI Gateway** (`src/pfe_agent/gateway.py`) | HTTP API: health, admin, metrics, control (e.g. Gmail safe mode). |
| **Worker** (`worker_loop` -> `process_job`) | Async loop: claims `queued` jobs from MongoDB, calls LLM, policy and guards, Gmail / Outlook tools. |
| **Gmail poller** (`gmail_poll_loop` + `tools/gmail.py`) | Polls Gmail, enqueues `gmail_incoming` jobs. |
| **Outlook poller** (`outlook_poll_loop` + `tools/outlook_mail.py`) | Polls Graph inbox, enqueues `outlook_incoming` jobs (optional). |
| **MongoDB** | Queue `agent_jobs`, journal `audit_log`, thread memory `conversation_memory`. |
| **React AIOps** (repo `pfe_agent`) | SPA: Dashboard, Gmail, Traces, Security, Costs, Performance; calls `/admin/*` with `X-Admin-Api-Key`. |
| **Google Gmail API** | Read messages, attachments, drafts/send, user OAuth. |
| **Google Calendar API** | Freebusy, events + Meet (when `MEETING_BACKEND=google`). |
| **Microsoft Graph** | Outlook mail, calendar, Teams meeting (optional; `TOOL_OUTLOOK_ENABLED`, `MEETING_BACKEND=microsoft`). |
| **Azure OpenAI** | Reply generation. |
| **Azure AI Content Safety** | Optional output screening. |
| **Azure AI Document Intelligence** | Optional OCR/layout for PDF/image attachments. |
| **Application Insights** | Optional OpenTelemetry for FastAPI. |

---

## 2. Physical architecture

### 2.1 Illustration

Place the generated PNG next to this file:

- `architecture-physique-pfe-agent.png` — browser, app host, MongoDB, Google cloud, Azure cloud.

If the PNG was saved under Cursor assets, copy it into `PFE/docs/`.

### 2.2 Description

1. **Operator browser** — Runs React (`pfe_agent`); calls backend via `REACT_APP_API_BASE_URL`.

2. **Application host** — Single **uvicorn** process loads `main.py` -> `create_app()`. Same process runs asyncio tasks: **worker** and **Gmail poller** (if enabled). Local files: `credentials.json`, `token.json`, `.env`.

3. **MongoDB** — Dev local or managed cluster; `MONGODB_URL`, `MONGODB_DB`.

4. **Google** — Gmail API + OAuth (hosted by Google).

5. **Azure** — HTTPS to OpenAI, Content Safety, Document Intelligence, App Insights as configured.

---

## 3. Logical architecture

### 3.1 Illustration

- `architecture-logique-pfe-agent.png` — layers: Presentation -> API -> Orchestration -> Domain -> Persistence + external systems.

### 3.2 Layers

**Presentation** — React pages; admin key in HTTP header (MVP).

**API** — `/health`, `/admin/agent/status`, safe mode POST, audit, traces, metrics, Gmail history, Document Intelligence events.

**Orchestration** — Poller enqueues; worker claims; `process_job` runs pipeline.

**Domain** — `policy.py`, `rules.py`, `scoring.py`, `memory.py`, `attachment_extract.py`, optional `document_intelligence.py`, `runtime_flags.py` (safe mode Gmail).

**Persistence** — `agent_jobs`, `audit_log`, `conversation_memory`.

### 3.3 Main flow (inbound Gmail)

```mermaid
sequenceDiagram
    participant G as Gmail API
    participant P as Gmail poller
    participant M as MongoDB
    participant W as Worker
    participant L as Azure OpenAI
    participant CS as Content Safety
    participant DI as Document Intelligence
    participant GW as Gmail reply/draft

    G->>P: Unread messages
    P->>M: enqueue_job gmail_incoming
    W->>M: claim_one_job
    W->>G: Fetch body/attachments
    opt Optional
        W->>DI: Analyze PDF/image
    end
    W->>L: generate_reply
    W->>W: policy scoring rules
    opt If enabled
        W->>CS: analyze output
    end
    W->>GW: draft or send
    W->>M: update_job_result audit
```

---

## 4. Repository layout

**Backend `PFE/`** — `main.py`, `src/pfe_agent/` (gateway, worker, db, settings, llm, policy, scoring, memory, tools), `tests/`.

**Frontend `pfe_agent/`** — `src/pages/*`, `src/api/admin.ts`, `src/app/Layout.tsx`.

---

## 5. Mermaid - physical (compact)

```mermaid
flowchart LR
  B[Browser React]
  subgraph H[PFE host]
    F[FastAPI]
    WK[Worker]
    GP[Gmail poller]
  end
  DB[(MongoDB)]
  GG[Gmail]
  AZ[Azure services]

  B -->|HTTPS| F
  F --> WK
  F --> GP
  WK --> DB
  GP --> DB
  WK --> GG
  GP --> GG
  WK --> AZ
```

## 6. Mermaid - logical (compact)

```mermaid
flowchart TB
  R[React SPA] --> A[FastAPI Admin]
  A --> J[(agent_jobs)]
  WK[Worker] --> J
  WK --> LLM[Azure OpenAI]
  WK --> PO[Policy Rules Scoring]
  WK --> AU[(audit_log)]
  WK --> CM[(conversation_memory)]
  WK --> GM[Gmail tool]
```

---

*Maintain this file when adding channels, employee auth, or new Azure integrations.*
