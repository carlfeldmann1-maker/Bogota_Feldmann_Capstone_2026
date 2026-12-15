"""Resume the two extraction tasks over the full LLM corpus with the original prompts."""
import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

import requests
from filelock import FileLock

import extract_name_entities_gpt as entities
import extract_required_places_gpt as places

ROOT = entities.ROOT
OUT = ROOT / 'outputs/full_corpus_extraction'
EMB = ROOT / 'outputs/semantic_embeddings'
PERSONAL_NOTEBOOK = 'GPT_API_request.ipynb'
MODE = {
    'places': (places.method.PROMPT, places.PARAMETERS, places.windows, places.method.align),
    'entities': (entities.PROMPT, entities.PARAMETERS, entities.windows, entities.align),
}

class UnconfirmedResponse(RuntimeError):
    """The gateway may have processed this request, but no response was saved."""


def latest(base):
    return ROOT / json.loads((base/'latest_run.json').read_text(encoding='utf8'))['folder']


def make_plan():
    manifests = entities.read(EMB/'document_manifest.csv')
    plain = json.loads((EMB/'unique_plain_texts.json').read_text(encoding='utf8'))
    assert len(manifests) == len({row['doc_id'] for row in manifests}) == 1440
    assert len({(r['model_or_source'],r['temperature'],r['reasoning'],r['perspective'],r['repetition']) for r in manifests}) == 1440
    prior_entities = latest(entities.BASE)
    prior_places = latest(places.BASE)
    done = {
        'entities': {r['doc_id'] for r in entities.read(prior_entities/'document_status.csv') if r['complete']=='True'},
        'places': {r['doc_id'] for r in entities.read(prior_places/'documents.csv')},
    }
    assert json.loads((prior_places/'summary.json').read_text())['complete']
    old_docs = {r['doc_id']: r for r in entities.read(prior_entities/'documents.csv')}
    tasks = {}
    chunks = []
    for kind in MODE:
        prompt, params, windows, align = MODE[kind]
        historical = defaultdict(list)
        if kind == 'entities':
            for r in entities.read(prior_entities/'chunks.csv'):
                historical[r['doc_id']].append(r)
        for row in manifests:
            doc = row['doc_id']
            if doc in done[kind]:
                continue
            text = plain[row['input_sha256']]
            assert entities.sha(text) == row['input_sha256']
            # For a partly completed historical document preserve its exact source
            # and resume its existing windows. New documents use the plain manifest.
            reused = {}
            if historical[doc]:
                orig = (ROOT/old_docs[doc]['input_text_path']).read_text(encoding='utf8')
                for item in historical[doc]:
                    cached = prior_entities/'responses'/(item['cache_key']+'.json')
                    if cached.exists():
                        lo, hi = int(item['start_char']), int(item['end_char'])
                        reused[lo,hi] = cached
                if reused:
                    assert entities.sha(orig) == old_docs[doc]['input_sha256']
                    text = orig
            for index,(lo,hi,chunk) in enumerate(windows(text)):
                key = entities.sha(json.dumps([kind,prompt,params,chunk],sort_keys=True))
                task = tasks.setdefault(key, {'kind':kind,'text':chunk})
                if (lo,hi) in reused:
                    task['previous'] = reused[lo,hi]
                if kind=='places':
                    cached=places.BASE/'response_cache'/(places.cache_key(chunk)+'.json')
                    if cached.exists():task['previous']=cached
                else:
                    legacy=entities.sha(json.dumps({'prompt':prompt,'parameters':params,'text':chunk},sort_keys=True))
                    cached=prior_entities/'responses'/(legacy+'.json')
                    if cached.exists():task['previous']=cached
                chunks.append({**row,'kind':kind,'chunk_index':index,'start':lo,'end':hi,
                               'extraction_text_sha256':entities.sha(text),'cache_key':key})
    return tasks,chunks


def cache_path(key):
    return OUT/'responses'/(key+'.json')


def validate(task, data):
    prompt, params, _, align = MODE[task['kind']]
    assert data['text_sha256']==entities.sha(task['text'])
    assert data['prompt_sha256']==entities.sha(prompt) and data['parameters']==params
    if set(data.get('finish_reasons',[])) & {'LENGTH','MAX_TOKENS','MAX_TOKEN','TOKEN_LIMIT'}:
        raise ValueError('Truncated response saved for inspection')
    content=data['content'] if 'content' in data else data['response_data']['content']
    return align(task['text'], content)


def get_cache(key, task):
    path = cache_path(key)
    if not path.exists():
        path = task.get('previous')
    return json.loads(path.read_text(encoding='utf8')) if path else None


def collect(tasks, workers, limit, resume_throttled, retry_unconfirmed, shared_credentials):
    creds=shared_credentials if shared_credentials is not None else entities.literals(PERSONAL_NOTEBOOK)
    account='collective' if shared_credentials is not None else 'personal'
    gateway='https://univie-api.academic-ai.at'
    assert creds.get('BASE_URL')==gateway
    assert all(creds.get(k) and not str(creds[k]).startswith('YOUR_') for k in ('CLIENT_ID','CLIENT_SECRET'))
    headers={'X-Client-ID':creds['CLIENT_ID'],'X-Client-Secret':creds['CLIENT_SECRET']}
    pending=[]
    for key,task in tasks.items():
        data=get_cache(key,task)
        if data is not None:
            validate(task,data)
        else:
            marker=OUT/'attempts'/(key+'.json')
            if marker.exists():
                previous=json.loads(marker.read_text())
                status=previous['status']
                retryable_throttle=resume_throttled and previous.get('http_status')==429
                retryable_unknown=retry_unconfirmed and status=='unknown'
                if status not in {'quota_denied','not_dispatched'} and not retryable_throttle and not retryable_unknown:
                    print(f'Holding unresolved request {key} ({status})',flush=True)
                    continue
            pending.append((key,task))
    if limit:pending=pending[:limit]
    print('New requests in this invocation:',len(pending),flush=True)

    def send(item):
        key,task=item
        prompt,params,_,_=MODE[task['kind']]
        marker=OUT/'attempts'/(key+'.json')
        previous=json.loads(marker.read_text()) if marker.exists() else None
        started={'status':'started','kind':task['kind'],'account':account}
        if previous:
            started['previous_attempt']=previous
        entities.save(marker,started)
        try:
            response=requests.post(gateway+'/api/v1/llm/chat',headers=headers,
                json={**params,'messages':[{'role':'user','content':prompt+json.dumps(task['text'],ensure_ascii=False)}]},
                timeout=(20,180),allow_redirects=False)
        except requests.RequestException as exc:
            status='not_dispatched' if '10013' in str(exc) or 'NameResolutionError' in str(exc) else 'unknown'
            entities.save(marker,{**started,'status':status,'error_type':type(exc).__name__})
            if status=='unknown':
                raise UnconfirmedResponse(key) from None
            raise RuntimeError(f'Gateway connection {status}') from None
        if response.status_code!=200:
            quota='cost limit' in response.text.casefold() or 'budget exhausted' in response.text.casefold()
            retry_after=response.headers.get('Retry-After','')
            entities.save(marker,{**started,'status':'quota_denied' if quota else 'http_error',
                                 'http_status':response.status_code,'retry_after':retry_after})
            raise RuntimeError(f'{account.capitalize()} university API cost limit reached' if quota else
                               f'Gateway returned HTTP {response.status_code}, Retry-After: {retry_after or "none"}')
        envelope=response.json()
        body=envelope['data']
        data={'text_sha256':entities.sha(task['text']),'prompt_sha256':entities.sha(prompt),'parameters':params,
              'content':body.get('content'),'usage':body.get('usage',{}),'finish_reasons':entities.finish_reasons(envelope),
              'account':account}
        entities.save(cache_path(key),data)
        validate(task,data)

    error=None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        items=iter(pending)
        active={pool.submit(send,i) for i in [next(items,None) for _ in range(workers)] if i}
        done_count=0
        consecutive_unconfirmed=0
        while active:
            finished,active=wait(active,return_when=FIRST_COMPLETED)
            for future in finished:
                try:
                    future.result()
                    done_count+=1
                    consecutive_unconfirmed=0
                except UnconfirmedResponse as exc:
                    consecutive_unconfirmed+=1
                    print(f'Holding unconfirmed response {exc}',flush=True)
                    if consecutive_unconfirmed>=workers:
                        error=RuntimeError('Several consecutive gateway responses were unconfirmed')
                except Exception as exc:
                    error=exc
            if done_count%20==0 or not active:
                print(f'Saved {done_count}/{len(pending)} new responses',flush=True)
            if error is None:
                for _ in finished:
                    item=next(items,None)
                    if item:active.add(pool.submit(send,item))
    if error:raise error


def export(tasks,chunks):
    aligned={}
    invalid={}
    for key,task in tasks.items():
        data=get_cache(key,task)
        if data is None:
            continue
        try:
            aligned[key]=validate(task,data)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            invalid[key]=type(exc).__name__
    coverage=defaultdict(list)
    mentions={}
    audit=[]
    for row in chunks:
        key=row['cache_key']
        doc_kind=(row['doc_id'],row['kind'])
        coverage[doc_kind].append(key in aligned)
        if key not in aligned:continue
        grounded,checks=aligned[key]
        for item in checks:
            if item['status'].startswith('not_grounded'):
                audit.append({**row,'raw_mention':item['raw_mention'],'status':item['status']})
        for item in grounded:
            lo,hi=row['start']+item['start_char'],row['start']+item['end_char']
            assert tasks[key]['text'][item['start_char']:item['end_char']]==item['raw_mention']
            mentions.setdefault((*doc_kind,lo,hi),{**row,'start':lo,'end':hi,
                'raw_mention':item['raw_mention'],'category':item.get('category',''),
                'name_key':entities.name_key(item['raw_mention']),
                'target_city_country':row['kind']=='places' and places.method.city_country(item['raw_mention'])})
    # Match the earlier exports' longest-span preference while retaining an
    # audit of overlapping predictions and conflicting labels.
    by_document=defaultdict(list)
    for (doc,kind,lo,hi),candidate in mentions.items():
        by_document[doc,kind].append(candidate)
    values=[]
    conflicts=[]
    for candidates in by_document.values():
        selected=[]
        for candidate in sorted(candidates,key=lambda r:(r['start']-r['end'],r['start'])):
            overlapping=next((r for r in selected if candidate['start']<r['end'] and candidate['end']>r['start']),None)
            if overlapping:
                conflicts.append({**candidate,'kept_start':overlapping['start'],'kept_end':overlapping['end']})
            else:
                selected.append(candidate)
        values.extend(sorted(selected,key=lambda r:r['start']))
    rows=[{'doc_id':d,'kind':k,'chunks':len(s),'completed_chunks':sum(s),'complete':all(s)} for (d,k),s in coverage.items()]
    entities.write(OUT/'document_status.csv',rows,list(rows[0]))
    entities.write(OUT/'extraction_windows.csv',chunks,list(chunks[0]))
    pending=[]
    for row in chunks:
        key=row['cache_key']
        if key in aligned:
            continue
        marker=OUT/'attempts'/(key+'.json')
        status=json.loads(marker.read_text())['status'] if marker.exists() else 'not_attempted'
        pending.append({**row,'request_status':'saved_output_needs_review' if key in invalid else status})
    entities.write(OUT/'pending_windows.csv',pending,[*chunks[0],'request_status'])
    if values:
        entities.write(OUT/'grounded_candidates.csv',values,list(values[0]))
    if audit:entities.write(OUT/'ungrounded_audit.csv',audit,list(audit[0]))
    if conflicts:entities.write(OUT/'overlap_audit.csv',conflicts,list(conflicts[0]))
    summary={k:{'target_documents':sum(r['kind']==k for r in rows),
                'complete_documents':sum(r['complete'] for r in rows if r['kind']==k),
                'new_requests_needed':sum(key not in aligned and key not in invalid for key,t in tasks.items() if t['kind']==k),
                'saved_responses_needing_review':sum(tasks[key]['kind']==k for key in invalid)}
             for k in MODE}
    entities.save(OUT/'summary.json',summary)
    print(json.dumps(summary),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--collect',action='store_true')
    parser.add_argument('--shared-credentials-stdin',action='store_true',
                        help='Read explicit collective university credentials from stdin instead of the personal notebook.')
    parser.add_argument('--limit',type=int,default=0)
    parser.add_argument('--workers',type=int,default=6)
    parser.add_argument('--resume-throttled',action='store_true',help='Retry previously rejected HTTP 429 requests.')
    parser.add_argument('--retry-unconfirmed',action='store_true',
                        help='Retry a network failure that may already have incurred a charge.')
    args=parser.parse_args()
    shared_credentials=None
    if args.shared_credentials_stdin:
        import sys
        if not args.collect:
            parser.error('--shared-credentials-stdin requires --collect')
        shared_credentials=json.load(sys.stdin)
        if set(shared_credentials)!={'BASE_URL','CLIENT_ID','CLIENT_SECRET'}:
            parser.error('Expected a university endpoint, client ID and client secret')
    for name in ('responses','attempts'):
        (OUT/name).mkdir(parents=True,exist_ok=True)
    with FileLock(str(OUT/'run.lock'),timeout=0):
        tasks,chunks=make_plan()
        try:
            if args.collect:collect(tasks,args.workers,args.limit,args.resume_throttled,args.retry_unconfirmed,shared_credentials)
        finally:
            export(tasks,chunks)


if __name__=='__main__':
    main()
