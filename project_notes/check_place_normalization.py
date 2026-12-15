"""Independent conservation and source-position checks for the place review."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'outputs/required_place_extraction/run_1c2104c601763763'
OUT=ROOT/'outputs/place_normalization/review_v1'
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def check():
    summary=json.loads((OUT/'summary.json').read_text(encoding='utf-8'))
    original=read(SOURCE/'place_mentions.csv');reviewed=read(OUT/'reviewed_mentions.csv')
    assert len(original)==21182 and len({r['mention_id'] for r in reviewed})==len(reviewed)
    assert hashlib.sha256((SOURCE/'place_mentions.csv').read_bytes()).hexdigest()==summary['raw_mentions_sha256']
    originals={r['mention_id']:r for r in original};models={r['mention_id']:r for r in reviewed if r['origin']=='model'}
    assert originals.keys()==models.keys()
    for key,old in originals.items():
        assert all(old[f]==models[key][f] for f in ['doc_id','raw_mention','start_char','end_char','analysis_text_sha256','source_context'])
    docs=read(SOURCE/'documents.csv');texts={}
    for d in docs:
        t=(ROOT/d['input_text_path']).read_text(encoding='utf-8');texts[d['doc_id']]=t
        assert hashlib.sha256(t.encode()).hexdigest()==d['input_sha256']
    active=defaultdict(list)
    for r in reviewed:
        start,end=int(r['start_char']),int(r['end_char']);assert texts[r['doc_id']][start:end]==r['raw_mention']
        if r['decision']=='approve':
            assert r['canonical_entity_id'] and r['canonical_name'] and '?' not in r['canonical_name']
            active[r['doc_id']].append((start,end,r['mention_id']))
        if r['decision']=='uncertain':assert not r['canonical_entity_id'],r['mention_id']
    for identifier,spans in active.items():
        spans.sort()
        for first,second in zip(spans,spans[1:]):assert first[1]<=second[0],(identifier,first,second)
    accepted=[r for r in reviewed if r['decision']=='approve']
    assert Counter(r['decision'] for r in reviewed)==summary['decisions']
    assert len(reviewed)==len(original)+summary['pilot_additions']+summary['split_components']
    canonical=read(OUT/'canonical_places.csv')
    assert {r['canonical_entity_id']:int(r['mentions']) for r in canonical}==Counter(r['canonical_entity_id'] for r in accepted)
    per_doc=read(OUT/'canonical_counts_per_document.csv')
    assert {(r['doc_id'],r['canonical_entity_id']):int(r['mention_count']) for r in per_doc}==Counter((r['doc_id'],r['canonical_entity_id']) for r in accepted)
    groups=read(SOURCE/'kde_group_coverage.csv');membership={i:g['group_id'] for g in groups for i in g['doc_ids'].split(';')}
    assert len(groups)==122 and len(membership)==574
    weights=read(OUT/'canonical_counts_per_kde_group.csv')
    assert {(r['group_id'],r['canonical_entity_id']):int(r['mention_count']) for r in weights}==Counter((membership[r['doc_id']],r['canonical_entity_id']) for r in accepted)
    selected={r['canonical_name'] for r in canonical}
    assert 'Bogotá' not in selected and 'Colombia' not in selected
    assert {'Zona T','Zona Rosa','Calle 72','Estación Calle 72 (TransMilenio)',
            'Museo Nacional de Colombia','Estación Museo Nacional (TransMilenio)',
            'Cerro de Monserrate','Basílica Santuario del Señor Caído de Monserrate',
            'Avenida Caracas','Caracas, Venezuela'}.issubset(selected)
    # Core examples have checked occurrence-level allocations, not just a name mapping.
    if not any(r['review_basis'].startswith('preserved_') for r in reviewed):
        c72=Counter(r['canonical_name'] for r in reviewed if r['origin']=='model' and r['name_for_review']=='Calle 72')
        assert c72=={'Calle 72':143,'Estación Calle 72 (TransMilenio)':49},c72
        museum=Counter(r['canonical_name'] for r in reviewed if r['origin']=='model' and r['name_for_review']=='Museo Nacional')
        assert museum=={'Museo Nacional de Colombia':6,'Estación Museo Nacional (TransMilenio)':46},museum
    additions=[r for r in reviewed if r['origin']=='pilot_addition']
    assert len(additions)==12 and any(r['doc_id']=='H006' and r['raw_mention']=='Northern Andes Mountains' for r in additions)
    before=read(OUT/'original_review_files/place_register.csv');after=read(SOURCE/'place_register.csv')
    editable={'review_decision','canonical_entity_id','canonical_name','feature_type','review_notes','needs_context_split'}
    assert len(before)==len(after)==2742
    for a,b in zip(before,after):assert all(a[k]==b[k] for k in a if k not in editable)
    result={'status':'passed','input_documents':574,'original_model_mentions_preserved':21182,
            'reviewed_records':len(reviewed),'accepted_mentions':len(accepted),'canonical_entities':len(canonical),
            'pilot_missing_mentions_added':12,'split_components':summary['split_components'],
            'checks':['input hashes','exact offsets','raw mention preservation','unique IDs','no accepted span overlap',
                      'counts reconcile by document/entity/KDE group','city/country excluded','street/station/site separation',
                      'Unicode names intact','non-review register fields preserved']}
    (OUT/'validation.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result))
if __name__=='__main__':check()
