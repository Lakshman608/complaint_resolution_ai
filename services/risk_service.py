"""Apply the configured risk rules after model fact extraction."""
import json
from functools import lru_cache
from utils.settings import ROOT


@lru_cache(maxsize=1)
def risk_rules():
    path = ROOT / 'config' / 'risk_rules.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    if set(data) != {'high_risk_indicators', 'high_risk_terms', 'uncertain_requires_specialist_review'}:
        raise ValueError('Invalid risk rules configuration keys')
    for key in ('high_risk_indicators', 'high_risk_terms'):
        values = data[key]
        if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v.strip() for v in values):
            raise ValueError(f'Invalid risk rules: {key}')
        if len(values) != len(set(values)):
            raise ValueError(f'Duplicate risk rules: {key}')
    if data['uncertain_requires_specialist_review'] is not True:
        raise ValueError('Uncertain risk must require specialist review')
    return data


def matched_terms(complaint_description):
    narrative = complaint_description.casefold()
    return [term for term in risk_rules()['high_risk_terms'] if term.casefold() in narrative]


def classify_risk(indicators, complaint_description, uncertain):
    configured = set(risk_rules()['high_risk_indicators'])
    unknown = set(indicators) - configured
    if unknown:
        raise ValueError('Triage returned unsupported risk indicators')
    hits = sorted(set(indicators) | set(matched_terms(complaint_description)))
    if uncertain:
        return 'High', 'Risk uncertain; specialist review required', True
    if hits:
        return 'High', 'Indicators: ' + ', '.join(hits), False
    return 'Normal', 'No configured high-risk indicators identified', False
