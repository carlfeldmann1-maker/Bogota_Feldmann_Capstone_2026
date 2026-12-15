"""Integrate reviewed geographic identities with GPT candidates without altering v1."""
from collections import Counter,defaultdict
import hashlib
import html
import json
from pathlib import Path
import re
import normalize_required_places as old
import extract_required_places_gpt as extraction

ROOT=old.ROOT
OUT=ROOT/'outputs/place_normalization/gpt_integration_v1'
PLAN=ROOT/'project_notes/gpt_place_normalization_plan.json'
CONTEXT_REVIEW=ROOT/'project_notes/lourdes_salitre_context_review.json'

def clean_span(row,text):
    start,end=int(row['start_char']),int(row['end_char'])
    while start<end and text[start].isspace():start+=1
    while end>start and text[end-1].isspace():end-=1
    article=re.match(r'(?:the|an|a)\s+',text[start:end],re.I)
    if article:start+=article.end()
    return start,end

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    source=ROOT/json.loads((extraction.BASE/'latest_run.json').read_text(encoding='utf-8'))['folder']
    documents=old.read(source/'documents.csv');docs={d['doc_id']:d for d in documents}
    texts={d['doc_id']:(ROOT/d['input_text_path']).read_text(encoding='utf-8') for d in documents}
    for d in documents:assert old.digest(texts[d['doc_id']].encode())==d['input_sha256']
    gpt=old.read(source/'mentions.csv');reviewed=old.read(old.OUT/'reviewed_mentions.csv')
    approved=[r for r in reviewed if r['decision']=='approve']
    canonical=old.read(old.OUT/'canonical_places.csv');registry={r['canonical_entity_id']:r for r in canonical}
    by_canonical=defaultdict(list)
    for r in canonical:by_canonical[old.norm(r['canonical_name'])].append(r)
    def existing(result):
        if result['decision']!='approve':return result
        if result['canonical_entity_id'] in registry:return result
        choices=by_canonical[old.norm(result['canonical_name'])]
        exact=[r for r in choices if r['feature_type']==result['feature_type']]
        if len(exact)==1 or len(choices)==1:
            r=(exact or choices)[0];return {**result,**{k:r[k] for k in ['canonical_entity_id','canonical_name','feature_type']}}
        return result
    inventory=old.read(old.OUT/'original_review_files/place_register.csv')
    frozen=json.loads(old.PLAN.read_text(encoding='utf-8'))
    assert old.digest((old.OUT/'original_review_files/place_register.csv').read_bytes())==frozen['input_register_sha256']
    inventory_lookup={old.norm(r['name_for_review']):(i,r) for i,r in enumerate(inventory)}
    aliases={}
    for group in frozen['alias_groups']:
        for i in group['indices']:aliases[old.norm(inventory[i]['name_for_review'])]=(group['canonical_name'],group['feature_type'])
    curated=json.loads(PLAN.read_text(encoding='utf-8')) if PLAN.exists() else {'name_rules':{}}
    context_reviews={r['mention_id']:r for r in json.loads(CONTEXT_REVIEW.read_text(encoding='utf-8'))['decisions']} if CONTEXT_REVIEW.exists() else {}
    if set(context_reviews)-{m['mention_id'] for m in gpt}:raise ValueError('Unknown context-reviewed occurrence')
    by_span=defaultdict(list);accepted_by_doc=defaultdict(list)
    for r in reviewed:by_span[(r['doc_id'],*clean_span(r,texts[r['doc_id']]))].append(r)
    for r in approved:accepted_by_doc[r['doc_id']].append(r)
    support=defaultdict(list);audit=[];new_accept=[]
    for m in gpt:
        text=texts[m['doc_id']];start,end=int(m['start_char']),int(m['end_char']);assert text[start:end]==m['raw_mention']
        matched=by_span.get((m['doc_id'],*clean_span(m,text)),[])
        direct=[r for r in matched if r['decision'] in {'approve','reject','exclude_target','uncertain'}]
        bases={(r['decision'],r['canonical_entity_id'],r['canonical_name'],r['feature_type']) for r in direct}
        overlaps=[r for r in accepted_by_doc[m['doc_id']] if start<int(r['end_char']) and end>int(r['start_char'])]
        rule_key=old.norm(m['name_for_review']);basis='';matched_ids=[]
        if m['mention_id'] in context_reviews:
            edit=context_reviews[m['mention_id']]
            if edit['analysis_text_sha256']!=m['analysis_text_sha256'] or edit['start_char']!=start or edit['end_char']!=end:
                raise ValueError('Stale occurrence context review: '+m['mention_id'])
            if not direct or any(r['decision']!='uncertain' for r in direct) or overlaps:
                raise ValueError('Context follow-up may resolve earlier uncertainty only, without overwriting accepted/rejected evidence.')
            if text[edit['paragraph_start_char']:edit['paragraph_end_char']]!=edit['reviewed_paragraph']:
                raise ValueError('Reviewed paragraph changed: '+m['mention_id'])
            judgment=old.accept(edit['canonical_name'],edit['feature_type'],edit['reason'])
            basis='context_review_resolved_prior_uncertainty';matched_ids=[r['mention_id'] for r in direct]
        elif len(bases)==1:
            r=direct[0];judgment={k:r[k] for k in ['decision','canonical_entity_id','canonical_name','feature_type','review_reason']}
            judgment['review_reason']='Preserved same-text/spans existing review. '+judgment['review_reason']
            basis='preserved_existing_occurrence_review';matched_ids=[r['mention_id'] for r in direct]
            if judgment['decision']=='approve':
                for r in direct:
                    if r['decision']=='approve':support[r['mention_id']].append(m['mention_id'])
        elif overlaps:
            # Reconcile changed boundaries/compound aliases without double counting
            # or discarding the previous explicit accepted occurrence inventory.
            ids=sorted({r['canonical_entity_id'] for r in overlaps})
            judgment={'decision':'covered_by_existing','canonical_entity_id':ids[0] if len(ids)==1 else '',
                'canonical_name':registry[ids[0]]['canonical_name'] if len(ids)==1 else '',
                'feature_type':registry[ids[0]]['feature_type'] if len(ids)==1 else '',
                'review_reason':'Changed boundary or compound overlaps previously approved source occurrence(s); retain those original spans/counts and do not add this parent again.'}
            matched_ids=[r['mention_id'] for r in overlaps];basis='preserved_existing_overlap_spans'
            for r in overlaps:support[r['mention_id']].append(m['mention_id'])
        elif direct:
            judgment=old.unresolved('Conflicting earlier occurrence-level decisions; no automatic selection.');basis='existing_decision_conflict'
        elif (start>0 and text[start-1].isalpha() and m['raw_mention'][0].isalpha()) or (end<len(text) and text[end].isalpha() and m['raw_mention'][-1].isalpha()):
            judgment=old.result('reject',reason='Extracted substring lies inside a longer word/demonym, not a separately named geographic occurrence.');basis='source_token_boundary_check'
        elif rule_key in curated['name_rules']:
            rule=curated['name_rules'][rule_key];basis='assistant_reviewed_gpt_name_rule'
            if rule['decision']=='alias':
                r=registry[rule['canonical_entity_id']];judgment={**old.accept(r['canonical_name'],r['feature_type'],rule['reason']),'canonical_entity_id':r['canonical_entity_id']}
            else:judgment=old.result(rule['decision'],rule.get('canonical_name',''),rule.get('feature_type',''),rule['reason'])
        elif rule_key in inventory_lookup:
            i,row=inventory_lookup[rule_key];judgment=old.classify(row,i,text,start,end,frozen,aliases);basis='reused_context_sensitive_normalization_rules'
        elif rule_key in aliases:
            name,kind=aliases[rule_key];judgment=old.accept(name,kind,'Reused explicitly curated spelling/translation alias.');basis='existing_curated_alias'
        elif rule_key in by_canonical and len(by_canonical[rule_key])==1:
            r=by_canonical[rule_key][0];judgment=old.accept(r['canonical_name'],r['feature_type'],'Exact existing canonical name; identity normalization only, geographic eligibility remains separate.');basis='exact_existing_canonical_name'
        else:
            # Safely reuse explicit context rules, but do not let the old
            # inventory's default rejection reject an unfamiliar named place.
            judgment=old.classify({'name_for_review':m['name_for_review']},-1,text,start,end,frozen,aliases)
            if judgment['review_reason'].startswith('Generic/unnamed feature'):
                judgment=old.unresolved('New GPT form requires contextual name review; no guessed alias or canonical identity.');basis='new_name_pending_review'
            else:basis='reused_explicit_context_rule'
        judgment=existing(judgment)
        row={**m,**judgment,'extraction_review_status':m['review_status'],
            'review_status':'normalization_'+judgment['decision'],'review_basis':basis,'existing_mention_ids':';'.join(matched_ids)}
        audit.append(row)
        if row['decision']=='approve' and not any(r['decision']=='approve' for r in direct):
            assert not overlaps
            new_accept.append(row)
    # Do not silently overwrite later edits to this integration layer.
    manual_path=OUT/'manual_gpt_decisions.csv'
    if not manual_path.exists():old.write(manual_path,[],['mention_id','analysis_text_sha256','decision','canonical_entity_id','canonical_name','feature_type','review_notes'])
    manual={r['mention_id']:r for r in old.read(manual_path) if r['decision'].strip()}
    if set(manual)-{r['mention_id'] for r in audit}:raise ValueError('Unknown GPT manual mention IDs')
    for row in audit:
        if row['mention_id'] not in manual:continue
        edit=manual[row['mention_id']]
        if edit['analysis_text_sha256']!=row['analysis_text_sha256']:raise ValueError('Stale manual GPT decision: '+row['mention_id'])
        if row['review_basis'].startswith('preserved_existing'):raise ValueError('Edit the prior review deliberately rather than silently overriding a preserved accepted/reviewed span.')
        if edit['decision'] not in {'approve','reject','uncertain','exclude_target'}:raise ValueError('Invalid manual GPT decision')
        decision=old.result(edit['decision'],edit['canonical_name'],edit['feature_type'],edit['review_notes'])
        if edit['canonical_entity_id']:
            if edit['canonical_entity_id'] not in registry:raise ValueError('Unknown existing manual canonical ID')
            r=registry[edit['canonical_entity_id']];decision.update({k:r[k] for k in ['canonical_entity_id','canonical_name','feature_type']})
        row.update(existing(decision),review_basis='preserved_manual_gpt_decision')
        row['review_status']='normalization_'+row['decision']
    # Construct the union from every existing accepted occurrence plus only new,
    # disjoint approved spans. Existing identities and occurrence IDs stay intact.
    combined=[]
    fields=['mention_id','doc_id','analysis_text_sha256','raw_mention','start_char','end_char','canonical_entity_id','canonical_name','feature_type',
        'source_context','input_text_path','review_reason','review_basis','integration_origin','gpt_support_mention_ids']
    for r in approved:
        combined.append({**{k:r.get(k,'') for k in fields},'integration_origin':'preserved_existing_approved','gpt_support_mention_ids':';'.join(support[r['mention_id']])})
    for r in audit:
        if r['decision']=='approve' and not r['review_basis'].startswith('preserved_existing'):
            combined.append({**{k:r.get(k,'') for k in fields},'integration_origin':'new_gpt_approved','gpt_support_mention_ids':r['mention_id']})
    active=defaultdict(list)
    for r in combined:active[r['doc_id']].append((int(r['start_char']),int(r['end_char']),r['mention_id']))
    for doc,spans in active.items():
        spans.sort()
        if any(a[1]>b[0] for a,b in zip(spans,spans[1:])):raise ValueError('Accepted integration overlaps: '+doc)
    old.write(OUT/'reviewed_gpt_mentions.csv',audit,list(audit[0]))
    old.write(OUT/'combined_accepted_mentions.csv',combined,fields)
    old.write(OUT/'documents.csv',documents,list(documents[0]))
    definitions=old.read(ROOT/'outputs/required_place_extraction/run_1c2104c601763763/kde_group_coverage.csv')
    membership={d:g['group_id'] for g in definitions for d in g['doc_ids'].split(';')}
    counts=Counter(r['canonical_entity_id'] for r in combined);entries={}
    for r in combined:
        key=r['canonical_entity_id'];entry=entries.setdefault(key,{k:r[k] for k in ['canonical_entity_id','canonical_name','feature_type']})
        assert entry['canonical_name']==r['canonical_name'] and entry['feature_type']==r['feature_type']
    canonical_rows=[]
    for key,n in counts.items():
        rows=[r for r in combined if r['canonical_entity_id']==key]
        canonical_rows.append({**entries[key],'mentions':n,'documents':len({r['doc_id'] for r in rows}),
            'human_mentions':sum(docs[r['doc_id']]['corpus']=='human' for r in rows),
            'llm_mentions':sum(docs[r['doc_id']]['corpus']=='llm' for r in rows),
            'spellings':json.dumps(dict(Counter(r['raw_mention'] for r in rows)),ensure_ascii=False),
            'identity_origin':'existing' if key in registry else 'new_gpt_identity','geocoding_status':'not_joined_to_current_spatial_layer' if key in registry else 'not_geocoded'})
    canonical_rows.sort(key=lambda r:-r['mentions']);old.write(OUT/'canonical_places.csv',canonical_rows,list(canonical_rows[0]))
    for group_key,filename in [('doc_id','canonical_counts_per_document.csv'),('group_id','canonical_counts_per_kde_group.csv')]:
        weighted=Counter((r['doc_id'] if group_key=='doc_id' else membership[r['doc_id']],r['canonical_entity_id']) for r in combined)
        old.write(OUT/filename,[{group_key:d,'canonical_entity_id':key,'canonical_name':entries[key]['canonical_name'],'mention_count':n} for (d,key),n in sorted(weighted.items())],
            [group_key,'canonical_entity_id','canonical_name','mention_count'])
    queue=defaultdict(list)
    for r in audit:
        if r['decision']=='uncertain':queue[old.norm(r['name_for_review'])].append(r)
    queue_rows=[]
    for key,rows in sorted(queue.items(),key=lambda t:(-len(t[1]),t[0])):
        queue_rows.append({'name_key':key,'name_for_review':rows[0]['name_for_review'],'mentions':len(rows),
            'reason':rows[0]['review_reason'],'example_contexts':json.dumps([r['source_context'] for r in rows[:3]],ensure_ascii=False),
            'mention_ids':';'.join(r['mention_id'] for r in rows)})
    old.write(OUT/'unresolved_name_review.csv',queue_rows,['name_key','name_for_review','mentions','reason','example_contexts','mention_ids'])
    added=[r for r in combined if r['integration_origin']=='new_gpt_approved']
    inputs=[source/'mentions.csv',source/'documents.csv',old.OUT/'reviewed_mentions.csv',old.OUT/'canonical_places.csv',
        old.OUT/'original_review_files/place_register.csv',old.PLAN,PLAN,manual_path,Path(old.__file__),Path(__file__)]
    if CONTEXT_REVIEW.exists():inputs.append(CONTEXT_REVIEW)
    summary={'processed_at':extraction.pilot.now(),'gpt_mentions':len(gpt),'gpt_decisions':dict(Counter(r['decision'] for r in audit)),
        'preserved_approved_occurrences':len(approved),'preserved_canonical_identities':len(registry),
        'new_approved_gpt_occurrences':len(added),'combined_accepted_occurrences':len(combined),
        'combined_canonical_identities':len(counts),'new_canonical_identities':sum(k not in registry for k in counts),
        'unresolved_name_forms':len(queue),'unresolved_gpt_occurrences':sum(map(len,queue.values())),
        'all_existing_approved_preserved':True,'old_geocoding_outputs_modified':False,
        'input_fingerprints':{str(p.relative_to(ROOT)):old.digest(p.read_bytes()) for p in inputs if p.exists()},
        'limitations':['This is contextual assistant/rule-based normalization, not independent factual or coordinate validation.',
            'Previously accepted mentions are preserved even when GPT omitted them; this is an integrated evidence inventory, not pure GPT recall.',
            'New normalized places still require geographic eligibility and coordinate work; old geocoding is not silently assigned to new occurrences.',
            'Ambiguous chains, historical extents and institution versus area references remain explicit where unsupported.']}
    extraction.save(OUT/'summary.json',summary)
    render(audit,canonical_rows,summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in {'input_fingerprints','limitations'}},ensure_ascii=True))

def render(audit,canonical,summary):
    parts=['<!doctype html><meta charset="utf-8"><title>Integrated GPT place normalization</title><style>'+extraction.pilot.helper.CSS+'</style>',
        '<h1>GPT place normalization with preserved reviewed evidence</h1><p>All earlier approved occurrences and canonical identities are retained. New GPT forms are normalized where justified; aliases and ambiguity remain auditable. This does not update coordinates or final KDE weights.</p>',
        '<pre>'+html.escape(json.dumps({k:v for k,v in summary.items() if k!= 'input_fingerprints'},ensure_ascii=False,indent=2))+'</pre>',
        '<p><a href="reviewed_gpt_mentions.csv">All GPT decisions</a> | <a href="combined_accepted_mentions.csv">Combined accepted occurrences</a> | <a href="canonical_places.csv">Canonical places</a> | <a href="unresolved_name_review.csv">Unresolved cases</a></p>',
        '<h2>Canonical names</h2><table><tr><th>Name</th><th>Mentions</th><th>Origin</th><th>Observed spellings</th></tr>']
    for r in canonical:parts.append('<tr>'+''.join('<td>'+html.escape(str(r[k]))+'</td>' for k in ['canonical_name','mentions','identity_origin','spellings'])+'</tr>')
    parts.append('</table><h2>Cases still needing interpretation</h2>')
    for r in audit:
        if r['decision']=='uncertain':parts.append('<details><summary>'+html.escape(r['raw_mention']+' | '+r['doc_id'])+'</summary><p>'+html.escape(r['review_reason'])+'</p><pre>'+html.escape(r['source_context'])+'</pre></details>')
    (OUT/'reviewed_places.html').write_text(''.join(parts),encoding='utf-8')

if __name__=='__main__':run()
