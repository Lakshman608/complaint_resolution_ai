import json
from agents.langchain_client import AgentOutputError, run_agent
from utils.settings import ROOT
from rules import TAXONOMY
from services.risk_service import classify_risk, risk_rules
from schemas.models import Complaint, Triage, TriageResult


async def run(complaint: Complaint, record=None) -> TriageResult:
    prompt = (ROOT / 'prompts/triage_prompt.txt').read_text(encoding='utf-8')
    prompt += '\nAllowed taxonomy:\n' + json.dumps(TAXONOMY)
    prompt += '\nAllowed risk indicators:\n' + json.dumps(risk_rules()['high_risk_indicators'])
    result = await run_agent('triage', prompt, complaint.agent_input(), Triage, record=record)
    if result.complaint_id != complaint.complaint_id:
        raise AgentOutputError('Triage complaint ID mismatch')
    if record:
        record('triage_labels', {'product': result.product, 'issue': (result.issue or '')[:160]})
    if result.classification_status == 'Classified' and result.issue not in TAXONOMY.get(result.product, []):
        if record:
            record('triage_retry', {'product': result.product, 'issue': result.issue})
        correction = (f'\nThe previous answer selected product {result.product!r} with issue {result.issue!r}. '
                      'That pair is invalid. Classify the same complaint again using an issue from the '
                      'selected product list. If the complaint does not support one, return Needs Specialist Review.')
        result = await run_agent('triage', prompt + correction, complaint.agent_input(), Triage, record=record)
        if record:
            record('triage_labels', {'product': result.product, 'issue': (result.issue or '')[:160]})
        if result.complaint_id != complaint.complaint_id or (
            result.classification_status == 'Classified' and result.issue not in TAXONOMY.get(result.product, [])
        ):
            raise AgentOutputError('Triage returned an invalid product/issue combination after retry')
    try:
        risk, reason, review = classify_risk(result.risk_indicators, complaint.complaint_description, result.risk_uncertain)
    except ValueError as exc:
        raise AgentOutputError(str(exc)) from exc
    if review:
        result.classification_status = 'Needs Specialist Review'
        result.classification_reason += ' ' + reason
    return TriageResult(**result.model_dump(), risk=risk, risk_reason=reason)
