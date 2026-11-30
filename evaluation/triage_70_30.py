"""Prepare a 70/30 CFPB split and score the held-back triage set."""
import argparse
import asyncio
import csv
import json
import random
from pathlib import Path
from zipfile import ZipFile

from rules import REGULATION_MAPPING

PRODUCTS = tuple(REGULATION_MAPPING)
NARRATIVE_COLUMNS = ('Consumer complaint narrative', 'Complaint narrative')
DESCRIPTION_COLUMN = 'Complaint description'


def read_csv(path):
    if path.suffix.lower() == '.zip':
        with ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith('.csv')]
            if len(names) != 1:
                raise ValueError('Archive must contain exactly one CSV')
            import io
            with archive.open(names[0]) as raw, io.TextIOWrapper(raw, encoding='utf-8-sig', newline='') as stream:
                yield from csv.DictReader(stream)
    else:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            yield from csv.DictReader(stream)


def prepare(source, out_dir, seed):
    if not source.is_file():
        raise SystemExit(f'Archive file not found: {source}\nDownload a CFPB narratives archive and pass its actual CSV or ZIP path. path/to/archive.csv is only a placeholder.')
    # 34/33/33 product samples, 70 development and 30 held-back overall.
    quotas = dict(zip(PRODUCTS, (34, 33, 33)))
    sampled = {product: [] for product in PRODUCTS}
    counts = {product: 0 for product in PRODUCTS}
    seen = set()
    rng = random.Random(seed)
    rows = iter(read_csv(source))
    try:
        first_row = next(rows)
    except StopIteration:
        raise SystemExit(f'Archive has no complaint rows: {source}')
    narrative_column = next((column for column in NARRATIVE_COLUMNS if column in first_row), None)
    description_source = (first_row.get('Narrative source') or '').strip()
    if not narrative_column and DESCRIPTION_COLUMN not in first_row:
        raise SystemExit(
            f'Archive has no complaint text column: {source}\n'
            'Expected Consumer complaint narrative, Complaint narrative, or Complaint description.'
        )
    if not narrative_column:
        narrative_column = DESCRIPTION_COLUMN
        print(f'LIMITATION: using {DESCRIPTION_COLUMN} ({description_source or "source unspecified"}); '
              'this is a proxy classification check, not a real-narrative evaluation.')
    from itertools import chain
    for row in chain((first_row,), rows):
        product = (row.get('Product') or '').strip()
        narrative = (row.get(narrative_column) or '').strip()
        complaint_id = (row.get('Complaint ID') or '').strip()
        issue = (row.get('Issue') or '').strip()
        if product not in sampled or not narrative or not issue or not complaint_id or complaint_id in seen:
            continue
        if len(narrative) < 10 or len(narrative) > 16000:
            continue
        seen.add(complaint_id)
        counts[product] += 1
        record = {'complaint_id': complaint_id, 'narrative': narrative,
                  'expected_product': product, 'expected_issue': issue}
        group = sampled[product]
        if len(group) < quotas[product]:
            group.append(record)
        else:
            # Reservoir sampling avoids preferring early archive rows.
            index = rng.randrange(counts[product])
            if index < quotas[product]:
                group[index] = record
    if any(len(sampled[p]) != quotas[p] for p in PRODUCTS):
        raise ValueError('Source has too few usable complaint texts for the three required products')
    development, held_back = [], []
    for product in PRODUCTS:
        rng.shuffle(sampled[product])
        held_back.extend(sampled[product][:10])
        development.extend(sampled[product][10:])
    rng.shuffle(development)
    rng.shuffle(held_back)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, records in [('development_70.jsonl', development), ('held_back_30.jsonl', held_back)]:
        (out_dir / name).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records), encoding='utf-8')
    (out_dir / 'split_metadata.json').write_text(json.dumps({
        'source': str(source), 'seed': seed, 'development_count': 70,
        'held_back_count': 30, 'text_column': narrative_column,
        'narrative_source': description_source or ('CFPB archive' if narrative_column in NARRATIVE_COLUMNS
                                                  else 'Unknown description source'),
        'real_narrative_evaluation': narrative_column in NARRATIVE_COLUMNS and
                                     description_source != 'Derived from CFPB fields'}, indent=2), encoding='utf-8')
    print(f'Prepared 70 development and 30 held-back complaint texts in {out_dir}')


async def evaluate(held_back, output):
    if not held_back.is_file():
        raise SystemExit(f'Held-back file not found: {held_back}\nRun prepare successfully before score.')
    from agents.triage_agent import run
    from schemas.models import Complaint
    rows = [json.loads(line) for line in held_back.read_text(encoding='utf-8').splitlines() if line.strip()]
    if len(rows) != 30 or len({r['complaint_id'] for r in rows}) != 30:
        raise ValueError('Evaluation needs 30 unique held-back complaints')
    results = []
    for index, row in enumerate(rows, 1):
        complaint = Complaint(complaint_id=row['complaint_id'], complaint_description=row['narrative'])
        try:
            prediction = await run(complaint)
            status, product, issue = prediction.classification_status, prediction.product, prediction.issue
            diagnostics = {'classification_reason': prediction.classification_reason,
                           'risk': prediction.risk, 'risk_reason': prediction.risk_reason,
                           'risk_uncertain': prediction.risk_uncertain,
                           'risk_indicators': prediction.risk_indicators}
            error = None
        except Exception as exc:
            status, product, issue, error = 'Error', None, None, type(exc).__name__
            diagnostics = {}
        results.append({'complaint_id': row['complaint_id'],
            'expected_product': row['expected_product'], 'predicted_product': product,
            'expected_issue': row['expected_issue'], 'predicted_issue': issue,
            'classification_status': status,
            'product_correct': status == 'Classified' and product == row['expected_product'],
            'issue_correct': status == 'Classified' and issue == row['expected_issue'],
            'error_type': error, **diagnostics})
        print(f'{index}/30 {row["complaint_id"]}: {status}', flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({'count': 30,
        'product_correct': sum(r['product_correct'] for r in results),
        'issue_correct': sum(r['issue_correct'] for r in results),
        'review_count': sum(r['classification_status'] == 'Needs Specialist Review' for r in results),
        'error_count': sum(r['classification_status'] == 'Error' for r in results),
        'results': results}, indent=2), encoding='utf-8')
    print(f'Results saved to {output}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prep = commands.add_parser('prepare')
    prep.add_argument('source', type=Path)
    prep.add_argument('--out-dir', type=Path, default=Path('evaluation/data'))
    prep.add_argument('--seed', type=int, default=42)
    score = commands.add_parser('score')
    score.add_argument('held_back', type=Path)
    score.add_argument('--output', type=Path, default=Path('runtime/triage_eval_results.json'))
    args = parser.parse_args()
    if args.command == 'prepare':
        prepare(args.source, args.out_dir, args.seed)
    else:
        asyncio.run(evaluate(args.held_back, args.output))


if __name__ == '__main__':
    main()

