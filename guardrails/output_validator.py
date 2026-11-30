"""Deterministic checks supplement prompts; rejected drafts are never released."""
import re
from datetime import datetime
from urllib.parse import unquote
from rules import REGULATION_MAPPING


def add_verified_citation_footer(result, documents):
    """Render missing inline citations only when all citations were retrieved."""
    actual = {(d['paragraph_id'], d.get('comment_id'), d['source_url']) for d in documents}
    cited = {(c.paragraph_id, c.comment_id, c.source_url) for c in result.citations}
    if result.resolution_status != 'Drafted' or not cited or not cited <= actual:
        return
    missing = [c for c in result.citations
               if c.paragraph_id not in result.draft_response or c.source_url not in result.draft_response]
    if missing:
        result.draft_response += '\n\nSources:\n' + '\n'.join(
            f'{c.paragraph_id} {c.source_url}' for c in missing)


def validate_resolution(complaint, triage, result, documents, deadlines):
    # Local import avoids a cycle between the shared runner and validators.
    from agents.langchain_client import AgentOutputError

    def reject(message):
        raise AgentOutputError(message)

    if result.complaint_id != complaint.complaint_id:
        reject('Resolution complaint ID mismatch')
    actual = {(d['paragraph_id'], d.get('comment_id'), d['source_url']) for d in documents}
    cited = {(c.paragraph_id, c.comment_id, c.source_url) for c in result.citations}
    if not cited <= actual:
        reject('Resolution cited a paragraph or URL that was not retrieved')
    if result.deadline and result.deadline.model_dump(mode='json') not in deadlines:
        reject('Resolution deadline differs from the actual calculator result')
    if result.regulation and result.regulation != REGULATION_MAPPING[triage.product]:
        reject('Resolution regulation conflicts with retrieval routing')
    prohibited = (
        r'\b(?:we|the bank)\s+(?:will|shall|guarantee\s+to)\s+(?:refund|reimburse|compensate|credit|pay)\b',
        r'\byou\s+will\s+(?:receive|get)\s+(?:a\s+|your\s+)?(?:refund|credit|compensation|reimbursement)\b',
        r'\b(?:we|the bank)\s+(?:have|has|already)\s+(?:investigated|completed|credited|refunded|contacted|resolved|confirmed)\b',
        r'\b(?:guaranteed refund|guaranteed compensation)\b',
    )
    if any(re.search(pattern, result.draft_response, re.IGNORECASE) for pattern in prohibited):
        reject('Draft contains an unsupported promise or claim of completed bank action')
    if result.resolution_status != 'Drafted':
        return
    if not documents or not cited or not result.draft_response or not result.regulation:
        reject('Draft requires retrieved evidence, citations, regulation and response text')
    if not result.deadline or result.deadline.calculation_status != 'Success' or not result.deadline.due_date:
        reject('Draft requires a successful deterministic deadline')
    if not set(result.deadline.citations) <= {c.paragraph_id for c in result.citations}:
        reject('Draft is missing the deadline rule or extension prerequisite citations')
    draft = result.draft_response
    prose_dates = set(re.findall(r'\b\d{4}-\d{2}-\d{2}\b', draft))
    month_names = ('January|February|March|April|May|June|July|August|September|October|November|December')
    for value in re.findall(r'\b(?:' + month_names + r') \d{1,2}, \d{4}\b', draft, re.IGNORECASE):
        try:
            prose_dates.add(datetime.strptime(value, '%B %d, %Y').date().isoformat())
        except ValueError:
            reject('Draft contains an invalid calendar date')
    if str(result.deadline.due_date) not in prose_dates:
        reject('Draft must include the due date returned by the calculator')
    def citation_url_in_draft(source_url, text):
        """Accept model-escaped URL punctuation, then compare the URL exactly."""
        normalized_source = unquote(source_url).replace('\\', '')
        # The model sometimes emits JSON-escaped punctuation such as https\://host\.
        # Match until whitespace, then strip those escapes before comparison.
        candidates = re.findall(r'https?[:\\/]+[^\s<>]+', text)
        for candidate in candidates:
            candidate = candidate.rstrip('.,;:)')
            candidate = re.sub(r'\\(?=[./:?&=#%_-])', '', candidate)
            if unquote(candidate) == normalized_source:
                return True
        return False

    for citation in result.citations:
        if citation.paragraph_id not in draft or not citation_url_in_draft(citation.source_url, draft):
            reject('Draft must include its cited paragraph IDs and official URLs')
    draft_urls = set()
    for url in re.findall(r'https?[:\\/]+[^\s<>]+', draft):
        url = re.sub(r'\\(?=[./:?&=#%_-])', '', url.rstrip('.,;:)'))
        draft_urls.add(unquote(url))
    verified_urls = {unquote(c.source_url).replace('\\', '') for c in result.citations}
    if draft_urls - verified_urls:
        # URLs should be plain text, separated from punctuation for exact checking.
        reject('Draft includes an unverified URL; use plain cited URLs without trailing punctuation')
    # A source URL can contain a section number. Check only prose references;
    # otherwise a valid official link is mistaken for an uncited paragraph.
    prose = re.sub(r'https?[:\\/]+[^\s<>]+', '', draft)
    references = set(re.findall(r'\b(?:1005|1026)\.\d+(?:\([a-zA-Z0-9]+\))*', prose))
    if references - {c.paragraph_id for c in result.citations}:
        reject('Draft includes an uncited regulatory reference')
    allowed_dates = {str(result.deadline.due_date), str(complaint.error_reported_date)}
    allowed_dates.update(str(day) for day in result.deadline.holidays_skipped)
    if prose_dates - allowed_dates:
        reject('Draft includes a date not supported by the calculator or complaint')
