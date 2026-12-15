"""Offline integrity validation for non-geographic name-entity extraction."""
import json,math,re
from collections import Counter,defaultdict
from pathlib import Path
import extract_name_entities_gpt as n

def run():
    folder=n.ROOT/json.loads((n.BASE/'latest_run.json').read_text())['folder']
    meta=json.loads((folder/'run_metadata.json').read_text());summary=json.loads((folder/'summary.json').read_text())
    status=n.read(folder/'document_status.csv')
    completed={r['doc_id'] for r in status if r['complete']=='True'}
    pending={r['doc_id'] for r in status if r['complete']!='True'}
    assert len(completed)==summary['completed_documents'] and len(completed)+len(pending)==574
    assert summary['complete']==(not pending)
    docs=n.read(folder/'documents.csv');lookup={d['doc_id']:d for d in docs};texts={}
    assert len(lookup)==574 and 'H001' in lookup
    for doc,d in lookup.items():
        text=(n.ROOT/d['input_text_path']).read_text(encoding='utf-8');assert n.sha(text)==d['input_sha256']==meta['input_hashes'][doc];texts[doc]=text
    assert n.sha((n.ROOT/'outputs/geocoding/best_fit_v1/documents.csv').read_bytes())==meta['source_sha256']
    chunks=n.read(folder/'chunks.csv');unique={r['cache_key'] for r in chunks}
    assert len(unique)==summary['unique_payloads']
    assert summary['valid_responses']==summary['saved_responses']<=len(unique)
    assert not summary['output_failures']
    for doc in lookup:
        intervals=sorted((int(c['start_char']),int(c['end_char'])) for c in chunks if c['doc_id']==doc)
        assert intervals[0][0]==0 and intervals[-1][1]==len(texts[doc])
        edge=0
        for start,end in intervals:assert start<=edge and end>start;edge=max(edge,end)
    mentions=n.read(folder/'entity_mentions.csv');ids=set();spans=defaultdict(list)
    for m in mentions:
        d=lookup[m['doc_id']];start=int(m['start_char']);end=int(m['end_char'])
        assert m['mention_id'] not in ids;ids.add(m['mention_id'])
        assert texts[m['doc_id']][start:end]==m['raw_mention']
        assert m['analysis_text_sha256']==d['input_sha256'] and m['category'] in n.CATEGORIES
        for key in ['corpus','model_or_source','perspective','temperature','reasoning','repetition']:assert m[key]==d[key]
        assert m['entity_id']=='NE_'+n.sha(m['name_key'])[:16]
        assert m['response_cache_key'] in unique
        spans[m['doc_id']].append((start,end))
    for ss in spans.values():
        ss.sort();assert all(a[1]<=b[0] for a,b in zip(ss,ss[1:]))
    counts=n.read(folder/'entity_counts_per_document.csv')
    assert sum(int(r['mention_count']) for r in counts)==len(mentions)==summary['entity_mentions']
    expected=Counter((m['doc_id'],m['entity_id'],m['category']) for m in mentions)
    assert expected=={(r['doc_id'],r['entity_id'],r['category']):int(r['mention_count']) for r in counts}
    register=n.read(folder/'entity_register.csv');assert sum(int(r['mentions']) for r in register)==len(mentions)
    sets=json.loads((folder/'entity_sets_per_document.json').read_text());assert set(sets)==completed
    assert not set(sets)&pending
    for doc in completed:assert sets[doc]==sorted({m['entity_id'] for m in mentions if m['doc_id']==doc})
    # Independent literal-index check: embedded appearances affect index counting.
    sample='Campus Alpha is here. Alpha is a team. Campus Alpha again.'
    rows,audit=n.align(sample,json.dumps({'entities':[{'text':'Alpha','category':'institution_organization','occurrences':[2]}]}))
    assert len(rows)==1 and rows[0]['start_char']==sample.index('Alpha is a team')
    _,bad=n.align(sample,json.dumps({'entities':[{'text':'Invented Name','category':'person','occurrences':[1]}]}));assert bad[0]['status']=='not_grounded'
    protected=json.loads((n.ROOT/'project_notes/storage_cleanup/cleanup.json').read_text())['protected_sha256']
    # Map index has changed since the colour revision; narratives/spatial data did not.
    for path,digest in protected.items():
        if path=='outputs/kde_maps/map_index.csv':continue
        assert n.sha((n.ROOT/path).read_bytes())==digest,path
    reviewed=n.read(folder/'reviewed_entity_mentions.csv');decisions=n.read(folder/'scope_decisions.csv')
    review_summary=json.loads((folder/'review_summary.json').read_text())
    original={m['mention_id']:m for m in mentions}
    assert {r['mention_id'] for r in decisions}==set(original)
    retained={r['mention_id'] for r in decisions if r['decision']=='retain'}
    assert {m['mention_id'] for m in reviewed}==retained
    assert len(reviewed)==review_summary['retained_mentions']
    assert len(reviewed)+review_summary['excluded_mentions']==len(mentions)
    for m in reviewed:
        old=original[m['mention_id']]
        for key in ['doc_id','raw_mention','start_char','end_char','analysis_text_sha256']:assert m[key]==old[key]
    reviewed_counts=n.read(folder/'reviewed_entity_counts_per_document.csv')
    assert sum(int(r['mention_count']) for r in reviewed_counts)==len(reviewed)
    reviewed_sets=json.loads((folder/'reviewed_entity_sets_per_document.json').read_text());assert set(reviewed_sets)==completed
    for doc in completed:assert reviewed_sets[doc]==sorted({m['entity_id'] for m in reviewed if m['doc_id']==doc})
    assert {d['doc_id'] for d in n.read(folder/'pending_documents.csv')}==pending
    flags=n.read(folder/'semantic_review_queue.csv');assert {m['mention_id'] for m in flags}=={m['mention_id'] for m in reviewed if m['review_flags']}
    result={'status':'passed','checked_at':n.now(),'documents_in_scope':574,'completed_documents':len(completed),'pending_documents':len(pending),
            'collection_complete':not pending,'pending_doc_ids':sorted(pending),'entity_mentions':len(mentions),'conservative_spelling_groups':len(register),
            'checks':['all mandatory 560 LLM and 14 English human inputs and source hashes','complete source-text chunk coverage','saved response counts agree with explicit partial completion status',
            'exact source spans, unique IDs and no overlapping occurrences','source/model/perspective metadata preserved','per-document and registry frequency conservation',
            'explicit empty sets retained','literal occurrence indices distinguish embedded names','invented output rejected','canonical workbooks and spatial inputs unchanged'],
            'scope_accuracy':'not independently measured; scope/alias review is separate from structural validation',
            'ungrounded_output_entries':summary['alignment_statuses'].get('not_grounded',0)}
    result.update(reviewed_mentions=len(reviewed),normalized_entities=review_summary['normalized_entities'],scope_exclusions=review_summary['excluded_mentions'],flagged_mentions=len(flags))
    result['checks']+=['all scope exclusions audited without deleting raw model output','conservative aliases preserve exact mention spans and counts','reviewed counts/sets conserve retained occurrences','pending Gemini documents never represented as empty completed sets','contextual flags refer to retained source mentions']
    n.save(folder/'validation.json',result);print(json.dumps(result))

if __name__=='__main__':run()
