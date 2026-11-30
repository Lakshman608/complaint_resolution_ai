"""External approval only. This module never imports or invokes an agent."""
import asyncio
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs
import httpx
from azure.identity.aio import DefaultAzureCredential
from repositories import case_repository as repo
from schemas.models import Approval
from utils.settings import settings


def _log(case_id, event, **details):
    """Approval diagnostics must never expose request URLs, keys, or draft text."""
    summary = ' '.join(f'{key}={value!r}' for key, value in details.items())
    print(f'[approval case={case_id}] {event}' + (f' {summary}' if summary else ''), flush=True)


async def dispatch(case_id):
    s = settings()
    _log(case_id, 'dispatch_requested', mode=s.approval_mode)
    if s.approval_mode not in ('mock', 'logic_apps'):
        raise ValueError('APPROVAL_MODE must be mock or logic_apps')

    def claim(case):
        if case['case_status'] != 'Pending Approval':
            raise repo.ConflictError('Case is not awaiting approval')
        if case['dispatch_status'] in ('Sent', 'Mock Awaiting Decision'):
            return None
        lease = case['dispatch_lease_until']
        if lease and datetime.fromisoformat(lease) > datetime.now(timezone.utc):
            raise repo.ConflictError('An approval dispatch is already in progress')
        case['dispatch_status'] = 'Sending'
        case['dispatch_lease_until'] = (datetime.now(timezone.utc) + timedelta(seconds=120)).isoformat()
        return {'mode': s.approval_mode}

    case = repo.mutate(case_id, 'approval_dispatch_started', claim)
    if case['dispatch_status'] != 'Sending':
        _log(case_id, 'dispatch_skipped', status=case.get('dispatch_status'), case_status=case.get('case_status'))
        return case
    try:
        if s.approval_mode == 'mock':
            status = 'Mock Awaiting Decision'
            _log(case_id, 'mock_dispatch_complete', status=status)
        else:
            _log(case_id, 'logic_app_configuration_check',
                 url_configured=bool(s.azure_logic_app_url),
                 reviewer_configured=bool(s.approval_reviewer_email),
                 auth_mode=s.logic_app_auth_mode)
            s.require('azure_logic_app_url', 'approval_reviewer_email')
            if urlparse(s.azure_logic_app_url).scheme != 'https':
                raise ValueError('Logic App URL must use HTTPS')
            headers = {'Idempotency-Key': case['approval_request_id']}
            payload = {k: case[k] for k in ('case_id', 'complaint_id', 'complaint_description', 'product', 'issue',
                'risk', 'risk_reason', 'resolution_result', 'citations', 'deadline_result', 'draft_response',
                'draft_version', 'approval_request_id', 'trace_id')}
            payload.update(reviewer=s.approval_reviewer_email)
            async with DefaultAzureCredential() as credential, httpx.AsyncClient(timeout=20) as client:
                if s.logic_app_auth_mode == 'entra':
                    token = await credential.get_token(s.logic_app_audience)
                    headers['Authorization'] = 'Bearer ' + token.token
                elif s.logic_app_auth_mode != 'sas' or not parse_qs(urlparse(s.azure_logic_app_url).query).get('sig'):
                    raise ValueError('Use Entra authentication or a SAS-signed Logic App trigger URL')
                for attempt in range(3):
                    try:
                        _log(case_id, 'logic_app_request_sending', attempt=attempt + 1,
                             payload_fields=sorted(payload.keys()), auth_mode=s.logic_app_auth_mode)
                        response = await client.post(s.azure_logic_app_url, json=payload, headers=headers)
                        _log(case_id, 'logic_app_response_received', attempt=attempt + 1,
                             status_code=response.status_code)
                        response.raise_for_status()
                        break
                    except httpx.HTTPStatusError as exc:
                        _log(case_id, 'logic_app_http_error', attempt=attempt + 1,
                             status_code=exc.response.status_code,
                             will_retry=exc.response.status_code in (429, 500, 502, 503, 504) and attempt < 2)
                        if exc.response.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                            raise
                    except httpx.TransportError as exc:
                        _log(case_id, 'logic_app_transport_error', attempt=attempt + 1,
                             error_type=type(exc).__name__, will_retry=attempt < 2)
                        if attempt == 2:
                            raise
                    await asyncio.sleep(2 ** attempt)
            status = 'Sent'
        return repo.update(case_id, 'approval_dispatched', dispatch_status=status,
                           dispatch_lease_until=None, error_details=None)
    except Exception as exc:
        _log(case_id, 'dispatch_failed', error_type=type(exc).__name__)
        # Do not persist exception strings: HTTP exceptions may include SAS credentials.
        return repo.update(case_id, 'approval_dispatch_failed', dispatch_status='Failed',
            dispatch_lease_until=None, error_details={'stage': 'approval_dispatch', 'type': type(exc).__name__,
                'message': 'Dispatch failed. Check approval settings and retry dispatch; agents will not rerun.'})


def decide(case_id, decision: Approval):
    s = settings()
    if s.approval_reviewer_email and decision.reviewer.casefold() != s.approval_reviewer_email.casefold():
        raise repo.ConflictError('Reviewer is not the configured approver')
    def apply(case):
        if not secrets.compare_digest(decision.approval_request_id, case['approval_request_id'] or ''):
            raise repo.ConflictError('Approval request ID mismatch')
        if not secrets.compare_digest(decision.draft_version, case['draft_version'] or ''):
            raise repo.ConflictError('Draft version mismatch')
        replay = decision.model_dump()
        if case.get('approval_decision') == replay:
            return None
        if case['case_status'] != 'Pending Approval':
            raise repo.ConflictError('Case is no longer awaiting approval')
        case.update(case_status=decision.decision, approval_status=decision.decision,
            reviewer=decision.reviewer, reviewer_comments=decision.comments,
            approved_at=repo.now() if decision.decision == 'Approved' else None,
            decision_at=repo.now(), approval_decision=replay)
        return {'decision': decision.decision}
    return repo.mutate(case_id, 'approval_decided', apply)
