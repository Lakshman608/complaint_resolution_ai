"""Small MCP adapter shared by the LangChain agent and the FastAPI endpoint."""
import asyncio

from fastmcp import Client

from rules import DEADLINE_RULES
from schemas.models import DeadlineInput, DeadlineResult
from utils.settings import settings


class DeadlineMCPError(RuntimeError):
    """The MCP server failed or returned invalid output; never fall back silently."""


async def calculate_deadline_via_mcp(request: DeadlineInput) -> DeadlineResult:
    if request.rule_id not in DEADLINE_RULES:
        raise ValueError('Unsupported deadline rule_id')
    transport = settings().deadline_mcp_url
    try:
        # Connect to the independently running HTTP MCP server.
        async with asyncio.timeout(30):
            async with Client(transport) as client:
                response = await client.call_tool(
                    'calculate_deadline',
                    {'request': request.model_dump(mode='json')},
                    timeout=15,
                )
                if response.is_error or response.structured_content is None:
                    raise DeadlineMCPError('Deadline MCP tool returned no valid structured result')
                result = DeadlineResult.model_validate(response.structured_content)
                if result.rule_id != request.rule_id or result.start_date != request.error_reported_date:
                    raise DeadlineMCPError('Deadline MCP result does not match the submitted request')
                return result
    except asyncio.CancelledError:
        raise
    except DeadlineMCPError:
        raise
    except Exception as exc:
        # Do not expose subprocess or protocol exception contents to the model/client.
        raise DeadlineMCPError(
            'Deadline MCP call failed. Start the HTTP MCP service and check DEADLINE_MCP_URL and holiday data.'
        ) from exc
