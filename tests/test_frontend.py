"""Offline UI interactions: no real API, model, retrieval or email calls."""
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import httpx
from streamlit.testing.v1 import AppTest
from frontend.client import request, ApiError

ROOT = Path(__file__).resolve().parents[1]
CASE = {
    'case_id': 'test-case', 'complaint_id': 'test-complaint',
    'complaint_description': 'An unauthorized transfer appeared on my statement.',
    'case_status': 'Pending Approval', 'approval_status': 'Pending',
    'risk': 'High', 'product': 'Checking or savings account', 'issue': 'Managing an account',
    'draft_response': 'Test draft with a regulatory citation.',
    'due_date': '2026-12-08', 'dispatch_status': 'Mock Awaiting Decision',
}


def button(app, label):
    return next(item for item in app.button if item.label == label)


class FrontendTests(unittest.TestCase):
    def make_app(self):
        return AppTest.from_file(str(ROOT / 'streamlit_app.py'), default_timeout=20)

    def test_key_gate_makes_no_requests(self):
        with patch('frontend.client.request') as mock:
            app = self.make_app().run()
        self.assertFalse(app.exception)
        mock.assert_not_called()

    def test_submit_preserves_unknown_facts_and_id(self):
        with patch('frontend.client.request', return_value=CASE) as mock:
            app = self.make_app().run()
            app.text_input(key='employee_key').set_value('test-key').run()
            app.text_area(key='input_description').set_value(CASE['complaint_description'])
            app.selectbox(key='input_transaction').select('electronic_transfer')
            app.selectbox(key='input_new').select('No')
            app.selectbox(key='input_notice_requirements_confirmed').select('Yes')
            app.selectbox(key='input_covered_eft_confirmed').select('Yes')
            button(app, 'Process complaint').click().run()
            self.assertFalse(app.exception)
            payload = mock.call_args.kwargs['json']
            self.assertTrue(payload['complaint_id'].startswith('complaint-'))
            self.assertEqual(len(payload['complaint_id']), len('complaint-') + 12)
            self.assertIsNone(payload['facts']['complete_billing_cycles'])
            self.assertIsNone(payload['facts']['billing_error_confirmed'])
            self.assertIsNone(payload['is_new_account'])
            self.assertEqual(payload['transaction_type'], 'electronic_transfer')
            self.assertFalse(payload['is_new_account'])
            self.assertTrue(payload['facts']['notice_requirements_confirmed'])
            self.assertTrue(payload['facts']['covered_eft_confirmed'])
            self.assertTrue(any(m.value == 'Pending Approval' for m in app.metric))
            app.run()
            self.assertEqual(mock.call_count, 1, 'Rerenders must not resubmit complaints')

    def test_invalid_narrative_does_not_submit(self):
        with patch('frontend.client.request') as mock:
            app = self.make_app().run()
            app.text_input(key='employee_key').set_value('test-key').run()
            button(app, 'Process complaint').click().run()
            self.assertTrue(app.error)
            self.assertFalse(app.exception)
            mock.assert_not_called()

    def test_records_and_audit(self):
        def response(base, key, method, path, **kwargs):
            if path == '/complaints': return [CASE]
            if path.startswith('/audit/'): return [{'event': 'triage_recorded', 'model': 'test-model'}]
            return CASE
        with patch('frontend.client.request', side_effect=response):
            app = self.make_app().run()
            app.text_input(key='employee_key').set_value('test-key').run()
            app.radio[0].set_value('Case records').run()
            button(app, 'Load audit events').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.json)

    def test_partial_billing_cycles_block_submission(self):
        with patch('frontend.client.request') as mock:
            app = self.make_app().run()
            app.text_input(key='employee_key').set_value('test-key').run()
            app.text_area(key='input_description').set_value(CASE['complaint_description'])
            app.date_input(key='input_cycle1s').set_value(date(2026, 11, 23))
            button(app, 'Process complaint').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any('all four' in error.value for error in app.error))
            mock.assert_not_called()

    def test_search(self):
        with patch('frontend.client.request', return_value={'documents': []}) as mock:
            app = self.make_app().run()
            app.text_input(key='employee_key').set_value('test-key').run()
            app.radio[0].set_value('Regulatory questions').run()
            next(item for item in app.text_input if item.label == 'Question').set_value('When is the reply due?')
            button(app, 'Search regulations').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(mock.call_args.args[3], '/regulations/search')

    def test_api_auth_failure_is_readable(self):
        with patch('frontend.client.httpx.request', return_value=httpx.Response(401)):
            with self.assertRaisesRegex(ApiError, 'application API key'):
                request('http://localhost', 'wrong', 'GET', '/complaints')

    def test_timeout_warns_against_duplicate_submission(self):
        with patch('frontend.client.httpx.request', side_effect=httpx.ReadTimeout('private details')):
            with self.assertRaisesRegex(ApiError, 'Check Case records'):
                request('http://localhost', 'key', 'POST', '/complaints/process')


if __name__ == '__main__':
    unittest.main()
