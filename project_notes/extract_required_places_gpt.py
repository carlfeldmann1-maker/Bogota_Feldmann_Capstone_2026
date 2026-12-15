"""Checkpointed GPT geographic extraction for 560 mandatory LLM + 14 human texts.

Separate candidate layer. Never writes workbooks, reviewed names or geocoding.
Default command rebuilds saved results only; --collect enables bounded requests.
"""
import argparse
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
import hashlib
import html
import json
import os
from pathlib import Path
import re
import threading
import time
from filelock import FileLock
import requests
import extract_required_places as original
import gpt_place_extraction_method as method

ROOT=method.ROOT
BASE=ROOT/'outputs/gpt_required_place_extraction'
POLICY='mandatory-gpt-places-windowed-v1'
PARAMETERS=method.PARAMETERS.copy()
MAX_CHARS=6500
OVERLAP=250
EVENT_LOCK=threading.Lock()

def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    with tmp.open('w',encoding='utf-8') as f:
        f.write(json.dumps(data,ensure_ascii=False,indent=2)+'\n');f.flush();os.fsync(f.fileno())
    tmp.replace(path)

def windows(text):
    start=0
    while start<len(text):
        end=min(start+MAX_CHARS,len(text))
        if end<len(text):
            candidates=[m.end() for m in re.finditer(r'(?:\n\s*\n|[.!?][\"”\u2019\u0027)]*\s+)',text[start:end]) if m.end()>MAX_CHARS*0.65]
            if candidates:end=start+candidates[-1]
            else:
                split=text.rfind(' ',start+int(MAX_CHARS*0.65),end)
                if split>start:end=split+1
        yield start,end,text[start:end]
        if end==len(text):break
        following=max(start+1,end-OVERLAP)
        # Begin overlaps at a whitespace boundary; source positions remain exact.
        while following<end and not text[following-1].isspace():following+=1
        start=following

def cache_key(text):return method.helper.sha(json.dumps({'parameters':PARAMETERS,'prompt':method.PROMPT,'text':text},sort_keys=True))

def open_run():
    docs,groups,human_groups=original.select_documents()
    inputs=[(d['doc_id'],d['input_sha256']) for d in docs]
    fingerprint=method.helper.sha(json.dumps({'policy':POLICY,'parameters':PARAMETERS,'prompt':method.PROMPT,
        'inputs':inputs,'max_chars':MAX_CHARS,'overlap':OVERLAP},sort_keys=True))
    folder=BASE/('run_'+fingerprint[:16]);folder.mkdir(parents=True,exist_ok=True)
    chunks=[];unique={}
    for d in docs:
        for i,(start,end,text) in enumerate(windows(d['text'])):
            key=cache_key(text);unique.setdefault(key,text)
            chunks.append({'doc_id':d['doc_id'],'chunk_index':i,'start_char':start,'end_char':end,'cache_key':key,'chunk_sha256':method.helper.sha(text)})
    original.write_csv(folder/'documents.csv',[{k:v for k,v in d.items() if k!='text'} for d in docs],[k for k in docs[0] if k!='text'])
    original.write_csv(folder/'chunks.csv',chunks,list(chunks[0]))
    metadata={'policy':POLICY,'fingerprint':fingerprint,'parameters':PARAMETERS,'prompt':method.PROMPT,
        'prompt_sha256':method.helper.sha(method.PROMPT),'max_chars':MAX_CHARS,'overlap_chars':OVERLAP,
        'documents':len(docs),'llm_documents':560,'human_documents':14,'required_llm_groups':112,
        'chunks':len(chunks),'unique_payloads':len(unique),'input_hashes':dict(inputs),
        'source_hashes':{name:hashlib.sha256((original.PREP/name).read_bytes()).hexdigest() for name in ['analysis_documents.csv','quality_review.csv','required_kde_groups.csv','human_kde_groups.csv']},
        'limitations':['GPT outputs are candidates, not approved names, coordinates or an independent accuracy assessment.',
            'Long inputs use overlapping contiguous windows; local occurrence indices are restored to document offsets.',
            'Exact duplicate payloads reuse a response; each source document and repetition retains its own frequencies.',
            'Original GLiNER, reviewed normalization and geocoding outputs remain unchanged.',
            'Texts are sent to the university gateway; prompt asks only for places, not non-geographic semantic entities.',
            'No automatic paid retries; interrupted or rejected responses remain recorded for review.']}
    save(folder/'run_metadata.json',metadata);save(BASE/'latest_run.json',{'folder':str(folder.relative_to(ROOT)),'fingerprint':fingerprint})
    (BASE/'response_cache').mkdir(exist_ok=True)
    return folder,docs,groups,human_groups,chunks,unique,metadata

def event(folder,data):
    with EVENT_LOCK:method.append_event(folder/'request_events.jsonl',{'date':method.now(),**data})

def collect(folder,unique,docs,groups,human_groups,chunks,metadata,workers):
    config=method.literals('GPT_API_request.ipynb')
    assert config.get('BASE_URL')=='https://univie-api.academic-ai.at'
    if not all(config.get(k) and not str(config[k]).startswith('YOUR_') for k in ['CLIENT_ID','CLIENT_SECRET']):raise RuntimeError('Gateway credentials missing; no values displayed.')
    history={}
    journal=folder/'request_events.jsonl'
    if journal.exists():
        for line in journal.read_text(encoding='utf-8').splitlines():
            e=json.loads(line);history[e['cache_key']]=e
    pending=[]
    for key,text in unique.items():
        if (BASE/'response_cache'/(key+'.json')).exists():continue
        if key in history and history[key]['status']!='not_dispatched_socket_permission':
            raise RuntimeError('Previous unfinished attempt requires inspection: '+key)
        pending.append((key,text))
    stop=threading.Event();completed=0
    def request(item):
        key,text=item
        if stop.is_set():return None
        event(folder,{'cache_key':key,'status':'request_started','text_sha256':method.sha(text)})
        payload={**PARAMETERS,'messages':[{'role':'user','content':method.PROMPT+json.dumps(text,ensure_ascii=False)}]}
        try:
            response=requests.post(config['BASE_URL']+'/api/v1/llm/chat',headers={'X-Client-ID':config['CLIENT_ID'],
                'X-Client-Secret':config['CLIENT_SECRET'],'Content-Type':'application/json'},json=payload,timeout=180)
        except requests.RequestException as exc:
            status='not_dispatched_socket_permission' if '10013' in str(exc) else 'request_error_no_retry'
            event(folder,{'cache_key':key,'status':status,'error_type':type(exc).__name__});stop.set();raise RuntimeError(status) from None
        if response.status_code!=200:
            event(folder,{'cache_key':key,'status':'http_error_no_retry','http_status':response.status_code});stop.set()
            raise RuntimeError('HTTP '+str(response.status_code))
        try:data=response.json();body=data.get('data',{});reasons=method.finish_reasons(data)
        except (ValueError,AttributeError):
            event(folder,{'cache_key':key,'status':'invalid_envelope_no_retry'});stop.set();raise RuntimeError('Invalid gateway envelope') from None
        cached={'cache_key':key,'text_sha256':method.sha(text),'parameters':PARAMETERS,'prompt_sha256':method.sha(method.PROMPT),
            'response_data':body,'finish_reasons':reasons,'source':'mandatory_corpus_request','received_at':method.now()}
        save(BASE/'response_cache'/(key+'.json'),cached)
        event(folder,{'cache_key':key,'status':'response_saved','finish_reasons':reasons})
        try:
            if any(x in {'LENGTH','MAX_TOKENS','MAX_TOKEN','TOKEN_LIMIT'} for x in reasons):raise ValueError('Token limit reached')
            method.align(text,body['content'])
        except (ValueError,KeyError,TypeError,AttributeError):
            event(folder,{'cache_key':key,'status':'output_needs_review_no_retry'});stop.set();raise RuntimeError('Saved output needs inspection') from None
        return key
    error=None;iterator=iter(pending)
    print('Unique payloads',len(unique),'cached',len(unique)-len(pending),'new requests planned',len(pending),'workers',workers,flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        active={pool.submit(request,item) for item in [next(iterator,None) for _ in range(workers)] if item is not None}
        while active:
            done,active=wait(active,return_when=FIRST_COMPLETED)
            for future in done:
                try:
                    if future.result():completed+=1
                except Exception as exc:error=str(exc);stop.set()
            if completed and (completed%10==0 or error):
                print('Saved new requests',completed,'/',len(pending),'error',error,flush=True)
                export(folder,docs,groups,human_groups,chunks,unique,metadata,quiet=True)
            if not stop.is_set():
                for _ in done:
                    item=next(iterator,None)
                    if item is not None:active.add(pool.submit(request,item))
    if error:raise RuntimeError(error+'; stopped new requests, checkpoints preserved')

def export(folder,docs,groups,human_groups,chunks,unique,metadata,quiet=False):
    cached={};failures={};usage=Counter();new_usage=Counter();origins=Counter()
    for key,text in unique.items():
        path=BASE/'response_cache'/(key+'.json')
        if not path.exists():continue
        data=json.loads(path.read_text(encoding='utf-8'));origins[data['source']]+=1
        if data['cache_key']!=key or data['text_sha256']!=method.sha(text) or data['parameters']!=PARAMETERS:raise ValueError('Cache provenance mismatch')
        token_usage=data['response_data'].get('usage',{})
        for name in ['promptTokens','completionTokens','totalTokens']:
            usage[name]+=token_usage.get(name,0)
            if data['source']=='mandatory_corpus_request':new_usage[name]+=token_usage.get(name,0)
        try:
            if any(r in {'LENGTH','MAX_TOKENS','MAX_TOKEN','TOKEN_LIMIT'} for r in data['finish_reasons']):raise ValueError('token_limit')
            cached[key]=method.align(text,data['response_data']['content'])
        except (ValueError,KeyError,TypeError,AttributeError) as exc:failures[key]=type(exc).__name__
    doc_chunks=defaultdict(list)
    for c in chunks:doc_chunks[c['doc_id']].append(c)
    doc_status=[];mentions=[];alignment=[];overlap=[]
    for d in docs:
        window_rows=doc_chunks[d['doc_id']];ready=all(c['cache_key'] in cached for c in window_rows)
        doc_status.append({'doc_id':d['doc_id'],'corpus':d['corpus'],'chunks':len(window_rows),
            'completed_chunks':sum(c['cache_key'] in cached for c in window_rows),'complete':ready})
        if not ready:continue
        candidates={}
        for c in window_rows:
            grounded,audit=cached[c['cache_key']]
            for r in audit:
                alignment.append({'doc_id':d['doc_id'],'chunk_index':c['chunk_index'],'cache_key':c['cache_key'],**r})
            for r in grounded:
                start=c['start_char']+r['start_char'];end=c['start_char']+r['end_char']
                candidates.setdefault((start,end),{'start_char':start,'end_char':end,'raw_mention':r['raw_mention'],'chunk_index':c['chunk_index'],'cache_key':c['cache_key']})
        selected=[]
        for r in sorted(candidates.values(),key=lambda r:(-(r['end_char']-r['start_char']),r['start_char'])):
            conflict=next((a for a in selected if r['start_char']<a['end_char'] and r['end_char']>a['start_char']),None)
            if conflict:
                overlap.append({'doc_id':d['doc_id'],**r,'kept_start_char':conflict['start_char'],'kept_end_char':conflict['end_char']});continue
            selected.append(r)
        for r in sorted(selected,key=lambda r:(r['start_char'],r['end_char'])):
            start,end=r['start_char'],r['end_char'];assert d['text'][start:end]==r['raw_mention']
            form=original.name_form(r['raw_mention']);key=method.sha(json.dumps([d['doc_id'],d['input_sha256'],start,end]))[:20]
            mentions.append({'mention_id':'GPT_'+key,'doc_id':d['doc_id'],'analysis_text_sha256':d['input_sha256'],
                'raw_mention':r['raw_mention'],'name_for_review':form,'name_key':original.HELP['city_country'](form) and '__selected_city_country__' or form.casefold(),
                'start_char':start,'end_char':end,'exclude_city_country':method.city_country(r['raw_mention']),
                'source_context':d['text'][max(0,start-160):min(len(d['text']),end+160)],'input_text_path':d['input_text_path'],
                'chunk_index':r['chunk_index'],'response_cache_key':r['cache_key'],'review_status':'candidate_pending_review'})
    fields=['mention_id','doc_id','analysis_text_sha256','raw_mention','name_for_review','name_key','start_char','end_char','exclude_city_country','source_context','input_text_path','chunk_index','response_cache_key','review_status']
    original.write_csv(folder/'mentions.csv',mentions,fields)
    original.write_csv(folder/'document_status.csv',doc_status,list(doc_status[0]))
    if alignment:original.write_csv(folder/'alignment_audit.csv',alignment,list(alignment[0]))
    original.write_csv(folder/'overlap_conflicts.csv',overlap,['doc_id','start_char','end_char','raw_mention','chunk_index','cache_key','kept_start_char','kept_end_char'])
    counts=Counter((r['doc_id'],r['name_for_review'],r['exclude_city_country']) for r in mentions)
    original.write_csv(folder/'counts_per_document.csv',[{'doc_id':doc,'name_for_review':name,'exclude_city_country':exclude,'mention_count':n} for (doc,name,exclude),n in sorted(counts.items())],['doc_id','name_for_review','exclude_city_country','mention_count'])
    membership={d:'LLM_'+str(i+1).zfill(3) for i,g in enumerate(groups) for d in g['doc_ids'].split(';')}
    membership.update({d:g['group_id'] for g in human_groups for d in g['doc_ids'].split(';')})
    groupcounts=Counter((membership[r['doc_id']],r['name_for_review'],r['exclude_city_country']) for r in mentions)
    original.write_csv(folder/'candidate_counts_per_kde_group.csv',[{'group_id':group,'name_for_review':name,'exclude_city_country':exclude,'mention_count':n} for (group,name,exclude),n in sorted(groupcounts.items())],['group_id','name_for_review','exclude_city_country','mention_count'])
    # Transfer evidence only, never automatically approve new candidate identities.
    old=original.read_csv(ROOT/'outputs/place_normalization/review_v1/reviewed_mentions.csv');by_span=defaultdict(list)
    for r in old:by_span[(r['doc_id'],r['analysis_text_sha256'],int(r['start_char']),int(r['end_char']))].append(r)
    cross=[]
    for m in mentions:
        for r in by_span.get((m['doc_id'],m['analysis_text_sha256'],m['start_char'],m['end_char']),[]):
            cross.append({'gpt_mention_id':m['mention_id'],'existing_mention_id':r['mention_id'],'existing_decision':r['decision'],
                'existing_canonical_entity_id':r['canonical_entity_id'],'existing_canonical_name':r['canonical_name']})
    original.write_csv(folder/'existing_review_crosswalk.csv',cross,['gpt_mention_id','existing_mention_id','existing_decision','existing_canonical_entity_id','existing_canonical_name'])
    summary={'updated_at':method.now(),'complete':all(r['complete'] for r in doc_status),'total_documents':574,
        'completed_documents':sum(r['complete'] for r in doc_status),'completed_llm_documents':sum(r['complete'] for r in doc_status if r['corpus']=='llm'),
        'completed_human_documents':sum(r['complete'] for r in doc_status if r['corpus']=='human'),'total_chunks':len(chunks),
        'unique_payloads':len(unique),'saved_unique_responses':sum(origins.values()),'valid_unique_responses':len(cached),
        'origins':dict(origins),'output_failures':failures,'candidate_mentions':len(mentions),
        'selected_city_country_mentions':sum(r['exclude_city_country'] for r in mentions),'overlap_conflicts':len(overlap),
        'alignment_statuses':dict(Counter(r['status'] for r in alignment)),'total_cached_usage':dict(usage),'new_request_usage':dict(new_usage),
        'candidate_review_status':'pending','geocoding_performed':False,'production_spatial_inputs_replaced':False}
    save(folder/'summary.json',summary)
    render(folder,doc_status,mentions,summary)
    if not quiet:print(json.dumps(summary,ensure_ascii=True),flush=True)
    return summary

def render(folder,status,mentions,summary):
    counts=Counter(m['name_for_review'] for m in mentions if not m['exclude_city_country']);examples={}
    for m in mentions:examples.setdefault(m['name_for_review'],m['source_context'])
    rows=['<!doctype html><meta charset="utf-8"><title>Mandatory GPT place extraction</title><style>'+method.CSS+'</style>',
        '<h1>GPT-5.5 required-corpus geographic extraction</h1><p>560 mandatory LLM descriptions and 14 human narratives. Candidates only: original reviewed normalization and geocoding remain separate. Full processed/translated texts were sent to the university gateway. Long texts use overlapping windows; exact source offsets and repeated mentions are preserved.</p>',
        '<pre>'+html.escape(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre>',
        '<p><a href="mentions.csv">Exact mentions</a> | <a href="counts_per_document.csv">Document counts</a> | <a href="candidate_counts_per_kde_group.csv">Candidate group counts</a> | <a href="existing_review_crosswalk.csv">Existing review evidence</a> | <a href="alignment_audit.csv">Grounding audit</a></p>',
        '<h2>Most frequent candidate names</h2><table><tr><th>Name</th><th>Mentions</th><th>Example source context</th></tr>']
    for name,n in counts.most_common(300):rows.append('<tr><td>'+html.escape(name)+'</td><td>'+str(n)+'</td><td><details><summary>Read context</summary>'+html.escape(examples[name])+'</details></td></tr>')
    rows.append('</table><h2>All source documents</h2><table><tr><th>Document</th><th>Corpus</th><th>Completed chunks</th><th>Complete?</th></tr>')
    for d in status:rows.append('<tr>'+''.join('<td>'+html.escape(str(d[k]))+'</td>' for k in ['doc_id','corpus'])+'<td>'+str(d['completed_chunks'])+' / '+str(d['chunks'])+'</td><td>'+str(d['complete'])+'</td></tr>')
    (folder/'place_register.html').write_text(''.join(rows)+'</table>',encoding='utf-8')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--collect',action='store_true');parser.add_argument('--workers',type=int,default=3);args=parser.parse_args()
    if not 1<=args.workers<=3:raise ValueError('Use one to three workers')
    BASE.mkdir(parents=True,exist_ok=True)
    with FileLock(str(BASE/'collection.lock'),timeout=0):
        folder,docs,groups,human_groups,chunks,unique,metadata=open_run()
        initial=export(folder,docs,groups,human_groups,chunks,unique,metadata)
        if args.collect and initial['output_failures']:
            raise RuntimeError('Saved incomplete outputs need inspection before further collection')
        try:
            if args.collect:collect(folder,unique,docs,groups,human_groups,chunks,metadata,args.workers)
        finally:export(folder,docs,groups,human_groups,chunks,unique,metadata)

if __name__=='__main__':main()
