# Complaint Resolution AI

## Streamlit staff interface

Azure AI Evaluation SDK rule scoring is available in
[evaluation/evaluate_rules.py](evaluation/evaluate_rules.py); see
[evaluation instructions](evaluation/README.md) for the ten reviewed question
records required before running it.

Install `pip install -r requirements-ui.txt`. Run the API with
`python -m uvicorn app:app --host 127.0.0.1 --port 8000` and, in another terminal,
run `python -m streamlit run streamlit_app.py`. Open `http://localhost:8501` and
enter the application's `API_KEY` in the sidebar (not an Azure model key).
`BACKEND_URL` defaults to `http://127.0.0.1:8000` and can be set in `.env`.

The UI supports direct complaint input with an automatically generated unique complaint ID and clearly marked synthetic fields,
unknown/confirmed facts, case classification, retrieved paragraphs and citations,
deadline calculations, saved drafts, email approval status, JSON export and
audit events. The regulatory question page calls the existing hybrid search
endpoint. Approval remains in Logic Apps/email; the UI does not approve cases
or send customer replies. Empty billing cycles are sent as null, never null
date pairs. The generated ID is retained if the same submission is retried.

The assignment's evaluation report is not fabricated by the frontend. The
existing Foundry hosting/evaluation limitations still apply. For VM service
and HTTPS instructions see [deployment](deploy/vm/README.md).

Offline UI tests: `python -m unittest discover -s tests -p test_frontend.py`.

For Ubuntu Azure VM installation, HTTPS and Logic App callbacks, follow
[the VM deployment guide](deploy/vm/README.md). MCP already uses stdio and is
started automatically by the API; it needs no separate service or public port.

A small Python application built with **LangChain and Azure OpenAI**. Submit a complaint directly; no CSV lookup or supplied product classification is required.

The application uses LangChain's `from langchain.agents import create_agent` for exactly two agents. Each agent's model/tool loop is managed by `create_agent`. The business workflow (triage → resolution → persistence/approval) remains in plain Python, without a custom LangGraph workflow, supervisor, checkpoints, interrupts, or agent resumption. LangGraph is an internal dependency of `create_agent`. `langchain-openai` supplies chat and embeddings, and `StructuredTool` supplies the business-tool interfaces. This is not the original assignment's literal Azure AI Foundry Agent Service implementation; see [the design note](docs/design_note.md).

## Flow

1. FastAPI validates direct complaint input and creates a SQLite case.
2. The Triage Agent classifies product/issue and extracts risk indicators. Python applies risk rules.
3. The Resolution Agent searches Azure AI Search through a LangChain tool and selects a deadline rule. The second tool calls a **FastMCP server over MCP stdio**, using the original input facts. That server delegates to the deterministic calculator.
4. Python verifies citations and calculator output, then saves a draft as Completed, Pending Approval, or Needs Specialist Review.
5. An authenticated approval callback updates a pending case. It never calls either agent, rewrites the draft, recalculates dates, or sends a customer message.

Text-only input can be classified. A missing date, transaction type, new-account status, or necessary regulatory fact produces specialist review instead of an invented deadline.

## Files

```text
app.py                          FastAPI and Swagger UI
  rules.py                        Small product mapping, taxonomy and deadline rules
config/risk_rules.json            Configurable deterministic risk indicators
agents/
  langchain_client.py           Azure chat client + create_agent + structured output and limits
  triage_agent.py                Classification and deterministic risk rules
  resolution_agent.py            Two LangChain StructuredTools and resolution validation
prompts/                        Separate triage and resolution prompts
tools/
  regulatory_retriever.py        LangChain embeddings and Azure hybrid search
  deadline_calculator.py         Pure Python date calculations
  deadline_mcp_server.py         FastMCP server exposing calculate_deadline
  deadline_mcp_client.py         Async MCP client used by LangChain and FastAPI
ingestion/
  data_loader.py                Reads regulations.json directly
  ingest_regulations.py          Explicit index creation and ingestion command
schemas/models.py               Pydantic input/output models
guardrails/input_guard.py       Local llm-guard prompt-injection scan before triage
guardrails/output_validator.py  Evidence, deadline, draft and citation checks
repositories/case_repository.py SQLite cases and audit history
services/
  complaint_service.py          Sequential Python workflow
  approval_service.py           Mock/Logic Apps dispatch and deterministic decisions
utils/settings.py               Reads .env; no configuration framework
data/                           Original files, unchanged
docs/design_note.md             Architecture, assignment alignment, and remaining work
```

There are no generated manifests. `config/risk_rules.json` is the one small business-rule configuration file.

## Configure and run

Python 3.11 or 3.12 is required because llm-guard currently excludes Python 3.13. From this directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

The local `llm-guard` PromptInjection scanner loads its model on first use. The VM needs access to download that model once; subsequent requests reuse the loaded scanner. A blocked input is saved as `Needs Specialist Review` with an `input_guard_blocked` audit event. The scanner does not rewrite complaint facts.

Edit `.env`. Set `AZURE_OPENAI_ENDPOINT` to the chat resource root, `AZURE_OPENAI_CHAT_DEPLOYMENT` to its deployment name, and `AZURE_OPENAI_API_VERSION` to the version shown with that deployment. Set `AZURE_OPENAI_EMBEDDING_ENDPOINT` to the embedding resource root, `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` to its deployment name, `AZURE_OPENAI_EMBEDDING_API_VERSION` to its supported version, and `AZURE_SEARCH_ENDPOINT`. The Azure OpenAI clients build the deployment operation URLs from these settings; do not paste a complete `/chat/completions` or `/embeddings` URL into an endpoint setting.

Set `AZURE_OPENAI_API_KEY` for the chat deployment. Embeddings reuse that key by default; set `AZURE_OPENAI_EMBEDDING_API_KEY` only if the embedding resource has a different key. Search uses `AZURE_SEARCH_API_KEY`. Without a chat, embedding, or Search key, those clients use `DefaultAzureCredential` with appropriate Azure role assignments. Embeddings use 1536 dimensions by default.

Set a strong `API_KEY` for employee API access and a different `APPROVAL_CALLBACK_SECRET`. The API fails closed if those secrets are absent. Keep `APPROVAL_MODE=mock` until Logic Apps is configured. No `.env` is committed.

Run these commands yourself when ready:

```powershell
# Local dataset validation only; no embeddings or Azure calls:
python -m ingestion.ingest_regulations --validate-only

# Creates the dedicated index on your EXISTING Search service and uploads paragraphs:
python -m ingestion.ingest_regulations

uvicorn app:app --reload
```

Open `http://127.0.0.1:8000/docs`, use **Authorize** to enter `X-API-Key`, then call `POST /complaints/process`. Startup does not ingest documents or invoke a model. Ingestion creates no Azure services or model deployments. Uploads use stable IDs, so repeating ingestion upserts existing paragraphs; it does not automatically delete documents removed from the source.

## Direct input

Minimal classification input:

```json
{
  "complaint_id": "demo-001",
  "complaint_description": "An electronic transfer I did not authorize was taken from my checking account. Please help me dispute it."
}
```

Example with explicit employee-confirmed facts (use a different ID):

```json
{
  "complaint_id": "demo-002",
  "complaint_description": "An electronic transfer I did not authorize was taken from my checking account. Please help me dispute it.",
  "error_reported_date": "2026-11-23",
  "transaction_type": "electronic_transfer",
  "is_new_account": false,
  "facts": {
    "notice_requirements_confirmed": true,
    "covered_eft_confirmed": true
  }
}
```

These flags are confirmations supplied by an employee, not conclusions the model may invent. Only confirm them when supported by the case facts. The model independently assesses applicability against retrieved evidence. Use `pos_debit` when the transaction is a qualifying point-of-sale debit for the extended-period rule. Qualifying new accounts need both transfer and first-deposit dates. Extended investigations need documented prerequisite confirmation and evidence; a generic new-account flag is insufficient.

An identical complaint ID and payload returns the stored case without invoking agents again. Different input with the same ID returns 409. Failed or interrupted cases are not silently rerun; resubmission requires a new complaint ID. A hard process crash can leave a case in Processing; automatic recovery/revision is outside this foundation.

## Endpoints

| Endpoint | Purpose |
| --- | --- |
| `POST /complaints/process` | Direct complaint input and sequential agents |
| `GET /complaints` | List/filter by status and risk; limit/offset pagination |
| `GET /complaints/{case_id}` | Full persisted case |
| `POST /complaints/{case_id}/approval` | Approve/reject the exact draft using X-Approval-Secret |
| `POST /complaints/{case_id}/approval/retry` | Retry approval dispatch only |
| `POST /regulations/search` | Hybrid search tool, independently available |
| `POST /deadlines/calculate` | Deterministic calculator, independently available |
| `GET /audit/{case_id}` | Persistent event history and actual tool results |
| `GET /health` | Local/configuration availability; no live Azure probe |

The tools also have OpenAPI operation IDs in `/openapi.json`. Retrieval runs locally through a LangChain `StructuredTool`. The deadline `StructuredTool` is an MCP adapter: it sends the selected rule and original facts to the FastMCP server. `/deadlines/calculate` uses that same MCP adapter. The calculation logic exists only in `tools/deadline_calculator.py`.

## Deadline tool with FastMCP

```text
Resolution Agent (LangChain)
  -> calculate_deadline StructuredTool (only rule_id is model-controlled)
  -> FastMCP Client -> MCP stdio subprocess
  -> FastMCP calculate_deadline(request: DeadlineInput)
  -> existing deterministic Python calculator
  -> structured DeadlineResult -> validation and audit -> agent
```

Install the updated `requirements.txt` before running the application. The client automatically starts the server using the application's Python interpreter and closes it after the call. No separate service, port, token, or MCP JSON configuration is required. The local child process runs with the application's OS permissions; this is a local stdio integration, not a publicly exposed HTTP server.

For an external MCP client, configure its stdio command as your virtual-environment Python executable, arguments `-m tools.deadline_mcp_server`, and working directory as this project root. The tool is named `calculate_deadline`; its arguments are `{"request": {...}}`, where the nested object follows `DeadlineInput` in `schemas/models.py`. You can also start the protocol server manually with `python -m tools.deadline_mcp_server`; it waits for MCP messages, not interactive keyboard input.

The client validates structured results with `DeadlineResult`, checks rule/start-date consistency, and bounds startup plus execution to 30 seconds (15 seconds for the tool call). A transport/server failure fails processing rather than silently calculating locally. Missing regulatory facts still produce the calculator's structured specialist-review result. Citations and final deadlines continue to be checked against the actual returned MCP result.

Implementation references: [FastMCP stdio transport](https://gofastmcp.com/docs/clients/transports) and [structured tool results](https://gofastmcp.com/docs/clients/tools). The MCP runtime has not been started or exercised during this code change.

## Approval

Mock mode leaves a high-risk case pending for an explicit human decision. Copy `approval_request_id` and the full `draft_version` from the case into:

```json
{
  "decision": "Approved",
  "reviewer": "reviewer@example.com",
  "comments": "Reviewed the draft and supporting evidence.",
  "approval_request_id": "COPY_FROM_CASE",
  "draft_version": "COPY_FROM_CASE"
}
```

Use `Rejected` and a reason to reject. Repeating the exact decision is idempotent; conflicting decisions, old versions, and wrong request IDs are rejected. Configure `APPROVAL_REVIEWER_EMAIL` to restrict the designated reviewer (required for Logic Apps). The draft version includes a SHA-256 hash of the stored text.

For Logic Apps, configure an HTTP request trigger and authenticate it using a SAS-signed URL or Entra ID. Set `APPROVAL_MODE=logic_apps`, `AZURE_LOGIC_APP_URL`, and `APPROVAL_REVIEWER_EMAIL`. The outgoing payload contains the case, draft, citations, request ID, and draft version. Configure the workflow to send an approval email presenting the exact draft and options. Without a callback URL, reviewer decisions do not update case status automatically; use the authenticated Swagger approval endpoint to record the decision manually. If an HTTPS callback is later configured, the workflow can post the decision automatically.

Store the callback secret securely inside Logic Apps and send it as `X-Approval-Secret`; the application does not send this secret in the approval request. Configure the Logic App to deduplicate on `approval_request_id`/`Idempotency-Key` before sending notifications, since HTTP retries can deliver a request more than once. Failed dispatch stays Pending Approval and can be retried without agent execution. The code does not create a Logic App or send notifications until you configure and run that integration.

## Data and regulatory limitations

- `data/D1.csv` contains 100 prepared complaints. Narratives were derived from Issue/Sub-issue because original narratives were unavailable. Its synthetic fields include error date and new-account status; `transaction_type` is absent. Direct input avoids depending on this CSV. The issue taxonomy was derived from its observed labels and is therefore limited; unsupported classifications go to specialist review.
- `data/complaints.csv` is the large original download and is not read by the application. Original files and the notebook are unchanged.
- `data/regulations.json` contains 79 paragraphs. The loader fixes missing parent identifiers in the supplied extraction in memory, preserving original text and metadata. It does not create a manifest or new dataset. This normalizer is tailored to the supplied ordered extraction, not a general-purpose legal parser.
- The official-interpretations file is absent. Ingestion reports that limitation and indexes the supplied regulation text only. If added later, it must contain validated paragraph/comment identifiers and `document_type: official_interpretation`.
- Holidays cover 2026 and 2027. Missing coverage blocks business-day calculations. The prototype excludes weekends and supplied observed federal holidays; the legal business-day definition can depend on the institution's actual operations. Calendar-day periods include weekends and holidays.
- Regulation Z cycle resolution needs actual cycle dates. Without them the calculator returns the 90-day maximum only; the workflow routes this for review instead of presenting it as the exact deadline.
- Rule references were checked against [CFPB Regulation E 1005.11](https://www.consumerfinance.gov/rules-policy/regulations/1005/11/) and [Regulation Z 1026.13](https://www.consumerfinance.gov/rules-policy/regulations/1026/13/). Product mapping alone never establishes applicability.

## Reliability and observability

`create_agent` handles the model/tool loop and returns Pydantic output through `ToolStrategy` in `structured_response`. Its schema-formatting tool is an output mechanism, not an additional business tool or agent. Python checks taxonomy, risk rules, exact tool deadlines and citations. Tool arguments cannot change the classified product or employee-supplied facts. Business tools are allowlisted, with built-in middleware limiting each run to 12 tool calls and 8 model calls; each agent also has a 180-second timeout. These are execution-limit middleware, not human-in-the-loop middleware. Parallel model tool calling is disabled so retrieval precedes deadline calculation. Network clients use bounded transient retries. Invalid structured output routes to specialist review; execution-limit or infrastructure failure is stored as Failed without a fabricated draft.

The shared construction is intentionally small:

```python
from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy

agent = create_agent(
    model=azure_model,
    tools=tools,
    system_prompt=system_prompt,
    response_format=ToolStrategy(schema=output_model, handle_errors=False),
)
state = await agent.ainvoke({"messages": [{"role": "user", "content": complaint_json}]})
result = state["structured_response"]
```

The implementation additionally supplies the run limits and audit events described above. See [LangChain create_agent](https://docs.langchain.com/oss/python/langchain/agents) and [structured output](https://docs.langchain.com/oss/python/langchain/structured-output).

Prompt instructions and conservative text checks reduce unsupported promises and completed-action claims; those checks are not a complete semantic safety guarantee. Drafts are never automatically delivered to customers. Human review remains necessary before downstream use. SQLite contains sensitive complaint text and should have appropriate local access controls and retention policies.

SQLite audit events retain case transitions, agent metadata, actual retrieval/calculator output, errors, and approval decisions. Set `APPLICATIONINSIGHTS_CONNECTION_STRING` to export metadata-only spans with the case correlation ID. HTTP instrumentation is disabled to avoid recording signed URLs or credentials. No tracing resource is created automatically.

The implementation has not been exercised against Azure or live model responses. No automated tests or evaluation pipelines are included, as requested. Add your configuration and validate the integration in your environment before using it operationally.
