"""SQLite case records and append-only audit events; no in-memory case store."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4
from utils.settings import settings


class ConflictError(ValueError):
    pass


TRANSITIONS = {
    'Received': {'Processing', 'Failed'},
    'Processing': {'Completed', 'Pending Approval', 'Needs Specialist Review', 'Failed'},
    'Pending Approval': {'Approved', 'Rejected'},
}


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connection():
    path = settings().path('database_path')
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    with connection() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
            CREATE TABLE IF NOT EXISTS cases (
                case_id TEXT PRIMARY KEY, complaint_id TEXT NOT NULL UNIQUE,
                payload_hash TEXT NOT NULL, content TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL,
                timestamp TEXT NOT NULL, event TEXT NOT NULL, content TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS audit_case ON audit(case_id, id);
        ''')


def _event(db, case, event, detail):
    summary = {k: case.get(k) for k in ('case_id', 'complaint_id', 'product', 'issue', 'risk',
        'rule_cited', 'due_date', 'case_status', 'approval_status', 'reviewer', 'reviewer_comments', 'trace_id')}
    summary.update(model_deployment=settings().azure_openai_chat_deployment,
                   prompt_version=settings().prompt_version, detail=detail)
    db.execute('INSERT INTO audit(case_id,timestamp,event,content) VALUES(?,?,?,?)',
               (case['case_id'], now(), event, json.dumps(summary)))
    if settings().applicationinsights_connection_string:
        from opentelemetry import trace
        with trace.get_tracer('complaint-resolution').start_as_current_span(event) as span:
            span.set_attribute('case_id', case['case_id'])
            span.set_attribute('correlation_id', case['trace_id'])
            span.set_attribute('case_status', case['case_status'])
            # Export metadata only; regulatory tool evidence stays in SQLite.
            for key in ('agent', 'tool', 'deployment', 'prompt_version', 'latency_ms', 'error_type'):
                if key in detail:
                    span.set_attribute(key, detail[key])


def receive(complaint):
    payload = complaint.model_dump(mode='json')
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT * FROM cases WHERE complaint_id=?', (complaint.complaint_id,)).fetchone()
        if existing:
            if existing['payload_hash'] != digest:
                raise ConflictError('Complaint ID already exists with different input; use a new ID for a new submission')
            return json.loads(existing['content']), False
        case = dict(case_id=str(uuid4()), complaint_id=complaint.complaint_id,
            complaint_description=complaint.complaint_description, complaint_data=payload,
            product=None, issue=None, risk=None, risk_reason=None,
            triage_result=None, resolution_result=None, retrieved_regulations=[],
            rule_cited=None, deadline_result=None, due_date=None, draft_response=None,
            draft_version=None, citations=[], case_status='Received', approval_status='Not Required',
            approval_request_id=None, reviewer=None, reviewer_comments=None, approved_at=None,
            created_at=now(), updated_at=now(), trace_id=uuid4().hex, error_details=None,
            dispatch_status=None, dispatch_lease_until=None)
        db.execute('INSERT INTO cases VALUES(?,?,?,?)', (case['case_id'], complaint.complaint_id, digest, json.dumps(case)))
        _event(db, case, 'complaint_received', {})
        return case, True


def get(case_id):
    with connection() as db:
        row = db.execute('SELECT content FROM cases WHERE case_id=?', (case_id,)).fetchone()
    if row is None:
        raise LookupError('Case not found')
    return json.loads(row['content'])


def mutate(case_id, event, change):
    """Atomic read/check/write. Callback receives latest record while locked."""
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT content FROM cases WHERE case_id=?', (case_id,)).fetchone()
        if row is None:
            raise LookupError('Case not found')
        case = json.loads(row['content'])
        before = case['case_status']
        detail = change(case)
        if detail is None:  # Exact replay: no duplicate audit or mutation.
            return case
        after = case['case_status']
        if before != after and after not in TRANSITIONS.get(before, set()):
            raise ConflictError(f'Invalid case transition: {before} to {after}')
        case['updated_at'] = now()
        db.execute('UPDATE cases SET content=? WHERE case_id=?', (json.dumps(case), case_id))
        _event(db, case, event, detail)
        return case


def update(case_id, event, **values):
    def apply(case):
        case.update(values)
        return {}
    return mutate(case_id, event, apply)


def record(case_id, event, detail):
    with connection() as db:
        row = db.execute('SELECT content FROM cases WHERE case_id=?', (case_id,)).fetchone()
        if row is None:
            raise LookupError('Case not found')
        _event(db, json.loads(row['content']), event, detail)


def list_cases(status=None, risk=None, limit=50, offset=0):
    clauses, values = [], []
    for field, value in (('case_status', status), ('risk', risk)):
        if value:
            clauses.append(f"json_extract(content, '$.{field}') = ?")
            values.append(value)
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    with connection() as db:
        rows = db.execute('SELECT content FROM cases' + where + ' ORDER BY rowid DESC LIMIT ? OFFSET ?',
                          [*values, limit, offset]).fetchall()
    return [json.loads(row['content']) for row in rows]


def audit(case_id):
    get(case_id)
    with connection() as db:
        rows = db.execute('SELECT * FROM audit WHERE case_id=? ORDER BY id', (case_id,)).fetchall()
    return [dict(id=row['id'], timestamp=row['timestamp'], event=row['event'], **json.loads(row['content'])) for row in rows]
