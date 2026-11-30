# Complaint Resolution AI Design Note

## Goal and demo boundary

An employee submits a complaint and known transaction facts. The application classifies the complaint, retrieves paragraph-level Regulation E or Z evidence, calculates a deadline using deterministic code, and stores a cited customer-response draft. High-risk drafts wait for a reviewer. The draft is never sent to a customer automatically.

This repository is an implementation foundation, not yet a completed interview demonstration. Azure ingestion and agent responses still require a live run against the configured resources. The original assignment allows partial work when gaps are explained.

## Architecture

```text
FastAPI complaint input
  → Pydantic validation and SQLite case
  → LangChain create_agent: Triage (product, issue, risk indicators)
  → Python risk rules (High or Normal)
  → LangChain create_agent: Resolution
       → Azure AI Search hybrid retrieval (paragraph IDs and official URLs)
       → FastMCP deadline tool → deterministic Python calendar
  → Python evidence/deadline checks
  → SQLite case and audit
  → High risk: Logic Apps request or explicit local mock approval
  → authenticated callback updates status without running an agent
```

The product mapping is a retrieval filter. The Resolution Agent must establish whether the facts qualify for the retrieved rule. The calculator never infers missing notice dates, qualifying new-account status, billing-cycle dates, or conditions for an extended investigation. Business-day calculations use the supplied observed federal holidays; calendar-day periods do not skip holidays.

## Key choices and deviations

The two agents use LangChain `create_agent` with the existing Azure OpenAI deployment. This provides a bounded model/tool loop without writing a custom LangGraph workflow. It is **not** the assignment's literal “two agents in Azure AI Foundry” implementation. Foundry tracing can be connected through Application Insights, but model deployment in Foundry is not the same as hosting agent definitions there. If strict Foundry Agent Service compliance is required, replace the two agent runners while retaining the Python workflow, schemas, tools, and repository.

The deadline calculator is exposed through FastMCP over local stdio. The model can select a supported rule ID; Python binds the original complaint facts. This matches the assignment's MCP tool option and avoids a public tool service. SQLite stores the case and audit history. A Logic App workflow must be configured separately for email or Teams approval; the code contains the authenticated dispatch and callback, plus a mock mode.

## Data and evaluation limits

The prepared 100-row `data/D1.csv` contains descriptions derived from CFPB Issue and Sub-issue because original customer narratives were unavailable. It also lacks transaction type. Evaluating triage on those derived descriptions against the same source labels would overstate real-world accuracy. Do not report that result as independent validation. The direct-input demo can use an openly labeled illustrative complaint with explicit synthetic fields.

Regulation E and Z sections are loaded from `data/regulations.json` as 79 paragraph-level records. The optional official-interpretations file is absent. Federal holidays cover 2026–2027, and missing year coverage returns a review result. Citation IDs and URLs, deadlines, and draft text are checked before persistence.

The assignment's evaluation deliverable remains open: 30 genuinely held-back narrative complaints, 10 grounded regulatory questions scored with Azure AI Evaluation SDK, five calculator unit tests, a prompt-injection demonstration, and a one-page results table with one change informed by results. These must be run and reported with actual outputs; no scores are claimed here.

## Interview demonstration and remaining gates

1. Validate and ingest regulations; search a rule question and show the retrieved paragraph ID and URL.
2. Submit an illustrative unauthorized-transfer complaint with confirmed notice and EFT facts. Show Triage High risk, the actual MCP deadline breakdown, the cited draft, and Pending Approval.
3. Approve or reject through the callback (mock mode for a local demonstration, or a configured Logic App email/Teams workflow). Show that the saved draft is unchanged.
4. Open the case audit and an Application Insights trace if telemetry has been configured.
5. Present real evaluation results and the guardrail example once the held-back data and evaluations are prepared.

The design and repo link are due 24 hours before the interview under the assignment. Keep this note within four pages when exporting it for submission; trim implementation detail if needed.
