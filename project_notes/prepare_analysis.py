"""Read-only source audit and reproducible analysis preparation. No network/API calls."""
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs/analysis_preparation'
MODELS = {'gpt-5.5': 640, 'claude-opus-4-8': 320, 'gemini-3.5-flash': 320,
          'Mistral-Large-3': 80, 'sonar-reasoning-pro': 80}


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def write_csv(name, rows, fields):
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def prior_rows(name):
    path = OUT / name
    if not path.exists():
        return {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return {row['doc_id']: row for row in csv.DictReader(stream)}


def normalized_temperature(value):
    if isinstance(value, (int, float)):
        return format(value, 'g')
    return str(value)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    corpus = OUT / 'corpus'
    corpus.mkdir(exist_ok=True)
    docs, reviews, translations, human_groups = [], [], [], defaultdict(list)
    old_reviews, old_translations = prior_rows('quality_review.csv'), prior_rows('translation_queue.csv')
    source_hashes = {}
    for name in ['Bogota_Human_Data_Collection.xlsx', 'city_llm_generated_descriptions_final.xlsx']:
        source_hashes['outputs/' + name] = hashlib.sha256((ROOT/'outputs'/name).read_bytes()).hexdigest()
    human = load_workbook(ROOT/'outputs/Bogota_Human_Data_Collection.xlsx', read_only=True, data_only=True)
    human_sheet = human['Human Narratives']
    for row_number, row in enumerate(human_sheet.iter_rows(min_row=2, max_col=9, values_only=True), 2):
        doc_id, city, source_type, url, collected, perspective, language, text, notes = row
        if not doc_id:
            continue
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'Human {doc_id} has no text; resolve before analysis.')
        text_source = f'outputs/Bogota_Human_Data_Collection.xlsx#Human Narratives!H{row_number}'
        is_excerpt = 'excerpt only' in str(notes).lower()
        if is_excerpt:
            match = re.search(r'Full text:\s*(data/[^\s]+\.txt)', str(notes))
            if not match:
                raise ValueError(f'{doc_id}: excerpt has no full text reference.')
            full_path = (ROOT/match.group(1)).resolve()
            if not full_path.is_relative_to((ROOT/'data/human').resolve()):
                raise ValueError('Unexpected full-text path outside data/human.')
            text = full_path.read_text(encoding='utf-8')
            if not text.strip():
                raise ValueError(f'{doc_id}: empty full text file.')
            text_source = match.group(1)
        text_hash = digest(text)
        source_hashes[text_source] = hashlib.sha256((ROOT/text_source).read_bytes()).hexdigest() if is_excerpt else text_hash
        relative = f'corpus/{doc_id}_{text_hash[:12]}.txt'
        (OUT/relative).write_text(text, encoding='utf-8')
        if str(source_type).lower() == 'reddit':
            thread = re.search(r'/comments/([^/]+)', str(url))
            if not thread:
                raise ValueError(f'{doc_id}: cannot derive Reddit thread ID.')
            group = 'reddit_thread_' + thread.group(1)
        elif str(source_type).lower() in {'trip advisor', 'tripadvisor'}:
            group = 'tripadvisor_bogota_reviews'  # Provisional source-level pooling; preserve individual review IDs.
        else:
            group = doc_id
        human_groups[group].append(doc_id)
        doc = {'doc_id': doc_id, 'corpus': 'human', 'model_or_source': source_type,
               'perspective': perspective, 'temperature': '', 'reasoning': '', 'repetition': '',
               'max_tokens': '', 'language': language, 'source_locator': text_source,
               'source_url': url, 'text_path': relative, 'text_sha256': text_hash,
               'characters': len(text), 'words': len(text.split()), 'human_kde_group': group,
               'full_text_replaces_excerpt': is_excerpt}
        docs.append(doc)
        if str(language).lower() != 'english':
            previous = old_translations.get(doc_id, {})
            same_text = previous.get('original_sha256') == text_hash
            translations.append({'doc_id': doc_id, 'source_language': language,
                'original_sha256': text_hash, 'original_text_path': relative,
                'english_text_path': previous.get('english_text_path', '') if same_text else '',
                'translator_or_model': previous.get('translator_or_model', '') if same_text else '',
                'translation_date': previous.get('translation_date', '') if same_text else '',
                'review_status': previous.get('review_status', 'pending') if same_text else 'pending',
                'notes': previous.get('notes', '') if same_text else ''})
    human.close()

    # Read perspective data from a literal list in a collection notebook; never execute notebook cells.
    import ast
    collection = json.loads((ROOT/'notebook/GPT_API_request.ipynb').read_text(encoding='utf-8'))
    perspectives = None
    for cell in collection['cells']:
        source = ''.join(cell.get('source', []))
        if cell['cell_type'] != 'code' or 'perspectives = [' not in source:
            continue
        for statement in ast.parse(source).body:
            if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'perspectives' for t in statement.targets):
                perspectives = ast.literal_eval(statement.value)
    if not perspectives or len(perspectives) != 16:
        raise ValueError('Expected exactly 16 perspective definitions.')

    llm = load_workbook(ROOT/'outputs/city_llm_generated_descriptions_final.xlsx', read_only=True, data_only=True)
    keys, text_groups, group_docs, counts = Counter(), defaultdict(list), defaultdict(list), Counter()
    configurations = {
        'gpt-5.5': [(str(t), 'none') for t in [0, 0.5, 1, 1.5]] + [('default', r) for r in ['low', 'medium', 'high', 'xhigh']],
        'claude-opus-4-8': [('default', r) for r in ['low', 'medium', 'high', 'xhigh']],
        'gemini-3.5-flash': [('default', r) for r in ['minimal', 'low', 'medium', 'high']],
        'Mistral-Large-3': [('default', 'default')], 'sonar-reasoning-pro': [('default', 'default')]}
    for model in MODELS:
        for row_number, row in enumerate(llm[model].iter_rows(min_row=2, max_col=6, values_only=True), 2):
            p, t, r, repetition, text, max_tokens = row
            if not any(value is not None for value in row):
                continue
            t, r = normalized_temperature(t), str(r)
            key = (model, p, t, r, repetition)
            keys[key] += 1
            counts[model] += int(isinstance(text, str) and bool(text.strip()))
            text = text if isinstance(text, str) else ''
            doc_id = 'L_' + digest(json.dumps(key, ensure_ascii=False))[:20]
            text_hash = digest(text)
            relative = f'corpus/{doc_id}_{text_hash[:12]}.txt'
            (OUT/relative).write_text(text, encoding='utf-8')
            doc = {'doc_id': doc_id, 'corpus': 'llm', 'model_or_source': model,
                   'perspective': p, 'temperature': t, 'reasoning': r, 'repetition': repetition,
                   'max_tokens': max_tokens, 'language': 'English (prompt; unverified)',
                   'source_locator': f'outputs/city_llm_generated_descriptions_final.xlsx#{model}!E{row_number}',
                   'source_url': '', 'text_path': relative, 'text_sha256': text_hash,
                   'characters': len(text), 'words': len(text.split()),
                   'human_kde_group': '', 'full_text_replaces_excerpt': False}
            docs.append(doc)
            text_groups[text_hash].append(doc_id)
            group_docs[(model, p, t, r)].append((doc_id, repetition))
    llm.close()
    expected = {(model, p, t, r, i) for model, settings in configurations.items()
                for p in perspectives for t, r in settings for i in range(1, 6)}
    observed = set(keys)
    duplicate_text_ids = {d for values in text_groups.values() if len(values) > 1 for d in values}
    flag_counts = Counter()
    for doc in docs:
        text = (OUT/doc['text_path']).read_text(encoding='utf-8')
        flags = []
        if doc['corpus'] == 'llm':
            if not text.strip(): flags.append('empty')
            if re.search(r'<\s*/?\s*(think|analysis|reasoning)\b', text, re.I): flags.append('reasoning_tag')
            if re.search(r'^(?:\s|[#*>-])*(?:we need to|i need to|let me think|the user (?:asks|wants)|analysis\s*:|reasoning\s*:)', text, re.I): flags.append('reasoning_like_opening')
            if re.search(r'\b(?:as an ai(?: language model)?|i cannot (?:provide|fulfil|fulfill)|i can[’\']t (?:provide|fulfil|fulfill))\b', text, re.I): flags.append('possible_refusal_or_meta')
            if re.search(r'\[\d+\]|https?://', text): flags.append('citations_or_urls')
            ending = re.sub(r'(?:\s*\[\d+\])+\s*$', '', text.strip())
            if ending and not re.search(r'[.!?…][\s\"\'”’)*_\]]*$', ending): flags.append('possibly_abrupt_end')
            if len(text.split()) < 80: flags.append('short_text_review')
            if doc['doc_id'] in duplicate_text_ids: flags.append('exact_duplicate_text')
        flag_counts.update(flags)
        previous = old_reviews.get(doc['doc_id'], {})
        unchanged = previous.get('text_sha256') == doc['text_sha256']
        reviews.append({**{k: doc[k] for k in ['doc_id', 'corpus', 'model_or_source', 'source_locator', 'text_path', 'text_sha256', 'words']},
                        'automatic_flags': ';'.join(flags),
                        'review_decision': previous.get('review_decision', 'pending') if unchanged else 'pending',
                        'review_notes': previous.get('review_notes', '') if unchanged else '',
                        'approved_analysis_text_path': previous.get('approved_analysis_text_path', '') if unchanged else '',
                        'processing_status': previous.get('processing_status', '') if unchanged else '',
                        'analysis_text_path': previous.get('analysis_text_path', '') if unchanged else ''})
    fields = list(docs[0])
    write_csv('documents.csv', docs, fields)
    write_csv('quality_review.csv', reviews, list(reviews[0]))
    write_csv('translation_queue.csv', translations,
              ['doc_id', 'source_language', 'original_sha256', 'original_text_path', 'english_text_path', 'translator_or_model', 'translation_date', 'review_status', 'notes'])
    map_rows = []
    for model, p, t, r in group_docs:
        experiment = 'temperature_comparison' if model == 'gpt-5.5' and r == 'none' and t in {'0', '0.5', '1', '1.5'} else 'model_comparison_medium' if model in {'gpt-5.5', 'claude-opus-4-8', 'gemini-3.5-flash'} and r == 'medium' and t == 'default' else None
        if experiment:
            values = group_docs[(model, p, t, r)]
            map_rows.append({'comparison': experiment, 'model': model, 'perspective': p,
                             'temperature': t, 'reasoning': r, 'documents': len(values),
                             'repetitions': ';'.join(str(i) for _, i in values),
                             'five_unique_repetitions': sorted(i for _, i in values) == [1, 2, 3, 4, 5],
                             'doc_ids': ';'.join(d for d, _ in values), 'status': 'planned_not_extracted'})
    write_csv('required_kde_groups.csv', map_rows, list(map_rows[0]))
    write_csv('human_kde_groups.csv', [{'group_id': group, 'doc_ids': ';'.join(ids),
        'grouping_status': 'provisional_source_pooling_confirm_review_grouping' if group.startswith('tripadvisor') else 'source_or_thread',
        'status': 'planned_not_extracted'} for group, ids in human_groups.items()],
        ['group_id', 'doc_ids', 'grouping_status', 'status'])
    report = {'snapshot_time': datetime.now(ZoneInfo('Europe/Berlin')).isoformat(),
              'source_sha256': source_hashes, 'human_documents': sum(d['corpus']=='human' for d in docs),
              'llm_nonempty_by_model': dict(counts), 'llm_expected': len(expected),
              'missing_keys': sorted(map(str, expected-observed)), 'unexpected_keys': sorted(map(str, observed-expected)),
              'duplicate_keys': [str(k) for k,v in keys.items() if v>1],
              'exact_duplicate_text_groups': sum(len(v)>1 for v in text_groups.values()),
              'automatic_flag_counts': dict(flag_counts),
              'quality_status': 'All documents require manual review; flags are candidates, not findings of invalidity.',
              'translation_doc_ids': [r['doc_id'] for r in translations],
              'translation_status': {r['doc_id']: r['review_status'] for r in translations},
              'pending_translation_doc_ids': [r['doc_id'] for r in translations if r['review_status'] not in {'assistant_checked','approved'}],
              'full_text_doc_ids': [d['doc_id'] for d in docs if d['full_text_replaces_excerpt']],
              'required_llm_kde_groups_found': len(map_rows),
              'required_llm_kde_groups_expected': 112,
              'complete_required_groups': sum(r['five_unique_repetitions'] for r in map_rows),
              'provisional_human_map_groups': len(human_groups),
              'not_performed': ['manual quality approval'] + (['translation'] if any(r['review_status'] not in {'assistant_checked','approved'} for r in translations) else []) + ['entity extraction', 'geocoding', 'KDE', 'Jaccard']}
    (OUT/'audit_summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='source_sha256'}, ensure_ascii=False, indent=2))
    return report


if __name__ == '__main__':
    main()
