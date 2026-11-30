"""Run: python -m streamlit run streamlit_app.py"""
import json
import os
from pathlib import Path
from uuid import uuid4

import streamlit as st
from dotenv import load_dotenv
from pydantic import ValidationError

from frontend.client import request, ApiError
from schemas.models import Complaint

load_dotenv(Path(__file__).resolve().parent / '.env', override=False)
BASE_URL = os.getenv('BACKEND_URL', 'http://127.0.0.1:8000')
STATUSES = ['Received', 'Processing', 'Pending Approval', 'Approved', 'Rejected',
            'Completed', 'Needs Specialist Review', 'Failed']
PRODUCTS = ['Credit card', 'Checking or savings account', 'Money transfer, virtual currency, or money service']

st.set_page_config(page_title='Complaint desk', page_icon='🏦', layout='wide')


def identify_submission(payload, previous=None):
    """Reuse an ID only when every validated input field is unchanged."""
    data = {key: value for key, value in payload.items() if key != 'complaint_id'}
    old = {key: value for key, value in (previous or {}).items() if key != 'complaint_id'}
    identifier = (previous['complaint_id']
                  if previous and data == old
                  and previous['complaint_id'].startswith('demo-transfer-')
                  else 'demo-transfer-' + uuid4().hex)
    return dict(data, complaint_id=identifier)


def api(method, path, **kwargs):
    return request(BASE_URL, st.session_state.employee_key, method, path, **kwargs)


def clear_saved_view():
    st.session_state.pop('active_case', None)


def start_new_complaint():
    for key in list(st.session_state):
        if key.startswith('input_') or key in ('complaint_id', 'active_case', 'pending_submission', 'last_submitted_facts'):
            del st.session_state[key]


def yes_no(label, key):
    return {'Unknown': None, 'Yes': True, 'No': False}[
        st.selectbox(label, ['Unknown', 'Yes', 'No'], key=key)]


def show_case(case):
    st.subheader('Case record')
    st.caption(f"Case {case['case_id']} · Complaint {case['complaint_id']}")
    cols = st.columns(4)
    for col, label, value in zip(cols, ['Status', 'Risk', 'Due date', 'Approval'],
            [case.get('case_status'), case.get('risk'), case.get('due_date'), case.get('approval_status')]):
        col.metric(label, value or 'Not available')
    if case.get('error_details'):
        st.warning(case['error_details'].get('message', 'This case needs attention.'))
    st.write('**Complaint**')
    st.text(case.get('complaint_description', ''))
    st.write('**Product:**', case.get('product') or 'Not classified')
    st.write('**Issue:**', case.get('issue') or 'Not classified')
    st.write('**Risk reason:**', case.get('risk_reason') or 'Not available')
    with st.expander('Submitted facts and triage reasoning'):
        st.json(case.get('complaint_data') or {})
        st.json(case.get('triage_result') or {})
    draft, evidence, deadline, approval, audit = st.tabs(
        ['Draft reply', 'Regulatory evidence', 'Deadline calculation', 'Approval', 'Audit & trace'])
    with draft:
        st.caption('Saved draft for staff review. Displaying or approving it does not send a customer email.')
        st.text(case.get('draft_response') or 'No draft is available.')
    with evidence:
        st.write('**Rule cited:**', case.get('rule_cited') or 'None')
        resolution = case.get('resolution_result') or {}
        st.write(resolution.get('applicability_reason', ''))
        for citation in case.get('citations') or []:
            st.write(citation['paragraph_id'])
            url = citation.get('source_url', '')
            if url.startswith('https://'):
                st.link_button('Open cited source', url)
        for i, doc in enumerate(case.get('retrieved_regulations') or []):
            with st.expander(f"{i + 1}. {doc.get('paragraph_id', 'Paragraph')} — {doc.get('regulation', '')}"):
                st.text(doc.get('content', ''))
                if doc.get('source_url', '').startswith('https://'):
                    st.link_button('Official source', doc['source_url'])
    with deadline:
        result = case.get('deadline_result')
        if result:
            st.write(result.get('explanation', ''))
            st.json(result)
        else:
            st.info('No deadline has been calculated for this case.')
    with approval:
        st.write('**Email dispatch:**', case.get('dispatch_status') or 'Not dispatched')
        st.write('**Reviewer:**', case.get('reviewer') or 'Awaiting decision')
        st.write('**Reviewer comments:**', case.get('reviewer_comments') or 'None')
        st.write('**Decision time:**', case.get('decision_at') or case.get('approved_at') or 'Not recorded')
        st.caption('Reviewers approve or reject through the configured email workflow. Refresh the case after a decision.')
        if case.get('case_status') == 'Pending Approval':
            if st.button('Retry approval dispatch', key=f"dispatch-{case['case_id']}"):
                updated = api('POST', f"/complaints/{case['case_id']}/approval/retry")
                st.session_state.active_case = updated
                st.info(f"Dispatch status: {updated.get('dispatch_status')}")
    with audit:
        st.code(case.get('trace_id') or 'No trace ID', language=None)
        if st.button('Load audit events', key=f"audit-{case['case_id']}"):
            events = api('GET', f"/audit/{case['case_id']}")
            st.json(events)
        st.caption('Audit events include saved agent, retrieval and tool activity. Application Insights tracing requires backend configuration.')
    st.download_button('Download case JSON', json.dumps(case, indent=2),
                       file_name=f"case-{case['case_id']}.json", mime='application/json')


def submit_page():
    st.header('New complaint')
    st.write('Describe the complaint. The agents classify it, retrieve the applicable rule and prepare a cited reply.')
    st.button('Start another complaint', on_click=start_new_complaint)
    with st.form('complaint_form'):
        st.caption('A unique complaint ID is generated automatically when you submit.')
        narrative = st.text_area('Complaint description', key='input_description', height=160, max_chars=16000)
        left, right = st.columns(2)
        with left:
            reported = st.date_input('Error reported date', value=None, key='input_reported')
            transaction = st.selectbox('Transaction type',
                ['Unknown', 'electronic_transfer', 'credit_card_purchase', 'debit_card_purchase', 'wire_transfer', 'other'],
                key='input_transaction',
                help='Choose the transaction type supported by the case facts. Use Unknown if it is not established.')
        with right:
            new_account = yes_no('Is this a new account?', 'input_new')
            synthetic = st.multiselect('Synthetic fields added for this demo',
                ['error_reported_date', 'transaction_type', 'is_new_account', 'facts'], key='input_synthetic')
        facts = {}
        with st.expander('Confirmed facts for deadline calculation', expanded=True):
            st.caption('Only confirm facts supported by the case. Unknown facts may require specialist review.')
            labels = {
                'notice_requirements_confirmed': 'Qualifying notice requirements confirmed?',
                'covered_eft_confirmed': 'Covered electronic funds transfer confirmed?',
                'billing_error_confirmed': 'Qualifying credit-card billing error confirmed?',
                'written_notice_confirmed': 'Qualifying written notice confirmed?',
                'unable_to_complete_initial_investigation': 'Unable to complete the initial investigation?',
                'extension_requirements_confirmed': 'Extension requirements confirmed?',
                'initiated_outside_state': 'Transfer initiated outside the state?',
                'resolved_within_30_days': 'Resolved within 30 days?',
            }
            for name, label in labels.items():
                facts[name] = yes_no(label, 'input_' + name)
            for name, label in [('transfer_date', 'Transfer date'), ('first_deposit_date', 'First deposit date')]:
                facts[name] = st.date_input(label, value=None, key='input_' + name)
            facts['extension_evidence'] = st.text_area('Extension evidence', key='input_extension', max_chars=2000) or None
            st.caption('Credit cards: enter both complete billing cycles after notice, only if known.')
            cycles = []
            for number in (1, 2):
                a, b = st.columns(2)
                start = a.date_input(f'Cycle {number} start', value=None, key=f'input_cycle{number}s')
                end = b.date_input(f'Cycle {number} end', value=None, key=f'input_cycle{number}e')
                cycles.append((start, end))
        submitted = st.form_submit_button('Process complaint', type='primary')
    if submitted:
        flat = [day for pair in cycles for day in pair]
        if any(day is not None for day in flat) and not all(day is not None for day in flat):
            st.error('Enter all four billing-cycle dates, or leave all four blank.')
            return
        if all(day is not None for day in flat):
            if any(a > b for a, b in cycles) or cycles[1][0] <= cycles[0][1]:
                st.error('Billing cycles must have ordered dates and must not overlap.')
                return
        facts['complete_billing_cycles'] = cycles if all(day is not None for day in flat) else None
        try:
            payload = Complaint(complaint_id='pending', complaint_description=narrative,
                error_reported_date=reported, transaction_type=None if transaction == 'Unknown' else transaction,
                is_new_account=new_account, synthetic_fields=synthetic, facts=facts)
        except ValidationError as exc:
            for error in exc.errors():
                st.error(f"{' → '.join(map(str, error['loc']))}: {error['msg']}")
            return
        with st.spinner('Processing complaint and preparing the case record…'):
            submitted_payload = identify_submission(payload.model_dump(mode='json'),
                st.session_state.get('pending_submission'))
            st.session_state.pending_submission = submitted_payload
            st.session_state.pop('active_case', None)
            st.session_state.active_case = api('POST', '/complaints/process', json=submitted_payload)
            st.session_state.last_submitted_facts = {
                'complaint_id': submitted_payload['complaint_id'],
                'error_reported_date': submitted_payload['error_reported_date'],
                'transaction_type': submitted_payload['transaction_type'],
                'is_new_account': submitted_payload['is_new_account'],
                'notice_requirements_confirmed': submitted_payload['facts']['notice_requirements_confirmed'],
                'covered_eft_confirmed': submitted_payload['facts']['covered_eft_confirmed'],
            }
        result_case = st.session_state.active_case
        if result_case.get('case_status') == 'Needs Specialist Review':
            st.warning('This case needs specialist review. No approval email was sent because no final draft was released.')
        elif result_case.get('case_status') == 'Pending Approval':
            if result_case.get('dispatch_status') == 'Sent':
                st.success('High-risk draft sent to the Logic App for reviewer approval.')
            elif result_case.get('dispatch_status') == 'Failed':
                st.error('The case needs approval, but the Logic App dispatch failed. Open Approval for details and retry.')
            else:
                st.info(f"Approval case status: {result_case.get('dispatch_status') or 'pending dispatch'}")
        elif result_case.get('case_status') == 'Completed':
            st.success('Normal-risk case completed. Approval email is not required.')
        if st.session_state.get('last_submitted_facts'):
            with st.expander('Facts submitted to the backend'):
                st.json(st.session_state.last_submitted_facts)
    if st.session_state.get('active_case'):
        if st.button('Refresh case'):
            st.session_state.active_case = api('GET', '/complaints/' + st.session_state.active_case['case_id'])
        show_case(st.session_state.active_case)


def records_page():
    st.header('Case records')
    a, b, c = st.columns(3)
    status = a.selectbox('Status', ['All'] + STATUSES)
    risk = b.selectbox('Risk', ['All', 'High', 'Normal'])
    page = c.number_input('Page', min_value=1, value=1, step=1)
    params = {'limit': 25, 'offset': (page - 1) * 25}
    if status != 'All': params['status'] = status
    if risk != 'All': params['risk'] = risk
    st.button('Refresh records')
    cases = api('GET', '/complaints', params=params)
    if not cases:
        st.info('No cases on this page. Try another filter or page.')
        return
    st.dataframe([{key: row.get(key) for key in ('complaint_id', 'product', 'issue', 'risk',
        'due_date', 'case_status', 'approval_status')} for row in cases], hide_index=True, width='stretch')
    choices = {case['case_id']: case for case in cases}
    selected = st.selectbox('Open case', list(choices),
        format_func=lambda value: f"{choices[value]['complaint_id']} · {value}")
    show_case(api('GET', f'/complaints/{selected}'))


def search_page():
    st.header('Ask about a regulation')
    st.caption('Search the indexed paragraphs with embeddings and keywords. Results retain their official source citations.')
    with st.form('regulation_search'):
        product = st.selectbox('Product', PRODUCTS)
        question = st.text_input('Question', placeholder='How long does the bank have to investigate an account error?')
        submitted = st.form_submit_button('Search regulations')
    if submitted:
        if len(question.strip()) < 3:
            st.error('Enter a question with at least three characters.')
            return
        with st.spinner('Searching regulatory paragraphs…'):
            result = api('POST', '/regulations/search', json={'search_query': question, 'product': product})
        if not result.get('documents'):
            st.info('No matching paragraphs were returned. Specialist review may be needed.')
        for doc in result.get('documents', []):
            with st.container(border=True):
                st.subheader(doc.get('paragraph_id', 'Paragraph'))
                st.text(doc.get('content', ''))
                if doc.get('source_url', '').startswith('https://'):
                    st.link_button('Official source', doc['source_url'])


with st.sidebar:
    st.title('Complaint desk')
    st.caption('Staff review workspace')
    st.text_input('Employee API key', type='password', key='employee_key',
                  on_change=clear_saved_view,
                  help='Use API_KEY from your application configuration, not an Azure model key.')
    page_name = st.radio('Workspace', ['New complaint', 'Case records', 'Regulatory questions'])
    st.caption('High-risk drafts require approval through the email workflow.')
if not st.session_state.employee_key:
    st.info('Enter your employee API key in the sidebar to open the workspace.')
    st.stop()
try:
    {'New complaint': submit_page, 'Case records': records_page,
     'Regulatory questions': search_page}[page_name]()
except ApiError as exc:
    st.error(str(exc))
