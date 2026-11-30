"""Shared create_agent setup. Business workflow remains in complaint_service.py."""
import asyncio
import json
from contextlib import asynccontextmanager
from time import perf_counter
from urllib.parse import urlsplit, parse_qs

import httpx
from azure.identity.aio import DefaultAzureCredential, get_bearer_token_provider
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware, wrap_tool_call
from langchain.agents.structured_output import (
    ToolStrategy, StructuredOutputValidationError, MultipleStructuredOutputsError,
)
from langchain_core.messages import AIMessage, ToolMessage
from langchain_openai import AzureChatOpenAI
from pydantic import ValidationError

from utils.settings import settings


class AgentOutputError(ValueError):
    """Malformed or unsupported model output; route to specialist review."""


@asynccontextmanager
async def chat_model(*, agent_tools=True):
    s = settings()
    s.require('azure_openai_endpoint', 'azure_openai_chat_deployment', 'azure_openai_api_version')
    url = urlsplit(s.azure_openai_endpoint)
    deployment = s.azure_openai_chat_deployment
    version = s.azure_openai_api_version
    if url.path.strip('/'):
        parts = url.path.strip('/').split('/')
        if len(parts) != 5 or parts[:2] != ['openai', 'deployments'] or parts[3:] != ['chat', 'completions']:
            raise ValueError('Use the Azure resource root or the deployment chat/completions URL')
        deployment = parts[2]
        version = parse_qs(url.query).get('api-version', [version])[0]
    async with DefaultAzureCredential() as credential, httpx.AsyncClient() as async_http:
        with httpx.Client() as sync_http:
            yield AzureChatOpenAI(
                azure_endpoint=f'{url.scheme}://{url.netloc}',
                azure_deployment=deployment,
                api_version=version,
                api_key=s.azure_openai_api_key or None,
                azure_ad_async_token_provider=None if s.azure_openai_api_key else get_bearer_token_provider(
                    credential, 'https://cognitiveservices.azure.com/.default'),
                http_client=sync_http, http_async_client=async_http,
                model_kwargs={'parallel_tool_calls': False} if agent_tools else {},
                max_retries=2, timeout=60,
            )


async def run_agent(role, system_prompt, payload, output_model, tools=(), record=None):
    """Let create_agent manage each agent's model/tool loop, with no checkpointer."""
    s, started = settings(), perf_counter()
    names = {tool.name for tool in tools}
    if role not in ('triage', 'resolution') or (role == 'triage' and tools):
        raise ValueError('Only resolution may have business tools')
    if names - {'retrieve_regulation', 'calculate_deadline'}:
        raise ValueError('Unapproved tool registration')

    @wrap_tool_call
    async def handle_validation_errors(request, handler):
        try:
            return await handler(request)
        except (ValueError, ValidationError) as exc:
            message = 'Invalid tool input' if isinstance(exc, ValidationError) else str(exc)
            result = {'error': message, 'status': 'Needs Specialist Review'}
            if record:
                record('tool_rejected', {'tool': request.tool_call['name'], 'result': result})
            return ToolMessage(content=json.dumps(result), tool_call_id=request.tool_call['id'])

    if record:
        record('agent_started', {'agent': role, 'deployment': s.azure_openai_chat_deployment,
                                'prompt_version': s.prompt_version, 'framework': 'LangChain create_agent'})
    try:
        async with asyncio.timeout(180), chat_model() as model:
            agent = create_agent(
                model=model,
                tools=list(tools),
                system_prompt=system_prompt,
                # ToolStrategy works with tool-capable Azure deployments without
                # guessing native structured-output support from deployment names.
                response_format=ToolStrategy(schema=output_model, handle_errors=True),
                middleware=[
                    ModelCallLimitMiddleware(run_limit=8, exit_behavior='error'),
                    ToolCallLimitMiddleware(run_limit=12, exit_behavior='error'),
                    handle_validation_errors,
                ],
                name=f'{role}_agent',
            )
            try:
                if record:
                    record('agent_invoking', {'agent': role})
                state = await agent.ainvoke(
                    {'messages': [{'role': 'user', 'content': json.dumps(payload)}]},
                    config={'run_name': f'{role}_agent', 'tags': [role, s.prompt_version],
                            'recursion_limit': 50},
                )
                model_messages = [message for message in state['messages'] if isinstance(message, AIMessage)]
                usage_total = {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0}
                reported_usage = any(message.usage_metadata for message in model_messages)
                for call_number, message in enumerate(model_messages, start=1):
                    usage = message.usage_metadata or {}
                    model_name = message.response_metadata.get('model_name') or s.azure_openai_chat_deployment
                    for key in usage_total:
                        usage_total[key] += usage.get(key, 0)
                    print(f'[agent {role}] model_call={call_number} model={model_name} '
                          f'input_tokens={usage.get("input_tokens", "unavailable")} '
                          f'output_tokens={usage.get("output_tokens", "unavailable")} '
                          f'total_tokens={usage.get("total_tokens", "unavailable")}', flush=True)
                print(f'[agent {role}] model_calls={len(model_messages)} '
                      f'token_total={usage_total if reported_usage else "unavailable"}', flush=True)
                if state.get('structured_response') is None:
                    raise AgentOutputError('Agent did not return a structured result')
                result = output_model.model_validate(state['structured_response'])
                print(f'[agent {role}] structured output: {result.model_dump_json(indent=2)}', flush=True)
            except (StructuredOutputValidationError, MultipleStructuredOutputsError, ValidationError) as exc:
                raise AgentOutputError('Agent returned invalid structured output') from exc
            if record:
                record('agent_completed', {'agent': role, 'deployment': s.azure_openai_chat_deployment,
                                           'model_calls': len(model_messages),
                                           'tokens': usage_total if reported_usage else None,
                                           'latency_ms': round((perf_counter() - started) * 1000)})
            return result
    except BaseException as exc:
        if record:
            record('agent_failed', {'agent': role, 'error_type': type(exc).__name__,
                                   'latency_ms': round((perf_counter() - started) * 1000)})
        raise

