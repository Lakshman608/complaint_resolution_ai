import json
from langchain_core.tools import StructuredTool
from agents.langchain_client import AgentOutputError, run_agent
from utils.settings import ROOT
from guardrails.output_validator import validate_resolution, add_verified_citation_footer
from rules import DEADLINE_RULES, REGULATION_MAPPING
from schemas.models import Complaint, TriageResult, SearchInput, DeadlineInput, DeadlineResult, Resolution
from tools.regulatory_retriever import retrieve_regulation, retrieve_rule_by_id
from tools.deadline_mcp_client import calculate_deadline_via_mcp


async def run(complaint: Complaint, triage: TriageResult, record=None):
    documents, deadlines = [], []

    async def tool_handler(name, arguments):
        # Product and facts are bound here, not supplied or changed by the model.
        if name == 'retrieve_regulation':
            if set(arguments) != {'search_query'}:
                raise ValueError('retrieve_regulation accepts only search_query')
            request = SearchInput(search_query=arguments['search_query'], product=triage.product)
            if record:
                record('retrieval_query', {'query': request.search_query, 'product': triage.product})
            result = await retrieve_regulation(request)
            documents.extend(result['documents'])
        elif name == 'calculate_deadline':
            if set(arguments) != {'rule_id'} or arguments['rule_id'] not in DEADLINE_RULES:
                raise ValueError('calculate_deadline requires one supported rule_id')
            rule_id = arguments['rule_id']
            if DEADLINE_RULES[rule_id]['regulation'] != REGULATION_MAPPING[triage.product]:
                raise ValueError('Deadline rule conflicts with classified product')
            if rule_id not in {doc['paragraph_id'] for doc in documents}:
                exact = await retrieve_rule_by_id(rule_id, triage.product)
                if not exact:
                    raise ValueError('Selected deadline rule is absent from the regulatory index')
                documents.extend(exact)
                if record:
                    record('rule_retrieved', {'tool': name, 'rule_id': rule_id, 'documents': exact})
            deadline_result = await calculate_deadline_via_mcp(DeadlineInput(rule_id=rule_id,
                error_reported_date=complaint.error_reported_date, transaction_type=complaint.transaction_type,
                is_new_account=complaint.is_new_account, facts=complaint.facts))
            result = deadline_result.model_dump(mode='json')
            deadlines.append(result)
        else:
            raise AgentOutputError('Unapproved tool')
        if record:
            record('tool_completed', {'tool': name, 'result': result})
        return result

    async def search(search_query: str):
        return await tool_handler('retrieve_regulation', {'search_query': search_query})

    async def deadline(rule_id: str):
        return await tool_handler('calculate_deadline', {'rule_id': rule_id})

    tools = [
        StructuredTool.from_function(coroutine=search, name='retrieve_regulation',
            description='Retrieve regulatory paragraphs for the classified product. Provide a focused search query.'),
        StructuredTool.from_function(coroutine=deadline, name='calculate_deadline',
            description='Call the FastMCP deadline tool using original complaint facts. The selected rule is verified against the regulatory index.'),
    ]
    prompt = (ROOT / 'prompts/resolution_prompt.txt').read_text(encoding='utf-8')
    prompt += '\nSupported deadline rules:\n' + json.dumps(DEADLINE_RULES)
    payload = {'complaint': complaint.agent_input(), 'triage': triage.model_dump(mode='json')}
    for attempt in range(2):
        result = await run_agent('resolution', prompt, payload, Resolution, tools=tools, record=record)
        if result.deadline:
            actual = next((item for item in reversed(deadlines)
                           if item['rule_id'] == result.deadline.rule_id), None)
            if actual:
                result.deadline = DeadlineResult.model_validate(actual)
        try:
            add_verified_citation_footer(result, documents)
            validate_resolution(complaint, triage, result, documents, deadlines)
            return result, documents, deadlines
        except AgentOutputError as exc:
            if attempt:
                raise
            if record:
                record('resolution_retry', {'reason': str(exc)})
            successful = [item for item in deadlines if item['calculation_status'] == 'Success']
            prompt += ('\nYour previous draft failed validation: ' + str(exc) +
                       '\nUse this exact calculator result: ' + json.dumps(successful[-1] if successful else None) +
                       '\nUse only the retrieved paragraph IDs and URLs as citations. '
                       'Write the calculator due date in the draft_response using an accepted date format.')
