"""HTTP-only frontend adapter. Agents and case storage stay in FastAPI."""
import httpx
from urllib.parse import urlparse


class ApiError(Exception):
    pass


def request(base_url, api_key, method, path, **kwargs):
    parsed = urlparse(base_url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ApiError('Backend URL is invalid. Set BACKEND_URL to your API address, for example http://127.0.0.1:8000 when both apps run on the VM.')
    try:
        response = httpx.request(method, base_url.rstrip('/') + path,
                                headers={'X-API-Key': api_key}, timeout=httpx.Timeout(600, connect=10), **kwargs)
    except httpx.TimeoutException:
        raise ApiError('The request timed out. Check Case records before submitting again; processing may still be running.') from None
    except httpx.RequestError:
        raise ApiError('Cannot reach the backend. Check that the API service is running.') from None
    if response.status_code in (401, 403):
        raise ApiError('Access denied. Enter the application API key, not the Azure model key.')
    if response.status_code == 409:
        raise ApiError('This record conflicts with an existing case or its current status. Refresh the case; use a new complaint ID for a different complaint.')
    if response.status_code == 422:
        try:
            detail = response.json().get('detail')
        except ValueError:
            detail = None
        if isinstance(detail, str):
            raise ApiError(detail)
    if response.status_code >= 400:
        raise ApiError(f'Request failed (HTTP {response.status_code}). Check the submitted fields and backend logs.')
    return response.json()

