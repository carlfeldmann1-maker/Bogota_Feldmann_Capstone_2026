"""Apply the user's tail-trimming rule and optionally regenerate ONLY five short inputs.

Original workbooks and input snapshots are never edited. No collection notebook is executed.
"""
import argparse
import ast
import csv
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'outputs/analysis_preparation'
CITATION = re.compile(r'\[\d+(?:\s*[,\-]\s*\d+)*\]')
NEW_LIMIT = 3500


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def read_csv(name):
    with (OUT/name).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def write_csv(name, rows):
    path=OUT/name
    temp=path.with_suffix('.tmp')
    with temp.open('w', encoding='utf-8-sig', newline='') as stream:
        writer=csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)
    try:
        temp.replace(path)
    except PermissionError:
        # Some Windows/OneDrive viewers deny replacement while allowing writes.
        # The full result remains staged in .tmp if the destination is also locked.
        with path.open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
            writer.writeheader();writer.writerows(rows)


def trim_tail(text):
    """Keep the last . ? ! or , outside citation markers, plus attached numeric citations."""
    masked=CITATION.sub(lambda m:'_'*len(m.group()),text)
    positions=[m.start() for m in re.finditer(r'[.?!,]',masked)]
    if not positions:
        return text, 'no_delimiter_requires_review'
    end=positions[-1]+1
    # Preserve citation markers immediately following the retained punctuation.
    while True:
        citation=re.match(r'\s*\[\d+(?:\s*[,\-]\s*\d+)*\]',text[end:])
        if not citation:break
        end+=citation.end()
    result=text[:end].rstrip()
    return result, 'trimmed_per_user_rule' if result!=text.rstrip() else 'unchanged'


def literals(notebook):
    """Read only selected literal assignments; never execute credentials or notebook code."""
    nb=json.loads((ROOT/'notebook'/notebook).read_text(encoding='utf-8'))
    values={}
    for cell in nb['cells']:
        if cell['cell_type']!='code':continue
        source=''.join(cell['source'])
        if not any(term in source for term in ['BASE_URL =','CLIENT_ID','CLIENT_SECRET','prompt_template =']):continue
        try:tree=ast.parse(source)
        except SyntaxError:continue
        for node in tree.body:
            if not isinstance(node,ast.Assign):continue
            try:value=ast.literal_eval(node.value)
            except (ValueError,TypeError):continue
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in {'BASE_URL','prompt_template','city_name'}:
                    values[target.id]=value
                if isinstance(target,ast.Subscript) and isinstance(target.value,ast.Attribute) and isinstance(target.value.value,ast.Name) and target.value.value.id=='os' and target.value.attr=='environ':
                    try:key=ast.literal_eval(target.slice)
                    except (ValueError,TypeError):continue
                    if key in {'CLIENT_ID','CLIENT_SECRET'}:values[key]=value
    for key in ['CLIENT_ID','CLIENT_SECRET']:
        if key not in values:values[key]=os.environ.get(key,'')
    return values


def append_event(path, event):
    with path.open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(event,ensure_ascii=False)+'\n')
        stream.flush();os.fsync(stream.fileno())


def finish_reasons(value):
    if isinstance(value,dict):
        return [str(v).upper() for k,v in value.items() if k in {'finishReason','finish_reason','stopReason','stop_reason'}] + [r for v in value.values() if isinstance(v,(dict,list)) for r in finish_reasons(v)]
    if isinstance(value,list):return [r for v in value for r in finish_reasons(v)]
    return []


def main(regenerate=False):
    docs=read_csv('documents.csv');reviews=read_csv('quality_review.csv')
    doc_lookup={d['doc_id']:d for d in docs}
    translation_lookup={r['doc_id']:r for r in read_csv('translation_queue.csv')}
    short=[r for r in reviews if r['corpus']=='llm' and 'short_text_review' in r['automatic_flags'].split(';')]
    if len(short)!=5:
        raise ValueError('Expected the five previously identified short responses; inspect the changed queue before paid work.')
    (OUT/'analysis_texts').mkdir(exist_ok=True)
    events_path=OUT/'short_regeneration_events.jsonl'
    history=[]
    if events_path.exists():history=[json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    successful={(e['doc_id'],e['original_sha256']):e for e in history if e.get('status')=='received'}
    attempted={(e['doc_id'],e['original_sha256']) for e in history if e.get('status') in {'request_started','http_error','request_error','received','invalid_response'}}
    request_count=0
    if regenerate:
        import requests
        for review in short:
            doc=doc_lookup[review['doc_id']];key=(doc['doc_id'],doc['text_sha256'])
            if key in successful:continue
            if key in attempted:
                print('Skipping unresolved previous attempt:',doc['doc_id'],'(inspect event log before retrying).')
                continue
            notebook='GPT_API_request.ipynb' if doc['model_or_source']=='gpt-5.5' else 'Claude_API_request.ipynb'
            config=literals(notebook)
            if not all(config.get(k) and not str(config[k]).startswith('YOUR_') for k in ['BASE_URL','prompt_template','city_name','CLIENT_ID','CLIENT_SECRET']):
                raise ValueError('Missing notebook credentials or prompt configuration; no credential values are displayed.')
            if config['BASE_URL']!='https://univie-api.academic-ai.at':
                raise ValueError('Unexpected API destination; inspect configuration before using credentials.')
            payload={'model':doc['model_or_source'],
                     'messages':[{'role':'user','content':config['prompt_template'].format(perspective=doc['perspective'],city_name=config['city_name'])}],
                     'reasoningEffort':doc['reasoning'],'maxTokens':NEW_LIMIT}
            if doc['temperature']!='default':payload['temperature']=float(doc['temperature'])
            event={'doc_id':doc['doc_id'],'original_sha256':doc['text_sha256'],
                   'original_source_locator':doc['source_locator'],'original_max_tokens':doc['max_tokens'],
                   'payload':payload,'date':datetime.now(ZoneInfo('Europe/Berlin')).isoformat()}
            # Journal before dispatch so ambiguous timeouts never cause automatic duplicate charges.
            append_event(events_path,{**event,'status':'request_started'})
            request_count+=1
            print('Regenerating',doc['doc_id'],doc['model_or_source'],doc['reasoning'],'maxTokens',NEW_LIMIT,flush=True)
            try:
                response=requests.post(config['BASE_URL']+'/api/v1/llm/chat',
                    headers={'X-Client-ID':config['CLIENT_ID'],'X-Client-Secret':config['CLIENT_SECRET'],'Content-Type':'application/json'},
                    json=payload,timeout=180)
            except requests.RequestException as error:
                append_event(events_path,{**event,'status':'request_error','error_type':type(error).__name__})
                print('Request failed:',type(error).__name__,'No automatic retry.',flush=True)
                continue
            if response.status_code!=200:
                append_event(events_path,{**event,'status':'http_error','http_status':response.status_code})
                print('HTTP',response.status_code,'No automatic retry.',flush=True)
                continue
            try:
                envelope=response.json();data=envelope['data'];text=data.get('content')
                valid=isinstance(text,str) and bool(text.strip())
            except (ValueError,KeyError,TypeError,AttributeError):
                append_event(events_path,{**event,'status':'invalid_response'})
                continue
            saved={**event,'status':'received' if valid else 'invalid_response','response_data':data,'finish_reasons':finish_reasons(envelope)}
            append_event(events_path,saved)
            if valid:successful[key]=saved

    # Preserve a copy of manual decisions before applying processing metadata.
    backup=OUT/'quality_review_before_tail_processing.csv'
    if not backup.exists():backup.write_bytes((OUT/'quality_review.csv').read_bytes())
    processing=[];analysis_docs=[]
    short_ids={r['doc_id'] for r in short}
    for review in reviews:
        doc=doc_lookup[review['doc_id']];original=(OUT/doc['text_path']).read_text(encoding='utf-8')
        if sha(original)!=doc['text_sha256']:raise ValueError('Input snapshot hash changed.')
        chosen=original;status='unchanged';method='original';limit=doc['max_tokens'];regenerated=False
        analysis_language=doc['language']
        translation=translation_lookup.get(doc['doc_id'])
        if doc['corpus']=='human' and translation and translation.get('english_text_path') and translation.get('review_status') in {'assistant_checked','approved'}:
            if translation['original_sha256']!=doc['text_sha256']:
                raise ValueError('Translation is stale relative to the source text.')
            chosen=(OUT/translation['english_text_path']).read_text(encoding='utf-8')
            status='translated_to_english_assistant_checked';method='separate_english_translation';analysis_language='English'
        event=successful.get((doc['doc_id'],doc['text_sha256']))
        if doc['doc_id'] in short_ids:
            if event:
                chosen=event['response_data']['content'];limit=event['payload']['maxTokens'];regenerated=True
                # Raw regenerated response remains in the append-only event checkpoint.
                status='regenerated_pending_quality_review';method='regenerated_same_experimental_setting'
                if event['finish_reasons'] and any(r in {'MAX_TOKENS','LENGTH','MAX_OUTPUT_TOKENS'} for r in event['finish_reasons']):
                    chosen,_=trim_tail(chosen);status='regenerated_and_tail_trimmed_pending_review'
                elif not re.search(r'[.!?…][\s\"\'”’)*_\]]*$',re.sub(r'(?:\s*\[\d+\])+\s*$','',chosen.strip())):
                    chosen,_=trim_tail(chosen);status='regenerated_and_tail_trimmed_pending_review'
            else:
                status='awaiting_short_regeneration';method='original_pending_replacement'
        elif review['corpus']=='llm' and 'possibly_abrupt_end' in review['automatic_flags'].split(';'):
            chosen,status=trim_tail(original);method='keep_through_last_punctuation_per_user'
        output_path=doc['text_path']
        if chosen!=original or regenerated:
            output_path=f"analysis_texts/{doc['doc_id']}_{sha(chosen)[:12]}.txt"
            (OUT/output_path).write_text(chosen,encoding='utf-8')
        review['processing_status']=status
        review['analysis_text_path']=output_path
        # Preserve manual quality decisions and notes; processing is not semantic approval.
        removed=original[len(chosen):] if method=='keep_through_last_punctuation_per_user' else ''
        processing.append({'doc_id':doc['doc_id'],'source_sha256':doc['text_sha256'],
            'analysis_sha256':sha(chosen),'analysis_text_path':output_path,'method':method,'status':status,
            'source_words':len(original.split()),'analysis_words':len(chosen.split()),
            'removed_tail':removed,'analysis_max_tokens':limit,'regenerated':regenerated})
        analysis_docs.append({**doc,'analysis_text_path':output_path,'analysis_text_sha256':sha(chosen),
            'analysis_words':len(chosen.split()),'analysis_max_tokens':limit,'processing_status':status,'analysis_language':analysis_language})
    write_csv('text_processing_log.csv',processing)
    write_csv('analysis_documents.csv',analysis_docs)
    # Preserve decisions saved while regeneration requests were running.
    latest_reviews={r['doc_id']:r for r in read_csv('quality_review.csv')}
    for review in reviews:
        latest=latest_reviews.get(review['doc_id'],{})
        if latest.get('text_sha256')==review['text_sha256']:
            for key in ['review_decision','review_notes','approved_analysis_text_path']:
                review[key]=latest.get(key,review[key])
    review_output='quality_review.csv'
    try:
        write_csv(review_output,reviews)
    except PermissionError:
        review_output='quality_review_processed.csv'
        write_csv(review_output,reviews)
        print('Original review queue is locked; updated copy saved as',review_output,flush=True)
    from collections import Counter
    final_history=[json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines() if line.strip()] if events_path.exists() else []
    result={'date':datetime.now(ZoneInfo('Europe/Berlin')).isoformat(),
            'processing_counts':dict(Counter(r['status'] for r in processing)),
            'new_request_count':request_count,'regenerated_short_count':sum(r['regenerated'] for r in processing),
            'total_recorded_regeneration_requests':sum(e.get('status')=='request_started' for e in final_history),
            'review_output':review_output,
            'original_workbooks_modified':False,'citations':'retained; citation markers excluded from delimiter detection',
            'rule':'Retain through last . ? ! or , and attached numeric citations; no semantic edits.',
            'manual_quality_approval':'unchanged; processing does not approve meaning or factual accuracy'}
    (OUT/'processing_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--regenerate-short',action='store_true')
    main(parser.parse_args().regenerate_short)
