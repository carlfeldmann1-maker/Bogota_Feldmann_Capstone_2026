"""Offline scope, provenance, manual-override and combined-count validation."""
from collections import Counter
import contextlib
import io
import json
import math
from pathlib import Path
import shutil
import tempfile
from shapely.geometry import Point, shape
from shapely.ops import transform
from pyproj import Transformer
import geocode_required_places as g
import resolve_area_mentions as a

def scope_case(root,text,expected):
    start=text.index(root);m={'start_char':str(start),'end_char':str(start+len(root)),'raw_mention':root}
    actual,reason=a.infer_scope(root,m,text,a.EXTRA_AREAS-set(a.LOCALITIES))
    assert actual==expected,(text,actual,expected)

def check_manual_overrides(summary,area,gazetteer):
    original=a.OUT;tmp_root=g.ROOT/'tmp';tmp_root.mkdir(exist_ok=True)
    existing=g.read(original/'manual_area_overrides.csv')
    def write_fixture(path,manual):
        g.write(path,[r for r in existing if r['mention_id']!=manual['mention_id']]+[manual],a.OVERRIDE_FIELDS)
    with tempfile.TemporaryDirectory(prefix='area_validation_',dir=tmp_root) as temp:
        # Verify the resolved cleanup path stays within the intended scratch root.
        temp_path=Path(temp).resolve();assert temp_path.is_relative_to(tmp_root.resolve())
        try:
            a.OUT=temp_path
            shutil.copytree(original/'lookups',temp_path/'lookups')
            shutil.copy2(original/'wikipedia_articles.json',temp_path/'wikipedia_articles.json')
            mention=next(r for r in area if r['source_canonical_name']=='Chapinero' and r['status']=='unresolved_scope')
            ref=next(e for e in gazetteer if e['root_name']=='Chapinero' and e['scope']=='locality')
            manual={'mention_id':mention['mention_id'],'analysis_text_sha256':mention['analysis_text_sha256'],
                'scope':'locality','gazetteer_entity_id':ref['gazetteer_entity_id'],'decision':'approve','notes':'Fixture explicit manual decision.'}
            write_fixture(temp_path/'manual_area_overrides.csv',manual)
            before=(temp_path/'manual_area_overrides.csv').read_bytes()
            with contextlib.redirect_stdout(io.StringIO()):a.run()
            after=json.loads((temp_path/'summary.json').read_text(encoding='utf-8'))
            assert after['combined_resolved_mentions']==summary['combined_resolved_mentions']+1
            assert (temp_path/'manual_area_overrides.csv').read_bytes()==before
            manual.update(decision='uncertain',notes='Fixture uncertainty must take precedence.')
            write_fixture(temp_path/'manual_area_overrides.csv',manual)
            with contextlib.redirect_stdout(io.StringIO()):a.run()
            after=json.loads((temp_path/'summary.json').read_text(encoding='utf-8'))
            assert after['combined_resolved_mentions']==summary['combined_resolved_mentions']
            # A manual withholding must also beat an existing approved canonical point.
            approved=next(r for r in g.read(original/'spatial_mentions.csv') if r['resolution_basis']=='canonical_geocoding')
            manual.update(mention_id=approved['mention_id'],analysis_text_sha256=approved['analysis_text_sha256'],
                          scope='',gazetteer_entity_id='',decision='uncertain',notes='Withhold an otherwise approved canonical point.')
            write_fixture(temp_path/'manual_area_overrides.csv',manual)
            with contextlib.redirect_stdout(io.StringIO()):a.run()
            after=json.loads((temp_path/'summary.json').read_text(encoding='utf-8'))
            assert after['combined_resolved_mentions']==summary['combined_resolved_mentions']-1
            manual.update(decision='approve',analysis_text_sha256='0'*64)
            write_fixture(temp_path/'manual_area_overrides.csv',manual)
            try:
                with contextlib.redirect_stdout(io.StringIO()):a.run()
            except ValueError as exc:assert 'Stale manual' in str(exc)
            else:raise AssertionError('Stale manual decision was silently applied')
        finally:a.OUT=original

def check():
    for root,text,expected in [
        ('Chapinero','I live in Chapinero.','locality'),
        ('Chapinero','I visit the locality of Chapinero.','locality'),
        ('Chapinero','I visit the neighborhood of Chapinero.','locality'),
        ('Chapinero','I visited the locality of Usaquén and then had dinner in Chapinero.','locality'),
        ('Chapinero','There are many neighborhoods within Chapinero.','locality'),
        ('Chapinero','I do not mean the locality of Chapinero.','ambiguous'),
        ('Chapinero','I visit neighborhoods like Teusaquillo, La Soledad, and Chapinero.','locality'),
        ('Chapinero','I visited Colegio Inglaterra Real de Chapinero.','ambiguous'),
        ('La Candelaria','I walk around the colonial streets of La Candelaria.','locality'),
        ('La Candelaria','I walk around the historic center of La Candelaria.','historic_area'),
        ('Usaquén','I visit Usaquén flea market.','specific_market'),
        ('Usaquén','I visit the old town of Usaquén.','neighborhood'),
        ('Chapinero','I visit UPZ Chapinero.','upz'),
        ('Chapinero Central','I visit Chapinero Central.','central_sector'),
        ('La Candelaria','The locality of La Candelaria is small.','locality'),
        ('Rosales','I crossed Quebrada Rosales.','ambiguous'),
    ]:scope_case(root,text,expected)
    for root in a.LOCALITIES:scope_case(root,'We visited '+root+'.','locality')
    summary=json.loads((a.OUT/'summary.json').read_text(encoding='utf-8'))
    for path,digest in summary['input_fingerprints'].items():assert g.sha((g.ROOT/path).read_bytes())==digest,'Stale area result: '+path
    original={m['mention_id']:m for m in g.read(g.INPUT/'reviewed_mentions.csv') if m['decision']=='approve'}
    spatial=g.read(a.OUT/'spatial_mentions.csv');area=g.read(a.OUT/'area_mention_decisions.csv');gazetteer=g.read(a.OUT/'gazetteer.csv')
    assert len(spatial)==len({r['mention_id'] for r in spatial})==len(original)==11555
    assert {r['mention_id'] for r in spatial}==set(original)
    refs={r['gazetteer_entity_id']:r for r in gazetteer};area_ids={r['mention_id']:r for r in area}
    forward=Transformer.from_crs(4326,32618,always_xy=True).transform
    backward=Transformer.from_crs(32618,4326,always_xy=True).transform
    locality_features=[f for f in json.loads((a.OUT/'gazetteer_geometries.geojson').read_text(encoding='utf-8'))['features'] if f['properties']['scope']=='locality']
    assert {f['properties']['root_name'] for f in locality_features}==set(a.LOCALITIES)
    for feature in locality_features:
        ref=feature['properties'];centroid=transform(backward,transform(forward,shape(feature['geometry'])).centroid)
        assert math.isclose(centroid.x,float(ref['longitude']),abs_tol=1e-10)
        assert math.isclose(centroid.y,float(ref['latitude']),abs_tol=1e-10)
    boundary=g.prepare_boundary(g.Client(False));texts={};resolved=[]
    docs={r['doc_id']:r for r in g.read(g.ROOT/'outputs/required_place_extraction/run_1c2104c601763763/documents.csv')}
    for r in spatial:
        m=original[r['mention_id']];assert r['doc_id']==m['doc_id'] and r['source_canonical_entity_id']==m['canonical_entity_id']
        assert all(r[k]==m[k] for k in ['raw_mention','start_char','end_char','analysis_text_sha256'])
        if r['doc_id'] not in texts:
            texts[r['doc_id']]=(g.ROOT/r['input_text_path']).read_text(encoding='utf-8')
            assert g.sha(texts[r['doc_id']].encode())==r['analysis_text_sha256']
        assert texts[r['doc_id']][int(r['start_char']):int(r['end_char'])]==r['raw_mention']
        for field in ['corpus','model_or_source','perspective','temperature','reasoning','repetition']:assert r[field]==docs[r['doc_id']][field]
        if r['spatial_status']=='approved_inside':
            lon,lat=float(r['longitude']),float(r['latitude']);assert math.isfinite(lon) and math.isfinite(lat) and boundary.covers(Point(lon,lat))
            resolved.append(r)
            if r['resolution_basis'] in {'occurrence_area_scope','manual_area_scope','locality_policy_area_scope'}:
                decision=area_ids[r['mention_id']];ref=refs[r['spatial_entity_id']]
                assert decision['status']=='resolved_inside' and decision['scope']==ref['scope']
                assert math.isclose(lon,float(ref['longitude']),abs_tol=1e-10) and math.isclose(lat,float(ref['latitude']),abs_tol=1e-10)
                if decision['scope']=='locality':
                    assert ref['point_method']=='projected_centroid_of_matched_area_geometry'
        else:assert not r['spatial_entity_id'] and not r['longitude'] and not r['latitude']
    for key,file in [('doc_id','spatial_counts_per_document.csv'),('group_id','spatial_counts_per_kde_group.csv')]:
        expected=Counter((r[key],r['spatial_entity_id']) for r in resolved)
        rows=g.read(a.OUT/file);actual={(r[key],r['spatial_entity_id']):int(r['mention_count']) for r in rows}
        assert actual==expected and sum(actual.values())==len(resolved)
    coverage=g.read(a.OUT/'spatial_group_coverage.csv');llm=[r for r in coverage if r['corpus']=='llm']
    assert len(llm)==112 and all(len(r['doc_ids'].split(';'))==5 for r in llm)
    assert sum(int(r['accepted_name_mentions']) for r in coverage)==len(spatial)
    assert sum(int(r['resolved_inside_mentions']) for r in coverage)==len(resolved)
    assert len(resolved)==summary['combined_resolved_mentions']==summary['canonical_only_resolved_mentions']+summary['resolved_area_mentions']
    paired=[e for e in gazetteer if e['root_name']=='Chapinero' and e['scope'] in {'locality','neighborhood'}]
    assert len(paired)==2 and paired[0]['gazetteer_entity_id']!=paired[1]['gazetteer_entity_id']
    check_manual_overrides(summary,area,gazetteer)
    report={'status':'passed','checked_at':g.now(),'accepted_mentions':len(spatial),'additional_area_mentions':summary['resolved_area_mentions'],
        'combined_inside_mentions':len(resolved),'llm_groups':112,'checks':['source fingerprints','all exact source spans','unique mention conservation',
        'all 20 locality defaults and independently recalculated polygon centroids','explicit smaller-area exceptions','embedded-name and negation handling','separate locality/neighborhood identities','inside-city coordinates',
        'original model/perspective/repetition metadata','combined document and group count conservation','manual decisions preserved and applied',
        'manual uncertainty takes precedence','stale manual source hash rejected','empty groups retained']}
    g.save(a.OUT/'validation.json',report);print(json.dumps(report))

if __name__=='__main__':check()
