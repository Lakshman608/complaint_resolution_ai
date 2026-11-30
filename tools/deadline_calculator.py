"""Deterministic prototype calendar. No model, network, or date inference."""
import json
from datetime import date, timedelta
from schemas.models import DeadlineInput, DeadlineResult
from utils.settings import settings
from rules import DEADLINE_RULES


def holiday_calendar():
    rows = json.loads(settings().path('holidays_path').read_text(encoding='utf-8-sig'))
    holidays, years = set(), set()
    for row in rows:
        day = date.fromisoformat(row['date'])
        if type(row['year']) is not int or day.year != row['year']:
            raise ValueError('Invalid holiday year/date')
        if day in holidays:
            raise ValueError('Duplicate holiday date')
        holidays.add(day)
        years.add(day.year)
    # Coverage is explicitly supplied by the dataset, never inferred for other years.
    if any(sum(d.year == y for d in holidays) < 11 for y in years):
        raise ValueError('Incomplete federal holiday year (fewer than 11 dates)')
    return holidays, years


def calculate_deadline(request: DeadlineInput) -> DeadlineResult:
    rules = DEADLINE_RULES
    if request.rule_id not in rules:
        raise ValueError('Unsupported deadline rule_id')
    rule = rules[request.rule_id]
    result = DeadlineResult(rule_id=request.rule_id, deadline_type=rule['type'],
        start_date=request.error_reported_date, calculation_status='Needs Specialist Review',
        explanation='', citations=[request.rule_id])

    def review(reason):
        result.explanation = reason
        return result

    f = request.facts
    if request.error_reported_date is None or request.transaction_type is None or request.is_new_account is None:
        return review('Supply error_reported_date, transaction_type and is_new_account to determine a deadline.')
    if f.notice_requirements_confirmed is not True:
        return review('Confirm qualifying notice and receipt date, including timeliness and required contents.')
    qualifying_new = False
    if rule['regulation'] == 'Regulation E':
        if f.covered_eft_confirmed is not True:
            return review('Confirm this is a covered EFT error under 1005.11; product mapping is insufficient.')
        if (f.transfer_date is None) != (f.first_deposit_date is None):
            return review('Provide both transfer_date and first_deposit_date.')
        if f.transfer_date is not None:
            if not f.first_deposit_date <= f.transfer_date <= request.error_reported_date:
                return review('Transfer must be on/after first deposit and on/before notice receipt.')
            qualifying_new = 0 <= (f.transfer_date - f.first_deposit_date).days <= 30
            if qualifying_new != request.is_new_account:
                return review('New-account flag conflicts with transfer and first-deposit dates.')
        elif request.is_new_account:
            return review('New-account flag alone is insufficient: supply transfer and first-deposit dates.')
        if request.rule_id == '1005.11(c)(1)' and qualifying_new:
            return review('Use 1005.11(c)(3)(i) for a qualifying new-account transfer.')
        if request.rule_id == '1005.11(c)(3)(i)':
            if not qualifying_new:
                return review('20 business days requires a transfer within 30 days after first deposit.')
            result.citations.append('1005.11(c)(1)')
        if request.rule_id in ('1005.11(c)(2)', '1005.11(c)(3)(ii)'):
            if not (f.unable_to_complete_initial_investigation is True
                    and f.extension_requirements_confirmed is True and f.extension_evidence):
                return review('Extension requires verified inability to finish the initial investigation and documented compliance with all 1005.11(c)(2) conditions (including credit or exception and notices).')
            if request.rule_id.endswith('(ii)'):
                if not (qualifying_new or f.initiated_outside_state is True or request.transaction_type == 'pos_debit'):
                    return review('90 days requires qualifying new account, POS debit, or initiation outside a state.')
                result.citations.append('1005.11(c)(2)')
    else:
        if f.billing_error_confirmed is not True or f.written_notice_confirmed is not True:
            return review('Confirm a qualifying billing error and written notice under 1026.13(a)-(b).')
        if request.rule_id == '1026.13(c)(1)' and f.resolved_within_30_days is True:
            result.calculation_status = 'Not Required'
            return review('Separate acknowledgment not required when the applicable resolution procedures were completed within 30 days.')
        if request.rule_id == '1026.13(c)(2)':
            result.maximum_due_date = request.error_reported_date + timedelta(days=rule['days'])
            cycles = f.complete_billing_cycles
            if not cycles:
                result.calculation_status = 'Maximum Only'
                return review('90-day ceiling only; exact deadline requires two complete billing cycles after notice. The earlier two-cycle deadline still applies.')
            if (len(cycles) != 2 or cycles[0][0] <= request.error_reported_date
                or any(start >= end for start, end in cycles)
                or cycles[1][0] != cycles[0][1] + timedelta(days=1)):
                return review('Provide the first two complete consecutive billing-cycle start/end pairs after notice; do not infer cycle dates.')
            result.due_date = min(cycles[1][1], result.maximum_due_date)
            result.days_counted = (result.due_date - request.error_reported_date).days
            result.calculation_status = 'Success'
            result.explanation = 'Earlier of supplied second complete cycle end and 90 calendar days after receipt; supplied cycles must be verified by the bank.'
            return result
    if rule['type'] == 'calendar_days':
        result.due_date = request.error_reported_date + timedelta(days=rule['days'])
        result.days_counted = rule['days']
        result.explanation = 'Calendar days after receipt; weekends and holidays are included.'
    else:
        holidays, years = holiday_calendar()
        cursor = request.error_reported_date
        if cursor.year not in years:
            return review(f'Holiday coverage missing for {cursor.year}.')
        while result.days_counted < rule['days']:
            cursor += timedelta(days=1)
            if cursor.year not in years:
                result.days_counted = result.weekends_skipped = 0
                result.holidays_skipped = []
                return review(f'Holiday coverage missing for {cursor.year}. No deadline calculated.')
            if cursor.weekday() >= 5:
                result.weekends_skipped += 1
            elif cursor in holidays:
                result.holidays_skipped.append(cursor)
            else:
                result.days_counted += 1
        result.due_date = cursor
        result.explanation = 'Receipt day excluded. Prototype business days exclude Saturday, Sunday and supplied observed federal holidays; verify the institution-specific legal business-day calendar.'
    result.calculation_status = 'Success'
    return result
