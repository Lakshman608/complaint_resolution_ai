from pathlib import Path
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / '.env', extra='ignore')
    azure_openai_endpoint: str = ''
    # Root Azure resource endpoint for the embedding deployment.
    azure_openai_embedding_endpoint: str = ''
    azure_openai_embedding_api_version: str = '2023-05-15'
    azure_openai_embedding_api_key: str = ''
    azure_openai_api_key: str = ''
    azure_openai_api_version: str = '2024-02-01'
    azure_openai_chat_deployment: str = ''
    azure_openai_embedding_deployment: str = ''
    embedding_dimensions: int = Field(default=1536, ge=1)
    azure_search_endpoint: str = ''
    azure_search_api_key: str = ''
    azure_search_index_name: str = 'regulatory-index'
    approval_mode: str = 'mock'
    deadline_mcp_url: str = 'http://127.0.0.1:8001/mcp'
    azure_logic_app_url: str = ''
    approval_reviewer_email: str = ''
    approval_callback_secret: str = ''
    approval_callback_url: str = ''
    logic_app_auth_mode: str = 'sas'
    logic_app_audience: str = 'https://management.azure.com/.default'
    applicationinsights_connection_string: str = ''
    log_level: str = 'INFO'
    database_path: str = 'runtime/complaints.db'
    prompt_version: str = 'v1.0'
    retrieval_top_k: int = Field(default=5, ge=1, le=20)
    api_key: str = ''
    regulations_path: str = 'data/regulations.json'
    interpretations_path: str = 'data/regulation_e_interpretations.json'
    holidays_path: str = 'data/federal_holidays.json'

    def require(self, *names):
        missing = [n.upper() for n in names if not getattr(self, n)]
        if missing:
            raise ValueError('Missing configuration: ' + ', '.join(missing))

    def path(self, name):
        p = Path(getattr(self, name))
        return p if p.is_absolute() else ROOT / p

    @property
    def data_root(self):
        """Resolve configured input data beside the installed project files."""
        return ROOT


@lru_cache
def settings():
    return Settings()
