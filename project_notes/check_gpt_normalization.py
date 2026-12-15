"""Verify integrated normalization, preserved decisions and count conservation."""
from collections import Counter,defaultdict
import contextlib
import io
import json
from pathlib import Path
import tempfile
import normalize_gpt_places as n

def check():
    out=n.OUT;summary=json.loads((out/'summary.json').read_text(encoding='utf-8'))
    for source,digest in summary['input_fingerprints'].items():assert n.old.digest((n.ROOT/source).read_bytes())==digest,'Stale normalization: '+source
    source=n.ROOT/json.loads((n.extraction.BASE/'latest_run.json').read_text(encoding='utf-8'))['folder']
    raw={r['mention_id']:r for r in n.old.read(source/'mentions.csv')}
    audit=n.old.read(out/'reviewed_gpt_mentions.csv');combined=n.old.read(out/'combined_accepted_mentions.csv')
    assert len(audit)==len({r['mention_id'] for r in audit})==len(raw)==14999
    assert {r['mention_id'] for r in audit}==set(raw)
    original={r['mention_id']:r for r in n.old.read(n.old.OUT/'reviewed_mentions.csv') if r['decision']=='approve'}
    preserved={r['mention_id']:r for r in combined if r['integration_origin']=='preserved_existing_approved'}
    assert preserved.keys()==original.keys() and len(original)==11555
    critical=['doc_id','analysis_text_sha256','raw_mention','start_char','end_char','canonical_entity_id','canonical_name','feature_type','review_reason','review_basis','source_context','input_text_path']
    for key,row in original.items():assert all(preserved[key][f]==row[f] for f in critical),key
    documents=n.old.read(out/'documents.csv');texts={}
    assert len(documents)==574
    for d in documents:
        text=(n.ROOT/d['input_text_path']).read_text(encoding='utf-8');texts[d['doc_id']]=text
        assert n.old.digest(text.encode())==d['input_sha256']
    for r in audit:
        old=raw[r['mention_id']]
        assert all(r[k]==old[k] for k in ['doc_id','raw_mention','analysis_text_sha256','start_char','end_char','source_context','input_text_path'])
        assert r['extraction_review_status']==old['review_status']
        assert r['review_status']=='normalization_'+r['decision']
        assert texts[r['doc_id']][int(r['start_char']):int(r['end_char'])]==r['raw_mention']
        if r['decision']=='uncertain':assert not r['canonical_entity_id']
    assert Counter(r['decision'] for r in audit)==summary['gpt_decisions']
    active=defaultdict(list)
    for r in combined:
        assert r['canonical_entity_id'] and r['canonical_name']
        assert texts[r['doc_id']][int(r['start_char']):int(r['end_char'])]==r['raw_mention']
        active[r['doc_id']].append((int(r['start_char']),int(r['end_char'])))
    for doc,spans in active.items():
        spans.sort();assert all(a[1]<=b[0] for a,b in zip(spans,spans[1:])),doc
    assert len(combined)==len({r['mention_id'] for r in combined})==summary['combined_accepted_occurrences']
    new=[r for r in combined if r['integration_origin']=='new_gpt_approved']
    assert len(new)==summary['new_approved_gpt_occurrences']
    assert len(combined)==len(original)+len(new)
    canonical=n.old.read(out/'canonical_places.csv');ids={r['canonical_entity_id']:r for r in canonical}
    prior={r['canonical_entity_id']:r for r in n.old.read(n.old.OUT/'canonical_places.csv')}
    assert set(prior)<=set(ids) and len(prior)==1030
    for key,row in prior.items():assert all(ids[key][k]==row[k] for k in ['canonical_name','feature_type'])
    assert len(set(ids)-set(prior))==summary['new_canonical_identities']
    assert {r['canonical_entity_id']:int(r['mentions']) for r in canonical}==Counter(r['canonical_entity_id'] for r in combined)
    assert not {'Bogotá','Colombia'}&{r['canonical_name'] for r in canonical}
    groups=n.old.read(n.ROOT/'outputs/required_place_extraction/run_1c2104c601763763/kde_group_coverage.csv')
    membership={d:g['group_id'] for g in groups for d in g['doc_ids'].split(';')}
    assert len(groups)==122 and sum(g['corpus']=='llm' for g in groups)==112 and len(membership)==574
    for group in groups:
        if group['corpus']=='llm':assert len(group['doc_ids'].split(';'))==5
    for key,filename in [('doc_id','canonical_counts_per_document.csv'),('group_id','canonical_counts_per_kde_group.csv')]:
        expected=Counter((r['doc_id'] if key=='doc_id' else membership[r['doc_id']],r['canonical_entity_id']) for r in combined)
        rows=n.old.read(out/filename)
        assert {(r[key],r['canonical_entity_id']):int(r['mention_count']) for r in rows}==dict(expected)
    # Retain every source group including zero-mention groups in an explicit table.
    count_by_doc=Counter(r['doc_id'] for r in combined)
    coverage=[{**g,'normalized_mentions':sum(count_by_doc[d] for d in g['doc_ids'].split(';')),
        'normalization_pass_complete':True,'coordinates_recomputed':False} for g in groups]
    n.old.write(out/'group_coverage.csv',coverage,list(coverage[0]))
    # Confirm old spatial decisions, source geometry and geocoding remain intact.
    prior_spatial=json.loads((n.ROOT/'outputs/geocoding/area_resolution_v1/summary.json').read_text(encoding='utf-8'))
    for source_path,digest in prior_spatial['input_fingerprints'].items():assert n.old.digest((n.ROOT/source_path).read_bytes())==digest,'Earlier geocoding input changed: '+source_path
    assert not any(r['review_basis']=='new_name_pending_review' for r in audit),'Unreviewed new forms remain'
    check_manual_fixture(summary,new[0])
    report={'status':'passed','checked_at':n.extraction.pilot.now(),'gpt_occurrences_reviewed':len(audit),
        'existing_approved_preserved':len(original),'additional_approved_occurrences':len(new),'combined_accepted_occurrences':len(combined),
        'canonical_identities':len(canonical),'new_canonical_identities':summary['new_canonical_identities'],
        'checks':['all 14999 GPT source rows and exact spans','all 11555 previous approvals and canonical IDs preserved',
            'no duplicate accepted offsets or overlaps','new-name decisions recorded','uncertainty retained',
            'canonical/document/group count conservation','all 112 five-repetition groups and empty human groups',
            'manual decisions preserved and stale/unknown IDs rejected','existing spatial input fingerprints unchanged']}
    n.extraction.save(out/'validation.json',report);print(json.dumps(report))

def check_manual_fixture(summary,new_row):
    original=n.OUT;tmp_root=n.ROOT/'tmp';tmp_root.mkdir(exist_ok=True)
    fields=['mention_id','analysis_text_sha256','decision','canonical_entity_id','canonical_name','feature_type','review_notes']
    existing=n.old.read(original/'manual_gpt_decisions.csv')
    with tempfile.TemporaryDirectory(prefix='gpt_normalization_check_',dir=tmp_root) as temp:
        scratch=Path(temp).resolve();assert scratch.is_relative_to(tmp_root.resolve())
        try:
            n.OUT=scratch
            edit={'mention_id':new_row['mention_id'],'analysis_text_sha256':new_row['analysis_text_sha256'],'decision':'uncertain',
                'canonical_entity_id':'','canonical_name':'','feature_type':'','review_notes':'Disposable manual-uncertainty fixture.'}
            n.old.write(scratch/'manual_gpt_decisions.csv',[r for r in existing if r['mention_id']!=edit['mention_id']]+[edit],fields)
            before=(scratch/'manual_gpt_decisions.csv').read_bytes()
            with contextlib.redirect_stdout(io.StringIO()):n.run()
            after=json.loads((scratch/'summary.json').read_text(encoding='utf-8'))
            assert after['combined_accepted_occurrences']==summary['combined_accepted_occurrences']-1
            assert after['preserved_approved_occurrences']==11555
            assert (scratch/'manual_gpt_decisions.csv').read_bytes()==before
            edit['analysis_text_sha256']='0'*64;n.old.write(scratch/'manual_gpt_decisions.csv',[edit],fields)
            try:
                with contextlib.redirect_stdout(io.StringIO()):n.run()
            except ValueError as exc:assert 'Stale' in str(exc)
            else:raise AssertionError('Stale manual source accepted')
            edit['mention_id']='unknown_mention';n.old.write(scratch/'manual_gpt_decisions.csv',[edit],fields)
            try:
                with contextlib.redirect_stdout(io.StringIO()):n.run()
            except ValueError as exc:assert 'Unknown' in str(exc)
            else:raise AssertionError('Unknown manual ID accepted')
        finally:n.OUT=original

if __name__=='__main__':check()
