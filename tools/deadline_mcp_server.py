"""Persistent HTTP MCP service: python -m tools.deadline_mcp_server."""
import argparse
from fastmcp import FastMCP

from schemas.models import DeadlineInput, DeadlineResult
from tools.deadline_calculator import calculate_deadline as compute_deadline


server = FastMCP(name='Regulatory Deadline Calculator')


@server.tool(name='calculate_deadline')
def calculate_deadline(request: DeadlineInput) -> DeadlineResult:
    """Calculate a regulatory deadline from supplied facts, without an LLM.

    Supply rule_id and known complaint facts in request. Missing eligibility
    facts return Needs Specialist Review. Calendar and business-day rules use
    the same deterministic calculator as the application. Never invent dates.
    """
    return compute_deadline(request)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8001)
    args = parser.parse_args()
    # Each calculation is independent; no server notifications or session state.
    server.run(transport='http', host='127.0.0.1', port=args.port,
               path='/mcp', stateless_http=True, json_response=True)
