"""Offline deployment smoke check: python -m scripts.check_vm.

Uses a temporary SQLite database and a real stdio MCP subprocess.
Never invokes Azure models, Search, Logic Apps, or the complaint agents.
"""
import asyncio
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from repositories import case_repository as repo
from schemas.models import DeadlineInput
from tools.deadline_calculator import calculate_deadline
from tools.deadline_mcp_client import calculate_deadline_via_mcp
from utils.settings import settings


async def main():
    s = settings()
    original_path = s.database_path
    try:
        with TemporaryDirectory() as directory:
            s.database_path = str(Path(directory) / 'smoke.db')
            repo.initialize()
            with repo.connection() as db:
                assert db.execute('SELECT COUNT(*) FROM cases').fetchone()[0] == 0
            print('PASS: SQLite initialization and read in temporary database', flush=True)
    finally:
        s.database_path = original_path

    request = DeadlineInput(
        rule_id='1005.11(c)(1)', error_reported_date=date(2026, 11, 23),
        transaction_type='electronic_transfer', is_new_account=False,
        facts={'notice_requirements_confirmed': True, 'covered_eft_confirmed': True},
    )
    expected = calculate_deadline(request)
    actual = await calculate_deadline_via_mcp(request)
    assert actual == expected, 'MCP result differs from the deterministic calculator'
    assert actual.calculation_status == 'Success', actual.explanation
    assert actual.due_date == date(2026, 12, 8), actual.due_date
    print('PASS: real stdio MCP subprocess; due_date=2026-12-08', flush=True)


if __name__ == '__main__':
    asyncio.run(main())
