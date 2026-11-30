"""Run from the project root: uvicorn app:app --reload"""
import logging
import secrets
from urllib.parse import urlsplit
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Body, FastAPI, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from repositories import case_repository as repo
from schemas.models import Approval, Complaint, DeadlineInput, SearchInput, Status
from services.approval_service import decide, dispatch
from services.complaint_service import PromptInjectionBlocked, process_complaint
from tools.deadline_mcp_client import calculate_deadline_via_mcp, DeadlineMCPError
from tools.regulatory_retriever import retrieve_regulation
from utils.settings import settings


@asynccontextmanager
async def lifespan(app):
    repo.initialize()
    s = settings()
    logging.basicConfig(level=s.log_level)
    # HTTP logs can include signed URLs. Keep network-level logs disabled by default.
    for name in ('httpx', 'httpcore', 'azure', 'openai'):
        logging.getLogger(name).setLevel(logging.ERROR)
    if s.applicationinsights_connection_string:
        from azure.monitor.opentelemetry import configure_azure_monitor
        configure_azure_monitor(connection_string=s.applicationinsights_connection_string,
            instrumentation_options={name: {'enabled': False} for name in
                ('azure_sdk', 'django', 'fastapi', 'flask', 'psycopg2', 'requests', 'urllib', 'urllib3')})
    yield


app = FastAPI(title='Complaint Resolution AI', version='0.1.0', lifespan=lifespan,
              description='Direct complaint input → LangChain triage → regulatory resolution → case and approval.')
api_key_header = APIKeyHeader(name='X-API-Key', scheme_name='EmployeeApiKey', auto_error=False)
callback_header = APIKeyHeader(name='X-Approval-Secret', scheme_name='ApprovalCallbackSecret', auto_error=False)


def require_api_key(value=Depends(api_key_header)):
    expected = settings().api_key
    if not expected:
        raise HTTPException(503, 'Set API_KEY in .env before using application endpoints')
    if not value:
        raise HTTPException(401, 'Missing X-API-Key header. In Swagger, authorize EmployeeApiKey with API_KEY from .env.')
    if not secrets.compare_digest(value, expected):
        raise HTTPException(401, 'X-API-Key does not match the application API_KEY. Check the EmployeeApiKey value.')


def require_callback_secret(value=Depends(callback_header)):
    expected = settings().approval_callback_secret
    if not expected:
        raise HTTPException(503, 'Approval callback is not configured')
    if not value or not secrets.compare_digest(value, expected):
        raise HTTPException(401, 'Invalid approval callback secret')


@app.exception_handler(repo.ConflictError)
async def conflict_handler(request, exc):
    return JSONResponse(status_code=409, content={'detail': str(exc)})


@app.exception_handler(LookupError)
async def missing_handler(request, exc):
    return JSONResponse(status_code=404, content={'detail': str(exc)})


@app.exception_handler(ValueError)
async def invalid_handler(request, exc):
    return JSONResponse(status_code=422, content={'detail': str(exc)})


@app.exception_handler(PromptInjectionBlocked)
async def prompt_injection_handler(request, exc):
    return JSONResponse(status_code=422, content={'detail': str(exc)})


@app.get('/health')
def health():
    s = settings()
    return {'status': 'running', 'dependency_checks': 'configuration only; no Azure calls',
        'chat_configured': bool(s.azure_openai_endpoint and s.azure_openai_chat_deployment),
        'embedding_configured': bool(s.azure_openai_embedding_endpoint and s.azure_openai_embedding_deployment),
        'embedding_endpoint_host': urlsplit(s.azure_openai_embedding_endpoint).hostname,
        'embedding_deployment': s.azure_openai_embedding_deployment,
        'embedding_api_version': s.azure_openai_embedding_api_version,
        'search_configured': bool(s.azure_search_endpoint),
        'api_auth_configured': bool(s.api_key), 'approval_mode': s.approval_mode,
        'regulations_present': s.path('regulations_path').exists(),
        'interpretations_present': s.path('interpretations_path').exists(),
        'holidays_present': s.path('holidays_path').exists()}


@app.post('/complaints/process', dependencies=[Depends(require_api_key)])
async def process(complaint: Complaint = Body(openapi_examples={
    'checking_transfer': {
        'summary': 'Unauthorized transfer from a checking account',
        'value': {
            'complaint_id': 'demo-transfer-001',
            'complaint_description': 'An electronic transfer I did not authorize was taken from my checking account.',
            'error_reported_date': '2026-11-23',
            'transaction_type': 'electronic_transfer',
            'is_new_account': False,
            'facts': {'notice_requirements_confirmed': True, 'covered_eft_confirmed': True},
        },
    },
})):
    return await process_complaint(complaint)


@app.get('/complaints', dependencies=[Depends(require_api_key)])
def list_cases(status: Status | None = None, risk: Literal['High', 'Normal'] | None = None,
               limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    return repo.list_cases(status, risk, limit, offset)


@app.get('/complaints/{case_id}', dependencies=[Depends(require_api_key)])
def get_case(case_id: str):
    return repo.get(case_id)


@app.post('/complaints/{case_id}/approval', dependencies=[Depends(require_callback_secret)])
def approval(case_id: str, decision: Approval):
    return decide(case_id, decision)


@app.post('/complaints/{case_id}/approval/retry', dependencies=[Depends(require_api_key)])
async def retry_approval(case_id: str):
    return await dispatch(case_id)


@app.post('/regulations/search', dependencies=[Depends(require_api_key)], operation_id='retrieve_regulation')
async def search(request: SearchInput):
    try:
        return await retrieve_regulation(request)
    except ValueError:
        raise
    except Exception:
        raise HTTPException(502, 'Regulatory retrieval failed; check Search and embedding configuration') from None


@app.post('/deadlines/calculate', dependencies=[Depends(require_api_key)], operation_id='calculate_deadline')
async def deadline(request: DeadlineInput):
    try:
        return await calculate_deadline_via_mcp(request)
    except DeadlineMCPError:
        raise HTTPException(502, 'Deadline MCP tool failed; check FastMCP installation and holiday data') from None


@app.get('/audit/{case_id}', dependencies=[Depends(require_api_key)])
def audit(case_id: str):
    return repo.audit(case_id)

