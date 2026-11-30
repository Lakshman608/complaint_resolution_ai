import asyncio
import httpx
from contextlib import asynccontextmanager
from azure.core.credentials import AzureKeyCredential
from azure.identity.aio import DefaultAzureCredential
from azure.search.documents.aio import SearchClient
from azure.search.documents.models import VectorizedQuery
from langchain_openai import AzureOpenAIEmbeddings
from openai import APIConnectionError, NotFoundError
from rules import REGULATION_MAPPING
from schemas.models import SearchInput
from utils.settings import settings


async def embed(texts):
    s = settings()
    s.require('azure_openai_embedding_endpoint', 'azure_openai_embedding_deployment')
    embedding_key = s.azure_openai_embedding_api_key or s.azure_openai_api_key
    # Keep synchronous identity refresh and LangChain embedding I/O off the event loop.
    def run():
        from azure.identity import DefaultAzureCredential, get_bearer_token_provider
        with DefaultAzureCredential() as credential, httpx.Client() as http_client:
            model = AzureOpenAIEmbeddings(
                azure_endpoint=s.azure_openai_embedding_endpoint,
                azure_deployment=s.azure_openai_embedding_deployment,
                model='text-embedding-3-small',
                # The default 1536 dimensions need no request parameter.
                dimensions=s.embedding_dimensions if s.embedding_dimensions != 1536 else None,
                api_key=embedding_key or None,
                azure_ad_token_provider=None if embedding_key else get_bearer_token_provider(
                    credential, 'https://cognitiveservices.azure.com/.default'),
                openai_api_version=s.azure_openai_embedding_api_version,
                max_retries=2, request_timeout=30, http_client=http_client,
            )
            vectors = model.embed_documents(texts)
            if any(len(v) != s.embedding_dimensions for v in vectors):
                raise ValueError('Embedding dimensions do not match index configuration')
            return vectors
    for attempt in range(3):
        try:
            return await asyncio.to_thread(run)
        except APIConnectionError as exc:
            cause = exc.__cause__
            while cause is not None:
                print(f'[embedding] connection_error={type(cause).__name__} '
                      f'detail={str(cause)[:300]}', flush=True)
                cause = cause.__cause__
            raise
        except NotFoundError as exc:
            response = exc.response
            print(f'[embedding] attempt={attempt + 1} status=404 '
                  f'url={response.request.url} '
                  f'request_id={response.headers.get("apim-request-id", "unavailable")} '
                  f'region={response.headers.get("x-ms-region", "unavailable")}', flush=True)
            if attempt == 2:
                raise
            await asyncio.sleep(0.5 * (attempt + 1))


@asynccontextmanager
async def search_client():
    s = settings()
    s.require('azure_search_endpoint')
    async with DefaultAzureCredential() as identity:
        credential = AzureKeyCredential(s.azure_search_api_key) if s.azure_search_api_key else identity
        async with SearchClient(s.azure_search_endpoint, s.azure_search_index_name, credential,
                                retry_total=2, connection_timeout=10, read_timeout=30) as client:
            yield client


async def retrieve_regulation(request: SearchInput):
    regulation = REGULATION_MAPPING[request.product]
    if request.regulation is not None and request.regulation != regulation:
        raise ValueError('Regulation conflicts with product routing; specialist review required')
    top_k = request.top_k or settings().retrieval_top_k
    print(f'[retrieval] embedding_search_query={request.search_query!r} '
          f'product={request.product!r} regulation={regulation!r}', flush=True)
    vector = (await embed([request.search_query]))[0]
    # Values are validated enums; escaping also protects future taxonomy changes.
    product = request.product.replace("'", "''")
    filter_text = f"regulation eq '{regulation}' and applicable_products/any(p: p eq '{product}')"
    async with search_client() as client:
        results = await client.search(search_text=request.search_query,
            vector_queries=[VectorizedQuery(vector=vector, k_nearest_neighbors=max(50, top_k), fields='content_vector')],
            filter=filter_text, top=top_k,
            select=['id', 'regulation', 'section', 'paragraph_id', 'comment_id', 'heading', 'content', 'source_url', 'document_type'])
        documents = []
        async for row in results:
            doc = {key: value for key, value in row.items() if not key.startswith('@')}
            doc['score'] = row.get('@search.score')
            documents.append(doc)
    return {'documents': documents}


async def retrieve_rule_by_id(rule_id: str, product: str):
    regulation = REGULATION_MAPPING[product]
    escaped_id = rule_id.replace("'", "''")
    escaped_product = product.replace("'", "''")
    filter_text = (f"paragraph_id eq '{escaped_id}' and regulation eq '{regulation}' "
                   f"and applicable_products/any(p: p eq '{escaped_product}')")
    async with search_client() as client:
        results = await client.search(search_text='*', filter=filter_text, top=1,
            select=['id', 'regulation', 'section', 'paragraph_id', 'comment_id',
                    'heading', 'content', 'source_url', 'document_type'])
        return [{key: value for key, value in row.items() if not key.startswith('@')}
                async for row in results]
