"""Minimal direct Azure OpenAI chat probe; does not run either complaint agent."""
import argparse
from pathlib import Path

from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import AzureOpenAI


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--endpoint', required=True)
    parser.add_argument('--deployment', default='gpt-4.1-mini')
    parser.add_argument('--api-version', default='2025-01-01-preview')
    parser.add_argument('--auth', choices=('entra', 'api-key'), default='entra')
    args = parser.parse_args()

    def call(**auth):
        with AzureOpenAI(azure_endpoint=args.endpoint, api_version=args.api_version,
                         timeout=15, max_retries=0, **auth) as client:
            response = client.chat.completions.create(
                model=args.deployment,
                messages=[{'role': 'user', 'content': 'hi'}],
                max_completion_tokens=32,
            )
            print('Chat call succeeded; response id:', response.id)

    if args.auth == 'api-key':
        env_path = Path(__file__).resolve().parents[1] / '.env'
        key = next((line.partition('=')[2].strip() for line in env_path.read_text(encoding='utf-8-sig').splitlines()
                    if line.startswith('AZURE_OPENAI_API_KEY=')), '')
        if not key:
            raise ValueError('AZURE_OPENAI_API_KEY is missing in .env')
        call(api_key=key)
    else:
        with DefaultAzureCredential() as credential:
            token_provider = get_bearer_token_provider(
                credential, 'https://cognitiveservices.azure.com/.default'
            )
            call(azure_ad_token_provider=token_provider)


if __name__ == '__main__':
    main()
