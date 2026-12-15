"""Integrity and concrete context regressions for the offline review overlay."""
import json,re
from collections import Counter,defaultdict
from pathlib import Path
import extract_name_entities_gpt as n
import resolve_name_entity_flags as r

def run():
    out=r.OUT;snap=json.loads((out/'source_snapshot.json').read_text());summary=json.loads((out/'summary.json').read_text());source=n.ROOT/snap['source_folder']
    for path,digest in snap['source_hashes'].items():assert n.sha((n.ROOT/path).read_bytes())==digest,path
    for path,digest in summary['implementation_hashes'].items():assert n.sha((n.ROOT/path).read_bytes())==digest,path
    assert n.sha((out/'user_review_decisions.csv').read_bytes())==summary['user_review_decisions_sha256']
    docs=n.read(source/'documents.csv');lookup={d['doc_id']:d for d in docs};texts={}
    for doc,d in lookup.items():
        texts[doc]=(n.ROOT/d['input_text_path']).read_text(encoding='utf-8');assert n.sha(texts[doc])==d['input_sha256']==snap['input_text_hashes'][doc]
    raw=n.read(source/'entity_mentions.csv');raw_lookup={m['mention_id']:m for m in raw}
    prior=n.read(source/'reviewed_entity_mentions.csv');prior_lookup={m['mention_id']:m for m in prior}
    queue=n.read(source/'semantic_review_queue.csv');decisions=n.read(out/'context_decisions.csv');byid={d['mention_id']:d for d in decisions}
    assert len(decisions)==978 and set(byid)=={q['mention_id'] for q in queue}
    assert all(d['decision'] in {'retain','exclude','uncertain'} and d['reason'] and d['evidence'] for d in decisions)
    counts=Counter(d['decision'] for d in decisions)
    assert counts['retain']==summary['retained_flagged_mentions'] and counts['exclude']==summary['excluded_flagged_mentions'] and counts['uncertain']==summary['uncertain_mentions']
    scope=n.read(out/'all_scope_decisions.csv');assert len(scope)==len(raw)==4539 and {d['mention_id'] for d in scope}==set(raw_lookup)
    kept=n.read(out/'entity_mentions.csv');uncertain=n.read(out/'uncertain_entity_mentions.csv')
    kept_ids={m['mention_id'] for m in kept};unknown_ids={m['mention_id'] for m in uncertain}
    assert len(kept_ids)==len(kept) and len(unknown_ids)==len(uncertain) and not kept_ids&unknown_ids
    assert kept_ids=={d['mention_id'] for d in scope if d['decision']=='retain'}
    assert unknown_ids=={d['mention_id'] for d in scope if d['decision']=='uncertain'}
    assert len(kept)+len(uncertain)+sum(d['decision']=='exclude' for d in scope)==len(raw)
    for m in kept+uncertain:
        old=prior_lookup[m['mention_id']];d=lookup[m['doc_id']]
        for key in ['doc_id','raw_mention','analysis_text_sha256','input_text_path','start_char','end_char','model_or_source','perspective','temperature','reasoning','repetition','corpus']:
            assert m[key]==old[key],(m['mention_id'],key)
        assert texts[m['doc_id']][int(m['start_char']):int(m['end_char'])]==m['raw_mention']
        assert m['entity_id']=='NE_'+n.sha(n.name_key(m['canonical_name']))[:16]
    frequency=n.read(out/'entity_counts_per_document.csv');register=n.read(out/'entity_register.csv')
    assert sum(int(x['mention_count']) for x in frequency)==sum(int(x['mentions']) for x in register)==len(kept)==summary['retained_mentions']
    expected=Counter((m['doc_id'],m['entity_id'],m['category']) for m in kept)
    assert expected=={(m['doc_id'],m['entity_id'],m['category']):int(m['mention_count']) for m in frequency}
    complete={d['doc_id'] for d in n.read(source/'document_status.csv') if d['complete']=='True'}
    pending={d['doc_id'] for d in n.read(out/'pending_documents.csv')}
    assert len(complete)==553 and len(pending)==21 and complete.isdisjoint(pending) and complete|pending==set(lookup)
    sets=json.loads((out/'entity_sets_per_document.json').read_text());inclusive=json.loads((out/'entity_sets_including_uncertain.json').read_text())
    assert set(sets)==set(inclusive)==complete
    for doc in complete:
        assert sets[doc]==sorted({m['entity_id'] for m in kept if m['doc_id']==doc})
        assert inclusive[doc]==sorted({m['entity_id'] for m in kept+uncertain if m['doc_id']==doc})
    # Semantic regressions are anchored in individually inspected source examples.
    regressions={
        'NEM_de64a150ce61e8fd04e8':('exclude',None), # Outside the National Museum: landmark only.
        'NEM_8f0d46ca24fb7cfa6469':('retain','institution_organization'), # Actual gold collection.
        'NEM_aa462398afd0c9d2eab2':('retain','language'),
        'NEM_256ef93fd1f9a95d1b5a':('exclude',None), # Arabic restaurants: adjective fragment.
        'NEM_bb9b79fe2ad3b1a9b089':('exclude',None), # Embedded airport, not nearby legend.
        'NEM_dc0702bba6c24ed86839':('exclude',None), # Historic city name, not a religious figure.
        'NEM_99dfc74213007aa2f04f':('retain','religious_figure'),
        'NEM_55fcac91261c2d5a458c':('retain','institution_organization'), # Museum exhibits works.
        'NEM_90f46b4dd46cd4a662aa':('retain','institution_organization'), # Explicit event organizing office.
        'NEM_c2ee2fb85b07e9be4395':('retain','institution_organization'), # Embassy hosts culture events.
    }
    for mid,(decision,category) in regressions.items():
        if byid[mid]['rule_id']=='user_review_override':continue
        assert byid[mid]['decision']==decision,(mid,byid[mid])
        if category:assert byid[mid]['category']==category
    historical=byid['NEM_f595560922ea68f4960e'];assert 'historical predecessor' in historical['canonical_name']
    assert historical['canonical_name']!='Universidad Nacional de Colombia'
    # All variants deliberately merged under the Javeriana identity stay distinct
    # from similarly named people and from the geographical feature identifiers.
    for m in kept:
        if m['category']=='institution_organization' and n.name_key(prior_lookup[m['mention_id']]['canonical_name']) in {n.name_key(x) for x in r.ALIASES['Pontificia Universidad Javeriana']}:
            assert m['canonical_name']=='Pontificia Universidad Javeriana'
    protected=json.loads((n.ROOT/'project_notes/storage_cleanup/cleanup.json').read_text())['protected_sha256']
    for path,digest in protected.items():
        if path=='outputs/kde_maps/map_index.csv':continue
        assert n.sha((n.ROOT/path).read_bytes())==digest,path
    assert not summary['api_requests_made'] and not summary['jaccard_calculated']
    result={'status':'passed','checked_at':n.now(),'reviewed_flagged_mentions':len(decisions),'resolved':counts['retain']+counts['exclude'],'uncertain':counts['uncertain'],
        'retained_mentions':len(kept),'retained_entities':len(register),'pending_documents':len(pending),
        'checks':['frozen source and implementation hashes','all flagged IDs receive a decision','raw occurrences partition into retained/excluded/uncertain without deletion',
        'exact original source spans, hashes and experimental metadata preserved','alias identity consistency','per-document and registry frequency conservation',
        'strict sets withhold only uncertain mentions; inclusive companion restores them','all 553 completed inputs and explicit 21 pending inputs retained',
        'curatorial versus wayfinding context regressions','language versus adjective regressions','airport substring versus legend','historical city-name versus devotional-figure context',
        'event organizer versus physical museum distinction','historical institutional predecessor not merged with successor','canonical workbooks and spatial inputs unchanged'],
        'limits':'Rule-assisted review integrity checks do not provide an independent estimate of extraction precision or recall.'}
    n.save(out/'validation.json',result);print(json.dumps(result))

if __name__=='__main__':run()
