"""Load the supplied regulatory JSON directly; leave original files unchanged."""
import hashlib
import json
import re
from urllib.parse import urlparse
from utils.settings import settings
from rules import REGULATION_MAPPING


def load_regulations():
    result, seen = [], set()
    paths = [settings().path('regulations_path')]
    interpretations = settings().path('interpretations_path')
    if interpretations.exists():
        paths.append(interpretations)
    for path in paths:
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
        rows = raw if isinstance(raw, list) else raw.get('documents', [])
        if not rows:
            raise ValueError(f'No paragraph records in {path.name}')
        parent, number = None, None
        for row in rows:
            for field in ('regulation', 'section', 'paragraph_id', 'heading', 'content', 'applicable_products', 'source_url'):
                if not row.get(field):
                    raise ValueError(f'Missing {field} in {path.name}')
            paragraph_id = row['paragraph_id']
            # The supplied extraction drops ancestors in E(a)-(b), and merges
            # the first numbered paragraph into E(a)-(c) and Z(c) headings.
            # Recover those identifiers from their existing order and markers.
            # No new JSON file, splitting, or changes to regulatory text.
            if row.get('document_type', 'regulation') == 'regulation':
                marker = re.match(r'^\(([a-zA-Z0-9]+)\)', row['content'].strip())
                if not marker:
                    raise ValueError('Regulatory paragraph lacks a leading paragraph marker')
                token = marker.group(1)
                if row['section'] == '1005.11':
                    if token in ('a', 'b', 'c', 'd', 'e'):
                        parent, number = token, None
                        if token in ('a', 'b', 'c') and '(1)' in row['content']:
                            number = '1'
                            paragraph_id = f'1005.11({parent})(1)'
                    elif parent in ('a', 'b'):
                        if token.isdigit():
                            number = token
                            paragraph_id = f'1005.11({parent})({number})'
                        elif token in ('i', 'ii', 'iii', 'iv', 'v', 'vi', 'vii') and number:
                            paragraph_id = f'1005.11({parent})({number})({token})'
                        else:
                            raise ValueError('Unrecognized Regulation E paragraph structure')
                elif paragraph_id == '1026.13(c)' and '(1)' in row['content']:
                    paragraph_id = '1026.13(c)(1)'
            if not re.fullmatch(re.escape(row['section']) + r'(?:\([a-zA-Z0-9]+\))+', paragraph_id):
                raise ValueError('Invalid regulatory paragraph identifier')
            if urlparse(row['source_url']).hostname not in ('www.ecfr.gov', 'www.consumerfinance.gov', 'www.govinfo.gov'):
                raise ValueError('Regulatory source URL must be official')
            if row['regulation'] != {'1005.11': 'Regulation E', '1026.13': 'Regulation Z'}.get(row['section']):
                raise ValueError('Regulation/section mismatch')
            if not isinstance(row['applicable_products'], list) or not set(row['applicable_products']) <= set(REGULATION_MAPPING):
                raise ValueError('Invalid applicable_products')
            doc = {k: row[k] for k in ('regulation', 'section', 'heading', 'content', 'applicable_products', 'source_url')}
            doc.update(paragraph_id=paragraph_id, comment_id=row.get('comment_id'),
                document_type=row.get('document_type', 'regulation'), source_metadata=json.dumps(row, ensure_ascii=False))
            if doc['document_type'] not in ('regulation', 'official_interpretation'):
                raise ValueError('Unsupported document_type')
            if doc['document_type'] == 'official_interpretation' and not doc['comment_id']:
                raise ValueError('Official interpretation requires comment_id')
            key = '|'.join((doc['regulation'], doc['paragraph_id'], doc['comment_id'] or ''))
            doc['id'] = hashlib.sha256(key.encode()).hexdigest()
            if doc['id'] in seen:
                raise ValueError('Duplicate normalized regulatory reference')
            seen.add(doc['id'])
            result.append(doc)
    return result
