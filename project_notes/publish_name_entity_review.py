"""Publish a traceable retained view, withholding genuinely uncertain mentions."""
import json,html,os
from pathlib import Path
from collections import Counter,defaultdict
import extract_name_entities_gpt as n
import resolve_name_entity_flags as r

def run():
    out=r.OUT;snapshot=json.loads((out/'source_snapshot.json').read_text());source=n.ROOT/snapshot['source_folder']
    for path,digest in snapshot['source_hashes'].items():assert n.sha((n.ROOT/path).read_bytes())==digest,path
    prior=n.read(source/'reviewed_entity_mentions.csv');raw=n.read(source/'entity_mentions.csv');old_scope=n.read(source/'scope_decisions.csv')
    decisions=n.read(out/'context_decisions.csv');decision_lookup={d['mention_id']:d for d in decisions}
    kept=[];uncertain=[];all_scope=[]
    for m in prior:
        new=dict(m);d=decision_lookup.get(m['mention_id']);canonical=m['canonical_name'];category=m['category']
        if d:
            decision=d['decision'];canonical=d['canonical_name'];category=d['category'];rule=d['rule_id'];reason=d['reason']
        else:
            decision='retain';rule='previous_unflagged_retained';reason='Retain the previously unflagged occurrence; this review did not perform a new completeness/factual audit.'
            if category=='institution_organization':canonical=r.ALIAS.get(n.name_key(canonical),canonical)
        entity_id='NE_'+n.sha(n.name_key(canonical))[:16]
        new.update(canonical_name=canonical,category=category,entity_id=entity_id,review_flags='' if decision!='uncertain' else 'unresolved_context',
            prior_entity_id=m['entity_id'],context_review_status='resolved' if d and decision!='uncertain' else 'unresolved' if d else 'previous_unflagged',
            context_review_rule=rule,context_review_reason=reason)
        all_scope.append({'mention_id':m['mention_id'],'doc_id':m['doc_id'],'raw_mention':m['raw_mention'],'decision':decision,
                          'rule_id':rule,'reason':reason,'canonical_name':canonical,'entity_id':entity_id,'category':category})
        if decision=='retain':kept.append(new)
        elif decision=='uncertain':uncertain.append(new)
    for d in old_scope:
        if d['decision']=='exclude':all_scope.append({'mention_id':d['mention_id'],'doc_id':d['doc_id'],'raw_mention':d['raw_mention'],'decision':'exclude',
            'rule_id':'previous_scope_exclusion','reason':d['reason'],'canonical_name':'','entity_id':'','category':''})
    assert len(all_scope)==len(raw) and len({d['mention_id'] for d in all_scope})==len(raw)
    fields=list(prior[0])+['prior_entity_id','context_review_status','context_review_rule','context_review_reason']
    n.write(out/'entity_mentions.csv',kept,fields);n.write(out/'uncertain_entity_mentions.csv',uncertain,fields)
    n.write(out/'all_scope_decisions.csv',all_scope,list(all_scope[0]))
    statuses=n.read(source/'document_status.csv');complete={d['doc_id'] for d in statuses if d['complete']=='True'}
    counts=Counter((m['doc_id'],m['entity_id'],m['canonical_name'],m['category']) for m in kept)
    rows=[dict(zip(['doc_id','entity_id','canonical_name','category','mention_count'],[*key,value])) for key,value in sorted(counts.items())]
    n.write(out/'entity_counts_per_document.csv',rows,['doc_id','entity_id','canonical_name','category','mention_count'])
    sets={doc:sorted({m['entity_id'] for m in kept if m['doc_id']==doc}) for doc in sorted(complete)}
    inclusive={doc:sorted({m['entity_id'] for m in kept+uncertain if m['doc_id']==doc}) for doc in sorted(complete)}
    n.save(out/'entity_sets_per_document.json',sets);n.save(out/'entity_sets_including_uncertain.json',inclusive)
    buckets=defaultdict(list)
    for m in kept:buckets[m['entity_id']].append(m)
    register=[]
    for entity,ms in sorted(buckets.items(),key=lambda p:-len(p[1])):
        register.append({'entity_id':entity,'canonical_name':ms[0]['canonical_name'],'categories':';'.join(sorted({m['category'] for m in ms})),
            'aliases':'; '.join(sorted({m['raw_mention'] for m in ms})),'mentions':len(ms),'documents':len({m['doc_id'] for m in ms}),
            'human_mentions':sum(m['corpus']=='human' for m in ms),'llm_mentions':sum(m['corpus']=='llm' for m in ms),
            'context_reviewed_mentions':sum(m['context_review_status']=='resolved' for m in ms)})
    n.write(out/'entity_register.csv',register,['entity_id','canonical_name','categories','aliases','mentions','documents','human_mentions','llm_mentions','context_reviewed_mentions'])
    identity_changes=[]
    for m in kept:
        if m['entity_id']!=m['prior_entity_id']:identity_changes.append({'mention_id':m['mention_id'],'doc_id':m['doc_id'],'raw_mention':m['raw_mention'],
            'prior_entity_id':m['prior_entity_id'],'new_entity_id':m['entity_id'],'canonical_name':m['canonical_name'],'basis':m['context_review_rule']})
    n.write(out/'alias_identity_changes.csv',identity_changes,['mention_id','doc_id','raw_mention','prior_entity_id','new_entity_id','canonical_name','basis'])
    pending=n.read(source/'pending_documents.csv');n.write(out/'pending_documents.csv',pending,list(pending[0]) if pending else ['doc_id'])
    manual_path=out/'user_review_decisions.csv'
    manual=n.read(manual_path) if manual_path.exists() else []
    existing={m['mention_id'] for m in manual}
    for m in uncertain:
        if m['mention_id'] not in existing:manual.append({'mention_id':m['mention_id'],'doc_id':m['doc_id'],'raw_mention':m['raw_mention'],
            'user_decision':'','user_canonical_name':'','user_category':'','review_notes':''})
    n.write(manual_path,manual,['mention_id','doc_id','raw_mention','user_decision','user_canonical_name','user_category','review_notes'])
    flags=Counter(d['decision'] for d in decisions);summary={'reviewed_at':n.now(),'flagged_mentions_reviewed':len(decisions),
        'resolved_flagged_mentions':flags['retain']+flags['exclude'],'retained_flagged_mentions':flags['retain'],'excluded_flagged_mentions':flags['exclude'],
        'uncertain_mentions':flags['uncertain'],'uncertain_entity_names':len({m['canonical_name'] for m in uncertain}),
        'source_completed_documents':len(complete),'pending_documents':len(pending),'retained_mentions':len(kept),'retained_entity_groups':len(register),
        'previously_excluded_mentions':sum(d['decision']=='exclude' for d in old_scope),'all_excluded_mentions':sum(d['decision']=='exclude' for d in all_scope),
        'alias_identity_changes':len(identity_changes),'new_categories':sorted({m['category'] for m in kept}),
        'rule_counts':dict(Counter(d['rule_id'] for d in decisions)),'expanded_context_overrides':sum(d['rule_id']=='assistant_expanded_context_review' for d in decisions),
        'user_override_count':sum(d['rule_id']=='user_review_override' for d in decisions),'user_review_decisions_sha256':n.sha(manual_path.read_bytes()),
        'api_requests_made':0,'jaccard_calculated':False,'review_method':'Rule-assisted contextual review with explicit assistant-expanded source checks; not independent annotated accuracy evaluation.',
        'retained_set_policy':'Include prior unflagged and context-retained mentions; withhold unresolved mentions. An inclusive set companion supports later sensitivity work.',
        'unchanged':'Frozen model replies, original sources and spans, canonical workbooks, geographic decisions and maps.',
        'implementation_hashes':{str(path.relative_to(n.ROOT)):n.sha(path.read_bytes()) for path in [Path(r.__file__),n.ROOT/'project_notes/name_entity_flag_overrides.json',Path(__file__)]}}
    n.save(out/'summary.json',summary);n.save(out.parent/'latest_review.json',{'folder':str(out.relative_to(n.ROOT)),'source_folder':str(source.relative_to(n.ROOT))})
    n.save(out/'policy.json',{'institution_role':'Retain explicitly referenced education, cultural, religious, media, government and commercial providers. Exclude names used only as physical landmarks or bare cultural-venue references without institutional activity.',
        'collections_and_services':'Collections, exhibitions, education, research, worship, named commercial provision and institutional community can establish an institutional role, even where the place layer has the same span.',
        'physical_facilities':'Markets, malls, airports, parks, territorial/historical place names and explicit public buildings stay geographic here unless an independently named operator/body is expressed.',
        'semantic_labels':'Corrected labels include language, religion, media_outlet, religious_figure, cultural_reference and named_disease_or_pandemic; they are project ontology choices, not claims of tutor-prescribed categories.',
        'original_identity_preservation':'Every kept row retains its exact original source hash/span and mention_id; semantic aliases never alter geographic feature IDs or coordinates.',
        'aliases':r.ALIASES,'limits':'This review targets the 978 previously flagged mentions. Prior unflagged items are carried forward and are not a newly validated gold standard. Missing-name recall is not evaluated.'})
    style='body{font:16px Arial;background:white;color:#203441;max-width:1450px;margin:30px auto;padding:15px}td,th{border:1px solid #cbd5df;padding:10px;text-align:left;vertical-align:top}table{width:100%;border-collapse:collapse}th{background:#e9f0f6}tr:nth-child(even){background:#f7f9fb}input{padding:12px;width:95%}summary{cursor:pointer}small{color:#465f70}'
    head='<!doctype html><html lang="en"><meta charset="utf-8"><style>'+style+'</style>'
    intro='<h1>Context reviewed name entities</h1><p>'+str(summary['resolved_flagged_mentions'])+' of '+str(len(decisions))+' flags resolved; '+str(len(uncertain))+' mentions remain uncertain. Retained counts combine earlier unflagged occurrences with resolved retained ones; uncertain mentions are withheld. '+str(len(pending))+' Gemini descriptions remain pending. This is a contextual review, not an independent factual/recall evaluation.</p><p><a href="review_decisions.html">Open all decisions and the remaining uncertain cases</a></p>'
    search='<input placeholder="Search names or categories" oninput="document.querySelectorAll(\'tbody tr\').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(this.value.toLowerCase()))">'
    parts=[head+'<title>Context reviewed name entities</title>'+intro+search+'<table><thead><tr><th>Entity / category</th><th>Counts</th><th>Aliases and source context</th></tr></thead><tbody>']
    for row in register:
        examples=buckets[row['entity_id']][:6]
        parts.append('<tr><td>'+html.escape(row['canonical_name'])+'<br><small>'+html.escape(row['categories'])+'</small></td><td>'+str(row['mentions'])+' mentions<br>'+str(row['documents'])+' documents</td><td>'+html.escape(row['aliases'])+'<details><summary>Expand source contexts</summary>'+''.join('<p><b>'+html.escape(m['doc_id'])+'</b> '+html.escape(m['source_context'])+'<br><small>'+html.escape(m['context_review_reason'])+'</small></p>' for m in examples)+'</details></td></tr>')
    (out/'reviewed_entities.html').write_text(''.join(parts)+'</tbody></table></html>',encoding='utf-8')
    parts=[head+'<title>Context review decisions</title>'+intro+search+'<h2>All flagged occurrences</h2><table><thead><tr><th>Decision / name</th><th>Reason</th><th>Evidence</th></tr></thead><tbody>']
    for d in sorted(decisions,key=lambda d:(d['decision']!='uncertain',d['canonical_name'],d['doc_id'])):
        parts.append('<tr><td><b>'+html.escape(d['decision'])+'</b><br>'+html.escape(d['canonical_name'])+'<br><small>'+html.escape(d['doc_id']+' / '+d['mention_id'])+'</small></td><td>'+html.escape(d['reason'])+'<br><small>'+html.escape(d['rule_id'])+'</small></td><td>'+html.escape(d['evidence'])+('<p><b>Expanded source evidence:</b> '+html.escape(d['expanded_evidence_quote'])+'</p>' if d['expanded_evidence_quote'] else '')+'</td></tr>')
    (out/'review_decisions.html').write_text(''.join(parts)+'</tbody></table></html>',encoding='utf-8')
    print(json.dumps(summary))

if __name__=='__main__':run()
