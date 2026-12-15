"""Checkpointed local place-candidate extraction for required KDE inputs.

Reads 560 required LLM descriptions plus all 14 human narratives. Does not
geocode, call generation APIs, edit source workbooks, or approve candidates.
"""
import argparse
from collections import Counter,defaultdict
from datetime import datetime
import hashlib
import html
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import runpy
import time
import unicodedata
import warnings
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
PREP=ROOT/'outputs/analysis_preparation'
BASE=ROOT/'outputs/required_place_extraction'
HELP=runpy.run_path(str(ROOT/'project_notes/gliner_place_extraction_method.py'))
read_csv=HELP['read_csv'];write_csv=HELP['write_csv'];sha=HELP['sha']
POLICY='required-kde-place-candidates-v1'
MENTION_FIELDS=['mention_id','doc_id','analysis_text_sha256','raw_mention','name_key','name_for_review',
    'label','score','start_char','end_char','exclude_city_country','source_context','context_start_char','input_text_path']


def now():return datetime.now(ZoneInfo('Europe/Berlin')).isoformat()
def json_save(path,data):
    temporary=path.with_suffix(path.suffix+'.tmp')
    with temporary.open('w',encoding='utf-8') as stream:
        stream.write(json.dumps(data,ensure_ascii=False,indent=2)+'\n');stream.flush();os.fsync(stream.fileno())
    temporary.replace(path)


def name_form(text):
    text=re.sub(r'\s+',' ',unicodedata.normalize('NFC',text)).strip()
    return re.sub(r'^(?:the|an|a)\s+','',text,flags=re.I)


def select_documents():
    documents=read_csv(PREP/'analysis_documents.csv')
    lookup={d['doc_id']:d for d in documents}
    reviews={r['doc_id']:r for r in read_csv(PREP/'quality_review.csv')}
    groups=read_csv(PREP/'required_kde_groups.csv')
    needed=set()
    for group in groups:
        identifiers=group['doc_ids'].split(';')
        if len(set(identifiers))!=5:raise ValueError('Each required LLM group must have five distinct documents.')
        repetitions=[]
        for identifier in identifiers:
            d=lookup[identifier]
            if any(d[key]!=group[other] for key,other in [('model_or_source','model'),('perspective','perspective'),('temperature','temperature'),('reasoning','reasoning')]):
                raise ValueError('KDE group metadata differs from the document manifest.')
            repetitions.append(int(d['repetition']))
        if sorted(repetitions)!=[1,2,3,4,5]:raise ValueError('Incomplete required group repetitions.')
        needed.update(identifiers)
    humans=[d['doc_id'] for d in documents if d['corpus']=='human']
    if len(groups)!=112 or len(needed)!=560 or len(humans)!=14:raise ValueError('Expected 112 groups, 560 LLM documents and 14 human documents.')
    selected=[]
    for d in documents:
        if d['doc_id'] not in needed and d['corpus']!='human':continue
        review=reviews.get(d['doc_id'],{})
        if review.get('review_decision')=='excluded':raise ValueError(f"{d['doc_id']} is excluded; resolve coverage before running extraction.")
        approved=review.get('approved_analysis_text_path','').strip()
        relative=approved or d['analysis_text_path'];path=(PREP/relative).resolve()
        if not path.is_relative_to(PREP.resolve()):raise ValueError('Analysis paths must stay inside the preparation folder.')
        text=path.read_text(encoding='utf-8')
        if not text.strip():raise ValueError('Empty analysis input.')
        if not approved and sha(text)!=d['analysis_text_sha256']:raise ValueError('Analysis input hash changed; refresh its provenance first.')
        if d['corpus']=='human' and d.get('analysis_language')!='English':raise ValueError('Human narratives must have English analysis versions.')
        selected.append({**d,'input_text_path':str(path.relative_to(ROOT)),'input_sha256':sha(text),
            'narrative_review_decision':review.get('review_decision','pending'),'text':text})
    return selected,groups,read_csv(PREP/'human_kde_groups.csv')


def open_run(batch_size=4):
    documents,groups,human_groups=select_documents()
    snapshot=json.loads((BASE/'latest_run.json').read_text(encoding='utf-8'))
    recorded=json.loads((ROOT/snapshot['folder']/'run_metadata.json').read_text(encoding='utf-8'))
    settings,notebook_hashes=recorded['settings'],recorded['tutor_notebook_sha256']
    lock=json.loads((ROOT/'project_notes/tutor_model_lock.json').read_text(encoding='utf-8'))
    if lock['model_id']!=settings['gliner_model']:raise ValueError('Tutor model lock mismatch.')
    dependencies={name:version(name) for name in ['gliner','torch','transformers','huggingface_hub','sentencepiece']}
    fingerprint=sha(json.dumps({'policy':POLICY,'inputs':[(d['doc_id'],d['input_sha256']) for d in documents],
        'settings':settings,'model_revision':lock['model_revision'],'encoder_revision':lock['encoder_revision'],
        'dependencies':dependencies,'window_tokens':128,'overlap_tokens':32,'batch_size':batch_size},sort_keys=True))
    folder=BASE/('run_'+fingerprint[:16]);folder.mkdir(parents=True,exist_ok=True)
    (folder/'checkpoints').mkdir(exist_ok=True)
    metadata={'created_or_resumed':now(),'fingerprint':fingerprint,'policy':POLICY,'settings':settings,
        'tutor_notebook_sha256':notebook_hashes,'model_lock':lock,'dependencies':dependencies,'batch_size':batch_size,
        'window_tokens':128,'overlap_tokens':32,'device':'cpu','document_count':len(documents),
        'required_llm_count':560,'human_count':14,'required_kde_groups':112,'human_grouping':'Provisional source/thread grouping; Tripadvisor pooling remains to confirm.',
        'api_requests_made':0,'geocoding_performed':False,'candidate_review_status':'pending',
        'source_hashes':{name:hashlib.sha256((PREP/name).read_bytes()).hexdigest() for name in ['analysis_documents.csv','quality_review.csv','required_kde_groups.csv','human_kde_groups.csv']},
        'limitations':['Tutor geographic labels and threshold are candidate extraction, not validated entity types or coordinates.',
            'Narrative-quality decisions are retained; mechanical trimming/translation do not imply factual approval.',
            'Name keys group spelling variants only; a name key is not a canonical place ID. Identical strings can name different referents.',
            'Alias suggestions from the small pilot are not automatically approved or applied to frequencies.',
            'Outside-city candidates remain until explicit coordinate/boundary validation.']}
    json_save(folder/'run_metadata.json',metadata)
    json_save(BASE/'latest_run.json',{'folder':str(folder.relative_to(ROOT)),'fingerprint':fingerprint})
    return folder,documents,groups,human_groups,metadata


def load_model(lock):
    os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
    os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY','1')
    ref=Path(lock['local_encoder_path']).parents[1]/'refs/main'
    if ref.read_text().strip()!=lock['encoder_revision']:raise ValueError('Cached encoder differs from pinned revision.')
    import torch
    from gliner import GLiNER
    from transformers import AutoTokenizer
    torch.set_num_threads(min(4,os.cpu_count() or 1));torch.manual_seed(0)
    model=GLiNER.from_pretrained(lock['local_snapshot_path'],max_length=512,local_files_only=True,map_location='cpu')
    model.to('cpu');model.eval()
    tokenizer=AutoTokenizer.from_pretrained(lock['local_snapshot_path'],local_files_only=True)
    return model,tokenizer


def document_result(folder,doc):
    path=folder/'checkpoints'/doc['doc_id']/'complete.json'
    if not path.exists():return None
    result=json.loads(path.read_text(encoding='utf-8'))
    if result['input_sha256']!=doc['input_sha256'] or result['doc_id']!=doc['doc_id']:raise ValueError('Checkpoint source hash mismatch.')
    return result


def infer_document(folder,doc,model,tokenizer,settings,batch_size):
    import torch
    directory=folder/'checkpoints'/doc['doc_id'];directory.mkdir(exist_ok=True)
    chunks=list(HELP['windows'](model,tokenizer,doc['text'],labels=settings['gliner_labels']))
    missing=[];window_results={}
    for index,chunk in enumerate(chunks):
        path=directory/f'window_{index:05d}.json'
        if path.exists():
            row=json.loads(path.read_text(encoding='utf-8'))
            if row['input_sha256']!=doc['input_sha256'] or row['start']!=chunk['start'] or row['end']!=chunk['end']:
                raise ValueError('Window checkpoint differs from input.')
            window_results[index]=row
        else:missing.append(index)
    for first in range(0,len(missing),batch_size):
        indices=missing[first:first+batch_size]
        texts=[chunks[index]['text'] for index in indices]
        with torch.inference_mode(),warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter('always')
            batch=model.inference(texts,settings['gliner_labels'],batch_size=len(texts),threshold=settings['gliner_threshold'])
        if len(batch)!=len(indices):raise ValueError('GLiNER returned an unexpected batch size.')
        if any('truncat' in str(w.message).lower() for w in captured):raise RuntimeError('A model window was truncated; stop and reduce window size.')
        for index,entities in zip(indices,batch):
            chunk=chunks[index]
            for e in entities:
                if chunk['text'][int(e['start']):int(e['end'])]!=e['text']:raise ValueError('Local entity offset mismatch.')
            row={'doc_id':doc['doc_id'],'input_sha256':doc['input_sha256'],'window_index':index,
                **{k:v for k,v in chunk.items() if k!='text'},'entities':entities}
            json_save(directory/f'window_{index:05d}.json',row);window_results[index]=row
        if len(chunks)>16 and (first==0 or first+batch_size>=len(missing) or (first//batch_size)%8==0):
            print(f"  {doc['doc_id']}: {len(window_results)}/{len(chunks)} windows checkpointed",flush=True)
    candidates=[]
    for index,row in sorted(window_results.items()):
        for entity in row['entities']:
            start=row['start']+int(entity['start']);end=row['start']+int(entity['end'])
            if doc['text'][start:end]!=entity['text']:raise ValueError('Document entity offset mismatch.')
            candidates.append({'doc_id':doc['doc_id'],'raw_mention':entity['text'],'label':entity['label'],
                'score':float(entity['score']),'start_char':start,'end_char':end,'window_index':index})
    reconciled,conflicts=HELP['reconcile'](candidates)
    result={'doc_id':doc['doc_id'],'input_sha256':doc['input_sha256'],'status':'complete','completed_at':now(),
        'window_count':len(chunks),'raw_window_predictions':len(candidates),'mentions':reconciled,'overlap_conflicts':conflicts}
    json_save(directory/'complete.json',result)
    return result


def alias_suggestions():
    return defaultdict(dict)


def export_outputs(folder,documents,groups,human_groups,metadata):
    by_id={d['doc_id']:d for d in documents};results={}
    for d in documents:
        result=document_result(folder,d)
        if result is not None:results[d['doc_id']]=result
    mentions=[];conflicts=[];window_rows=[]
    for identifier,result in results.items():
        doc=by_id[identifier]
        for candidate in result['mentions']:
            start,end=candidate['start_char'],candidate['end_char'];form=name_form(candidate['raw_mention'])
            context_start=max(0,start-140);context_end=min(len(doc['text']),end+140)
            mentions.append({'mention_id':'P_'+sha('|'.join([metadata['fingerprint'],identifier,str(start),str(end),candidate['label']]))[:24],
                'doc_id':identifier,'analysis_text_sha256':doc['input_sha256'],'raw_mention':candidate['raw_mention'],
                'name_key':'N_'+sha(form.casefold())[:20],'name_for_review':form,'label':candidate['label'],
                'score':candidate['score'],'start_char':start,'end_char':end,
                'exclude_city_country':HELP['city_country'](candidate['raw_mention']),
                'source_context':doc['text'][context_start:context_end],'context_start_char':context_start,
                'input_text_path':doc['input_text_path']})
        conflicts.extend(result['overlap_conflicts'])
        window_rows.append({'doc_id':identifier,'input_sha256':doc['input_sha256'],'window_count':result['window_count'],
            'raw_window_predictions':result['raw_window_predictions'],'reconciled_mentions':len(result['mentions']),
            'overlap_conflicts':len(result['overlap_conflicts']),'status':'complete'})
    write_csv(folder/'place_mentions.csv',mentions,MENTION_FIELDS)
    write_csv(folder/'document_progress.csv',window_rows,['doc_id','input_sha256','window_count','raw_window_predictions','reconciled_mentions','overlap_conflicts','status'])
    write_csv(folder/'overlap_conflicts.csv',conflicts,['doc_id','raw_mention','label','score','start_char','end_char','window_index'])
    count=Counter((r['doc_id'],r['name_key']) for r in mentions)
    per_doc=[{'doc_id':identifier,'name_key':key,'mention_count':value} for (identifier,key),value in sorted(count.items())]
    write_csv(folder/'mention_counts_per_document.csv',per_doc,['doc_id','name_key','mention_count'])
    buckets=defaultdict(list)
    for mention in mentions:buckets[mention['name_key']].append(mention)
    aliases=alias_suggestions();register_path=folder/'place_register.csv'
    previous={r['name_key']:r for r in read_csv(register_path)} if register_path.exists() else {}
    register=[]
    for key,values in sorted(buckets.items(),key=lambda item:(-len(item[1]),item[0])):
        forms=Counter(r['name_for_review'] for r in values);form=forms.most_common(1)[0][0]
        suggestions=aliases.get(form.casefold(),{})
        ambiguous=len(suggestions)>1 or form.casefold() in {'museo nacional','monserrate','calle 72','el dorado'}
        excluded=all(r['exclude_city_country'] for r in values)
        old=previous.get(key,{})
        selected_examples=[]
        for row in values:
            if not any(e['doc_id']==row['doc_id'] and e['label']==row['label'] for e in selected_examples):selected_examples.append(row)
            if len(selected_examples)==3:break
        generic=form.casefold() in {'city','airport','historic center','neighborhood','station','museum','park','downtown','city center'}
        register.append({'name_key':key,'name_for_review':form,'mentions_total':len(values),
            'document_count':len({r['doc_id'] for r in values}),
            'llm_mentions':sum(by_id[r['doc_id']]['corpus']=='llm' for r in values),
            'human_mentions':sum(by_id[r['doc_id']]['corpus']=='human' for r in values),
            'raw_spellings':json.dumps(dict(Counter(r['raw_mention'] for r in values)),ensure_ascii=False),
            'labels':json.dumps(dict(Counter(r['label'] for r in values)),ensure_ascii=False),
            'exclude_city_country':excluded,'needs_context_split':ambiguous,
            'review_hint':'selected_city_or_country' if excluded else 'context_disambiguation_required' if ambiguous else 'generic_descriptor_check' if generic else 'unreviewed_candidate',
            'pilot_alias_suggestions':json.dumps(suggestions,ensure_ascii=False),
            'review_decision':old.get('review_decision','exclude_target' if excluded else 'pending'),
            'canonical_entity_id':old.get('canonical_entity_id',''),'canonical_name':old.get('canonical_name',''),
            'feature_type':old.get('feature_type',''),'review_notes':old.get('review_notes',''),
            'example_mention_ids':';'.join(r['mention_id'] for r in selected_examples),
            'example_doc_ids':';'.join(r['doc_id'] for r in selected_examples),
            'example_contexts':json.dumps([r['source_context'] for r in selected_examples],ensure_ascii=False)})
    register_fields=['name_key','name_for_review','mentions_total','document_count','llm_mentions','human_mentions','raw_spellings','labels',
        'exclude_city_country','needs_context_split','review_hint','pilot_alias_suggestions','review_decision','canonical_entity_id',
        'canonical_name','feature_type','review_notes','example_mention_ids','example_doc_ids','example_contexts']
    write_csv(register_path,register,register_fields)
    overrides=folder/'occurrence_overrides.csv'
    if not overrides.exists():write_csv(overrides,[],['mention_id','canonical_entity_id','canonical_name','review_decision','review_notes'])
    group_definitions=[]
    for i,g in enumerate(groups,1):group_definitions.append({'group_id':f'LLM_{i:03d}','corpus':'llm',
        **{k:g[k] for k in ['comparison','model','perspective','temperature','reasoning']},'doc_ids':g['doc_ids'],
        'grouping_status':'required_model_config_perspective_five_repetitions'})
    for g in human_groups:group_definitions.append({'group_id':g['group_id'],'corpus':'human','comparison':'human_source_or_thread',
        'model':'','perspective':'','temperature':'','reasoning':'','doc_ids':g['doc_ids'],'grouping_status':g['grouping_status']})
    by_doc_groups=defaultdict(list);coverage=[]
    for group in group_definitions:
        identifiers=group['doc_ids'].split(';');complete=sum(i in results for i in identifiers)
        coverage.append({**group,'expected_documents':len(identifiers),'completed_documents':complete,
            'extraction_complete':complete==len(identifiers),'geocoded':False})
        for identifier in identifiers:by_doc_groups[identifier].append(group['group_id'])
    weighted=Counter((group,r['name_key'],r['exclude_city_country']) for r in mentions for group in by_doc_groups[r['doc_id']])
    group_counts=[{'group_id':g,'name_key':k,'mention_count':value,'exclude_city_country':excluded,
        'status':'raw_candidate_frequency_not_final_kde_weight'} for (g,k,excluded),value in sorted(weighted.items())]
    write_csv(folder/'kde_group_candidate_counts.csv',group_counts,['group_id','name_key','mention_count','exclude_city_country','status'])
    write_csv(folder/'kde_group_coverage.csv',coverage,list(coverage[0]))
    manifest=[{**{k:v for k,v in d.items() if k!='text'},'extraction_status':'complete' if d['doc_id'] in results else 'pending'} for d in documents]
    write_csv(folder/'documents.csv',manifest,list(manifest[0]))
    summary={'updated_at':now(),'fingerprint':metadata['fingerprint'],'status':'complete' if len(results)==len(documents) else 'partial',
        'documents_completed':len(results),'documents_expected':len(documents),
        'llm_completed':sum(by_id[i]['corpus']=='llm' for i in results),'human_completed':sum(by_id[i]['corpus']=='human' for i in results),
        'window_count':sum(r['window_count'] for r in results.values()),'mention_count':len(mentions),
        'target_city_country_mentions':sum(r['exclude_city_country'] for r in mentions),
        'name_register_rows':len(register),'non_target_name_rows':sum(not r['exclude_city_country'] for r in register),
        'context_split_flagged_names':sum(r['needs_context_split'] for r in register),
        'required_llm_groups_complete':sum(g['corpus']=='llm' and g['extraction_complete'] for g in coverage),
        'provisional_human_groups':len(human_groups),'api_requests_made':0,'geocoding_performed':False,
        'normalization_approval':'pending; suggestions and spelling-group keys are not canonical place assignments'}
    json_save(folder/'summary.json',summary)
    (folder/'place_register.html').write_text(register_html(register,summary),encoding='utf-8')
    return summary


def register_html(register,summary=None):
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><title>Place candidate register</title><style>'+HELP['CSS']+
        'table{table-layout:fixed}td{overflow-wrap:anywhere;line-height:1.45}th:nth-child(1){width:18%}th:nth-child(2){width:9%}th:nth-child(3){width:15%}th:nth-child(4){width:18%}th:nth-child(5){width:40%}input,select{padding:10px;font:inherit;margin:6px;background:white;color:#172b3a;border:1px solid #8ca4b4}small{color:#425b6b}</style>',
        '<h1>Shared place-candidate register</h1><p>Review names and source contexts here. Record decisions in place_register.csv. Name keys group spellings, not real-world identities; pilot alias suggestions are unapproved. No coordinates or final KDE weights have been assigned.</p>',
        '<p><input id="search" placeholder="Search a name, label or context" style="width:65%"><label><input type="checkbox" id="targets"> Show selected city/country names</label></p><p id="total"></p>',
        '<table><thead><tr><th>Candidate name / key</th><th>Frequency</th><th>Labels / hints</th><th>Pilot alias suggestions</th><th>Example contexts</th></tr></thead><tbody>']
    if summary:
        parts.insert(2,'<p><strong>Saved snapshot: '+str(summary['documents_completed'])+' / '+str(summary['documents_expected'])+' documents complete ('+html.escape(summary['status'])+').</strong> Refresh exports to view later checkpoints. All candidates still require review.</p>')
    for row in register:
        contexts=json.loads(row['example_contexts']);examples=''.join('<p>'+html.escape(text)+'</p>' for text in contexts)
        search=' '.join([row['name_for_review'],row['labels'],*contexts]).casefold()
        parts.append('<tr data-target="'+str(row['exclude_city_country']).lower()+'" data-search="'+html.escape(search,quote=True)+'"><td><strong>'+html.escape(row['name_for_review'])+'</strong><br><small>'+row['name_key']+'</small><p>Decision: '+html.escape(row['review_decision'])+'</p><p>'+html.escape(row['canonical_name'])+'</p></td><td>'+str(row['mentions_total'])+' mentions<br>'+str(row['document_count'])+' texts</td><td>'+html.escape(row['labels'])+'<p>'+html.escape(row['review_hint'])+'</p></td><td>'+html.escape(row['pilot_alias_suggestions'])+'</td><td>'+examples+'</td></tr>')
    parts.append('</tbody></table><script>const rows=[...document.querySelectorAll("tbody tr")];function filter(){const q=document.getElementById("search").value.toLowerCase(),targets=document.getElementById("targets").checked;let n=0;for(const r of rows){const show=(targets||r.dataset.target!=="true")&&r.dataset.search.includes(q);r.hidden=!show;if(show)n++;}document.getElementById("total").textContent=n+" candidate names shown";}document.getElementById("search").addEventListener("input",filter);document.getElementById("targets").addEventListener("change",filter);filter();</script></html>')
    return ''.join(parts)


def _run(batch_size=4,max_new_documents=None,export_only=False):
    if max_new_documents is not None and (type(max_new_documents) is not int or max_new_documents<0):
        raise ValueError("max_new_documents must be a nonnegative integer or None.")
    if type(batch_size)is not int or batch_size<1:raise ValueError('batch_size must be a positive integer.')
    folder,documents,groups,human_groups,metadata=open_run(batch_size)
    pending=[d for d in documents if document_result(folder,d) is None]
    print('Run:',folder,flush=True);print('Completed:',len(documents)-len(pending),'/',len(documents),flush=True)
    started=time.perf_counter();completed=len(documents)-len(pending)
    if max_new_documents is not None:pending=pending[:max_new_documents]
    if pending and not export_only:
        model,tokenizer=load_model(metadata['model_lock'])
        for doc in pending:
            result=infer_document(folder,doc,model,tokenizer,metadata['settings'],batch_size)
            completed+=1
            progress={'updated_at':now(),'completed_documents':completed,'total_documents':len(documents),
                'last_doc_id':doc['doc_id'],'elapsed_seconds_this_session':round(time.perf_counter()-started,1)}
            json_save(folder/'progress.json',progress)
            print(f"[{completed}/{len(documents)}] {doc['doc_id']} | {result['window_count']} windows | {len(result['mentions'])} mentions | {progress['elapsed_seconds_this_session']} seconds",flush=True)
    summary=export_outputs(folder,documents,groups,human_groups,metadata)
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
    return {'folder':folder,'summary':summary,'metadata':metadata}


def run(batch_size=4,max_new_documents=None,export_only=False):
    from filelock import FileLock, Timeout
    BASE.mkdir(parents=True,exist_ok=True)
    try:
        with FileLock(str(BASE/'.extraction.lock'),timeout=0):
            return _run(batch_size,max_new_documents,export_only)
    except Timeout as error:
        raise RuntimeError('Another extraction/export is active. Wait for it to finish before resuming.') from error


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--batch-size',type=int,default=4)
    parser.add_argument('--max-new-documents',type=int);parser.add_argument('--export-only',action='store_true')
    args=parser.parse_args();run(args.batch_size,args.max_new_documents,args.export_only)
