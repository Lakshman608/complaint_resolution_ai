"""Score ten real regulatory question records with Azure AI Evaluation SDK."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from utils.settings import settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='JSONL: id, query, response, context, expected_paragraph_id, retrieved_paragraph_ids')
    parser.add_argument('--output', type=Path, default=Path('runtime/rule_eval_results.json'))
    args = parser.parse_args()
    if not args.input.is_file():
        raise SystemExit(f'Question file not found: {args.input}\n'
                         'Run python -m evaluation.prepare_rule_questions first.')
    rows = [json.loads(line) for line in args.input.read_text(encoding='utf-8').splitlines() if line.strip()]
    if len(rows) != 10:
        raise ValueError('Exactly 10 reviewed regulatory questions are required')
    required = {'id', 'query', 'response', 'context', 'expected_answer',
                'expected_paragraph_id', 'retrieved_paragraph_ids'}
    if any(not required <= row.keys() or any(not row[key] for key in required) for row in rows):
        raise ValueError('Each row needs nonempty id, query, response, context, expected_answer, expected_paragraph_id and retrieved_paragraph_ids')
    if any(not isinstance(row['retrieved_paragraph_ids'], list) for row in rows):
        raise ValueError('retrieved_paragraph_ids must be a list')
    if len({row['id'] for row in rows}) != 10:
        raise ValueError('Question IDs must be unique')
    s = settings()
    s.require('azure_openai_endpoint', 'azure_openai_api_key', 'azure_openai_chat_deployment')
    parsed = urlsplit(s.azure_openai_endpoint)
    if parsed.scheme != 'https' or not parsed.netloc:
        raise ValueError('AZURE_OPENAI_ENDPOINT must be HTTPS')
    from azure.ai.evaluation import GroundednessEvaluator, RelevanceEvaluator
    config = {'azure_endpoint': f'https://{parsed.netloc}',
              'api_key': s.azure_openai_api_key,
              'azure_deployment': s.azure_openai_chat_deployment,
              'api_version': parse_qs(parsed.query).get('api-version', [s.azure_openai_api_version])[0]}
    groundedness = GroundednessEvaluator(model_config=config)
    relevance = RelevanceEvaluator(model_config=config)
    results = []
    for row in rows:
        print(f"Evaluating {row['id']}", flush=True)
        results.append({'id': row['id'],
            'expected_paragraph_id': row['expected_paragraph_id'],
            'expected_answer': row['expected_answer'],
            'generated_answer': row['response'],
            'expected_retrieved': row['expected_paragraph_id'] in row['retrieved_paragraph_ids'],
            'groundedness': groundedness(query=row['query'], response=row['response'], context=row['context']),
            'relevance': relevance(query=row['query'], response=row['response'], context=row['context'])})
    report = {'question_count': 10, 'retrieval_hits': sum(r['expected_retrieved'] for r in results),
              'judge_deployment': config['azure_deployment'], 'results': results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    print(f'Results saved to {args.output}')


if __name__ == '__main__':
    main()

