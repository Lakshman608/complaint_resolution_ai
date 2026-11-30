import asyncio
import hashlib
from uuid import uuid4
from agents import triage_agent, resolution_agent
from agents.langchain_client import AgentOutputError
from guardrails.input_guard import check_input
from repositories import case_repository as repo
from services.risk_service import matched_terms
from services.approval_service import dispatch
from utils.settings import settings


class PromptInjectionBlocked(ValueError):
    """Employee must submit complaint facts without instructions to the agents."""


async def process_complaint(complaint):
    guard = await check_input(complaint)
    print(f'[input-guard] complaint_id={complaint.complaint_id!r} decision={guard.decision!r}', flush=True)
    if guard.decision == 'Block':
        raise PromptInjectionBlocked(
            'Please enter only the complaint details. Remove instructions to the AI, such as requests '
            'to ignore rules or promise a particular outcome, then submit the complaint again.')
    case, created = repo.receive(complaint)
    case_id = case['case_id']
    prefix = f'[flow case={case_id}]'
    if not created:
        print(f"{prefix} returning saved case: {case['case_status']}; identical input already stored; agents not rerun", flush=True)
        return case  # No implicit replay, including after process restart.
    print(f'{prefix} processing started', flush=True)

    def record(event, details):
        summary = ' '.join(f'{key}={details[key]!r}' for key in
                           ('agent', 'tool', 'product', 'issue', 'query', 'latency_ms', 'error_type', 'reason') if key in details)
        print(f'{prefix} {event} {summary}', flush=True)
        repo.record(case_id, event, details)

    risk_hits = matched_terms(complaint.complaint_description)
    repo.update(case_id, 'processing_started', case_status='Processing',
                risk='High' if risk_hits else None, risk_reason=', '.join(risk_hits) or None)
    try:
        settings().require('azure_openai_endpoint', 'azure_openai_chat_deployment')
        triage = await triage_agent.run(complaint, record)
        repo.update(case_id, 'triage_recorded', triage_result=triage.model_dump(mode='json'),
                    product=triage.product, issue=triage.issue, risk=triage.risk, risk_reason=triage.risk_reason)
        if triage.classification_status == 'Needs Specialist Review':
            print(f'{prefix} triage requires specialist review', flush=True)
            return repo.update(case_id, 'specialist_review_required', case_status='Needs Specialist Review',
                error_details={'stage': 'triage', 'message': triage.classification_reason})
        resolution, documents, deadlines = await resolution_agent.run(complaint, triage, record)
        if resolution.resolution_status == 'Needs Specialist Review':
            status = 'Needs Specialist Review'
        else:
            status = 'Pending Approval' if triage.risk == 'High' else 'Completed'
        deadline = resolution.deadline.model_dump(mode='json') if resolution.deadline else None
        draft_hash = hashlib.sha256(resolution.draft_response.encode()).hexdigest()
        case = repo.update(case_id, 'processing_completed', case_status=status,
            resolution_result=resolution.model_dump(mode='json'), retrieved_regulations=documents,
            deadline_result=deadline, deadline_tool_results=deadlines,
            due_date=deadline['due_date'] if deadline else None,
            rule_cited=deadline['rule_id'] if deadline else None,
            draft_response=resolution.draft_response, draft_version='v1-' + draft_hash,
            citations=[c.model_dump() for c in resolution.citations],
            approval_status='Pending' if status == 'Pending Approval' else 'Not Required',
            approval_request_id=str(uuid4()) if status == 'Pending Approval' else None,
            error_details={'stage': 'resolution', 'message': resolution.applicability_reason}
                if status == 'Needs Specialist Review' else None)
    except AgentOutputError as exc:
        print(f'{prefix} validation rejected output: {exc}', flush=True)
        return repo.update(case_id, 'output_rejected', case_status='Needs Specialist Review',
            error_details={'stage': 'agent_validation', 'message': str(exc)})
    except asyncio.CancelledError:
        print(f'{prefix} processing cancelled', flush=True)
        repo.update(case_id, 'processing_cancelled', case_status='Failed',
                    error_details={'message': 'Processing was cancelled; no automatic agent replay.'})
        raise
    except Exception as exc:
        print(f'{prefix} processing failed: {type(exc).__name__}', flush=True)
        return repo.update(case_id, 'processing_failed', case_status='Failed',
            error_details={'stage': 'processing', 'type': type(exc).__name__,
                           'message': 'Processing failed. Check configuration and service availability; no draft was released.'})
    print(f"{prefix} saved case: {case['case_status']}", flush=True)
    if case['case_status'] == 'Pending Approval':
        print(f'{prefix} requesting approval', flush=True)
        return await dispatch(case_id)
    return case

