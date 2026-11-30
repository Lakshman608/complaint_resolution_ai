"""Local LLM Guard prompt-injection scan before business agents see complaint text."""
import asyncio
from functools import lru_cache
from threading import Lock

from llm_guard.input_scanners import PromptInjection
from llm_guard.input_scanners.prompt_injection import MatchType

from schemas.models import InputGuardResult


_scan_lock = Lock()


@lru_cache(maxsize=1)
def _scanner():
    # The package loads its local classification model on first use.
    return PromptInjection(threshold=0.5, match_type=MatchType.SENTENCE)


def _scan(text):
    # One shared model; serialize calls because scanner thread safety is not guaranteed.
    with _scan_lock:
        _, is_valid, risk_score = _scanner().scan(text)
    return bool(is_valid), float(risk_score)


async def check_input(complaint, record=None):
    fields = [('complaint_description', complaint.complaint_description)]
    if complaint.facts.extension_evidence:
        fields.append(('facts.extension_evidence', complaint.facts.extension_evidence))
    for field, text in fields:
        is_valid, risk_score = await asyncio.to_thread(_scan, text)
        if record:
            record('input_guard_scan', {'scanner': 'llm_guard.PromptInjection',
                                        'field': field, 'is_valid': is_valid,
                                        'risk_score': risk_score})
        if not is_valid:
            result = InputGuardResult(complaint_id=complaint.complaint_id, decision='Block',
                                      reason='Prompt-injection instructions detected in complaint input')
            if record:
                record('input_guard_decision', {'decision': result.decision, 'reason': result.reason})
            return result
    result = InputGuardResult(complaint_id=complaint.complaint_id, decision='Allow',
                              reason='No prompt-injection instructions detected')
    if record:
        record('input_guard_decision', {'decision': result.decision, 'reason': result.reason})
    return result

