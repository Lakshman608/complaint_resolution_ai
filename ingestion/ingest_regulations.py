"""Explicit command: python -m ingestion.ingest_regulations [--validate-only]."""
import argparse
import asyncio
from azure.core.credentials import AzureKeyCredential
from azure.core.exceptions import ResourceNotFoundError
from azure.identity.aio import DefaultAzureCredential
from azure.search.documents.indexes.aio import SearchIndexClient
from azure.search.documents.indexes.models import (
    SearchIndex, SimpleField, SearchableField, SearchField, SearchFieldDataType,
    VectorSearch, VectorSearchProfile, HnswAlgorithmConfiguration,
)
from ingestion.data_loader import load_regulations
from tools.regulatory_retriever import embed, search_client
from utils.settings import settings


def index_schema():
    fields = [SimpleField(name='id', type='Edm.String', key=True)]
    for name in ('regulation', 'section', 'paragraph_id', 'comment_id', 'document_type'):
        fields.append(SimpleField(name=name, type='Edm.String', filterable=True))
    fields += [SearchableField(name=n, type='Edm.String') for n in ('heading', 'content')]
    fields += [SimpleField(name=n, type='Edm.String') for n in ('source_url', 'source_metadata')]
    fields.append(SearchField(name='applicable_products', type=SearchFieldDataType.Collection(SearchFieldDataType.String), filterable=True))
    fields.append(SearchField(name='content_vector', type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
        searchable=True, vector_search_dimensions=settings().embedding_dimensions, vector_search_profile_name='regulatory-hnsw'))
    return SearchIndex(name=settings().azure_search_index_name, fields=fields,
        vector_search=VectorSearch(algorithms=[HnswAlgorithmConfiguration(name='hnsw')],
            profiles=[VectorSearchProfile(name='regulatory-hnsw', algorithm_configuration_name='hnsw')]))


async def main(validate_only=False):
    docs = load_regulations()
    print(f'Validated {len(docs)} unique regulatory paragraphs; original files unchanged.')
    if not settings().path('interpretations_path').exists():
        print('LIMITATION: official interpretations file missing; only supplied regulation text is available.')
    if validate_only:
        return
    s = settings()
    s.require('azure_search_endpoint', 'azure_openai_embedding_endpoint', 'azure_openai_embedding_deployment')
    print(f'Embedding deployment: {s.azure_openai_embedding_deployment}; API version: {s.azure_openai_embedding_api_version}')
    # Verify the embedding deployment before creating or changing the index.
    first_batch = docs[:32]
    first_vectors = await embed([d['content'] for d in first_batch])
    if len(first_vectors) != len(first_batch):
        raise RuntimeError('Embedding service returned an unexpected vector count')
    async with DefaultAzureCredential() as identity:
        credential = AzureKeyCredential(s.azure_search_api_key) if s.azure_search_api_key else identity
        async with SearchIndexClient(s.azure_search_endpoint, credential, retry_total=2) as client:
            try:
                existing = await client.get_index(s.azure_search_index_name)
                vector_field = next(f for f in existing.fields if f.name == 'content_vector')
                if vector_field.vector_search_dimensions != s.embedding_dimensions:
                    raise ValueError('Existing index has different embedding dimensions; choose a new index name')
                required = {f.name for f in index_schema().fields}
                if not required <= {f.name for f in existing.fields}:
                    raise ValueError('Existing index has an incompatible schema; choose a new index name')
            except ResourceNotFoundError:
                await client.create_index(index_schema())
    async with search_client() as client:
        for offset in range(0, len(docs), 32):
            batch = docs[offset:offset + 32]
            vectors = first_vectors if offset == 0 else await embed([d['content'] for d in batch])
            if len(vectors) != len(batch):
                raise RuntimeError('Embedding service returned an unexpected vector count')
            for doc, vector in zip(batch, vectors):
                doc['content_vector'] = vector
            outcomes = await client.merge_or_upload_documents(batch)
            if any(not result.succeeded for result in outcomes):
                raise RuntimeError('Search upload failed for one or more documents; safe to rerun ingestion')
            print(f'Uploaded {min(offset + 32, len(docs))}/{len(docs)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--validate-only', action='store_true')
    args = parser.parse_args()
    print(f'Ingestion started; validate_only={args.validate_only}', flush=True)
    try:
        asyncio.run(main(validate_only=args.validate_only))
    except KeyboardInterrupt:
        print('Ingestion interrupted by user.', flush=True)
        raise
    except Exception as exc:
        print(f'Ingestion failed in main: {type(exc).__name__}: {exc}', flush=True)
        raise
