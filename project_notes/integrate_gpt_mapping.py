"""Auditable GPT spatial handoff. Earlier reviewed layers remain unchanged."""
import argparse
from collections import Counter, defaultdict
import html
import json
from pathlib import Path
import re
from shapely.geometry import shape, Point, mapping
from shapely.ops import unary_union
from shapely import make_valid
import geocode_required_places as g
import normalize_required_places as n

SOURCE=g.ROOT/'outputs/place_normalization/gpt_integration_v1'
OUT=g.BASE/'gpt_integrated_v1'
PLAN=g.ROOT/'project_notes/gpt_mapping_review_plan.json'

def load():return json.loads(PLAN.read_text(encoding='utf-8'))

def fetch():
    OUT.mkdir(exist_ok=True); (OUT/'lookups').mkdir(exist_ok=True)
    plan=load();client=g.Client(True)
    for query in plan['queries']:
        path=OUT/'lookups'/(g.sha(query.encode())[:20]+'.json')
        if path.exists():continue
        deferred=OUT/'lookups'/(g.sha(query.encode())[:20]+'.error.json')
        if deferred.exists():continue
        try:
            data,key=client.get(g.ENDPOINT,{'q':query,'format':'jsonv2','polygon_geojson':1,'addressdetails':1,'extratags':1,'namedetails':1,'limit':8,'countrycodes':'co'},'nominatim')
        except Exception as exc:
            if (g.BASE/'service_halt.json').exists():raise
            g.save(deferred,{'query':query,'error':str(exc),'recorded_at':g.now(),'action':'Deferred without automatic retry; not a no-match result.'})
            print('Deferred: '+query,flush=True);continue
        g.save(path,{'query':query,'cache_key':key,'results':data})
        print(query+' : '+str(len(data)),flush=True)

def candidates():
    lookup={}
    for path in sorted((g.BASE/'entities').glob('*.json')):
        for c in json.loads(path.read_text(encoding='utf-8')).get('candidates',[]):lookup[c['candidate_id']]=c
    for path in sorted((OUT/'lookups').glob('*.json')):
        if path.name.endswith('.error.json'):continue
        for r in json.loads(path.read_text(encoding='utf-8'))['results']:
            cid=f"{r['osm_type']}/{r['osm_id']}"
            lookup[cid]={'candidate_id':cid,'provider_name':r.get('name',''),'display_name':r.get('display_name',''),
                'category':r.get('category',r.get('class','')),'type':r.get('type',''),'geometry':r['geojson'],
                'source_url':'https://www.openstreetmap.org/'+cid,'tags':r.get('extratags',{}),'address':r.get('address',{})}
    if (OUT/'overpass_candidates.json').exists():
        for c in json.loads((OUT/'overpass_candidates.json').read_text(encoding='utf-8')):lookup[c['candidate_id']]=c
    return lookup

def build():
    OUT.mkdir(exist_ok=True);plan=load();boundary=g.prepare_boundary(g.Client(False));pool=candidates()
    docs={r['doc_id']:r for r in g.read(SOURCE/'documents.csv')}
    groups=g.read(SOURCE/'group_coverage.csv');membership={d:r['group_id'] for r in groups for d in r['doc_ids'].split(';')}
    registry={r['canonical_entity_id']:r for r in g.read(SOURCE/'canonical_places.csv')}
    by_name={g.norm(r['canonical_name']):r for r in registry.values()}
    old={r['mention_id']:r for r in g.read(g.BASE/'area_resolution_v1/spatial_mentions.csv')}
    canonical={r['canonical_entity_id']:r for r in g.read(g.BASE/'geocode_review.csv')}
    gaz=g.read(g.BASE/'area_resolution_v1/gazetteer.csv')
    ls={r['mention_id']:r for r in g.read(g.BASE/'lourdes_salitre_v1/mention_references.csv')}
    refs={};geometry_features=[]
    for name,rule in plan['spatial_rules'].items():
        if rule.get('decision')!='approve':continue
        geom=unary_union([make_valid(shape(pool[c]['geometry'])) for c in rule['candidate_ids']])
        p=g.representative(mapping(geom),boundary,road_centroid=True)
        assert p['inside_boundary'],name
        refs[g.norm(name)]={'spatial_entity_id':'R_'+g.sha((name+'|'+str(rule['candidate_ids'])).encode())[:18],
            'spatial_name':name,'longitude':p['longitude'],'latitude':p['latitude'],
            'point_method':p['point_method'].replace('road','feature'),'source_url':';'.join(pool[c]['source_url'] for c in rule['candidate_ids']),
            'resolution_basis':'individual_identity_and_geometry_review','spatial_status':'approved_inside','geographic_review_reason':rule['reason']}
        if rule.get('proxy'):
            refs[g.norm(name)].update(point_method='projected_centroid_of_documented_internal_landmark_proxy',resolution_basis='documented_internal_landmark_proxy')
        geometry_features.append({'type':'Feature','properties':refs[g.norm(name)],'geometry':mapping(geom)})
    accepted=g.read(SOURCE/'combined_accepted_mentions.csv');audit=[];detection=[]
    # Every uncertain detection receives a persistent contextual disposition.
    for m in g.read(SOURCE/'reviewed_gpt_mentions.csv'):
        if m['decision']!='uncertain':continue
        rule=plan['detection_rules'].get(g.norm(m['name_for_review']),{})
        edit=plan.get('occurrence_rules',{}).get(m['mention_id'],rule)
        row={**m,'followup_decision':edit.get('decision','uncertain'),'followup_reason':edit.get('reason','Retained: no unique site/branch or reliable extent established by the available context.'),
            'resolved_canonical_name':edit.get('canonical_name',''),'followup_basis':'assistant_context_review'}
        detection.append(row)
        if edit.get('decision')!='approve':continue
        name=edit['canonical_name'];kind=edit.get('feature_type','named_geographic_feature')
        ref=by_name.get(g.norm(name));pid=ref['canonical_entity_id'] if ref else n.identity(name,kind)
        overlaps=[r for r in accepted if r['doc_id']==m['doc_id'] and int(r['start_char'])<int(m['end_char']) and int(m['start_char'])<int(r['end_char'])]
        assert not overlaps,('overlapping followup',m['mention_id'])
        accepted.append({**m,'canonical_entity_id':pid,'canonical_name':ref['canonical_name'] if ref else name,
            'feature_type':ref['feature_type'] if ref else kind,'review_reason':edit['reason'],'review_basis':'contextual_detection_followup',
            'integration_origin':'resolved_detection_followup','gpt_support_mention_ids':m['mention_id']})
    area_by_pid=defaultdict(list)
    for r in old.values():
        if r['spatial_status']=='approved_inside':area_by_pid[r['source_canonical_entity_id']].append(r)
    for m in accepted:
        d=docs[m['doc_id']];name=m['canonical_name'];key=g.norm(name);pid=m['canonical_entity_id']
        row={**m,'group_id':membership[m['doc_id']],**{k:d[k] for k in ['corpus','model_or_source','perspective','temperature','reasoning','repetition']},
            'description_source_url':d['source_url'],'description_source_locator':d['source_locator'],
            'source_canonical_entity_id':pid,'source_canonical_name':name,'spatial_status':'unresolved','spatial_entity_id':'','spatial_name':'',
            'longitude':'','latitude':'','point_method':'','source_url':'','resolution_basis':'no_verified_reference','geographic_review_reason':''}
        if m['mention_id'] in old:
            p=old[m['mention_id']]
            for k in ['spatial_status','spatial_entity_id','spatial_name','longitude','latitude','point_method','source_url','resolution_basis']:row[k]=p[k]
        elif pid in canonical and canonical[pid]['status']=='approved_inside':
            p=canonical[pid];row.update(spatial_status='approved_inside',spatial_entity_id=pid,spatial_name=name,resolution_basis='existing_approved_canonical_reference')
            for k in ['longitude','latitude','point_method','source_url']:row[k]=p[k]
        elif pid in canonical and canonical[pid]['status'] in {'approved_identity_outside_boundary','excluded_nonstudy_country'}:
            row.update(spatial_status='excluded_outside_study',resolution_basis='existing_verified_outside_identity')
        else:
            # Reuse area policies only where a single spatial interpretation is
            # supported AND the same locality/context logic still selects it.
            import resolve_area_mentions as a
            root=a.root_name(name)
            options=[r for r in gaz if g.norm(r['root_name'])==g.norm(root)]
            if options:
                text=(g.ROOT/m['input_text_path']).read_text(encoding='utf-8')
                scope,reason=a.infer_scope(root,m,text,a.EXTRA_AREAS-set(a.LOCALITIES))
                match=[r for r in options if r['scope']==scope]
                if len(match)==1:
                    p=match[0];row.update(spatial_status='approved_inside',spatial_entity_id=p['gazetteer_entity_id'],spatial_name=p['spatial_name'],resolution_basis='existing_area_policy_reapplied_to_source_context',geographic_review_reason=reason)
                    for k in ['longitude','latitude','point_method','source_url']:row[k]=p[k]
        if m['mention_id'] in ls:
            p=ls[m['mention_id']];row.update(spatial_status='approved_inside',spatial_entity_id=p['reference_id'],spatial_name=p['reference_name'],resolution_basis='reviewed_lourdes_salitre_occurrence_proxy',geographic_review_reason=p['reason'],source_url=p['source_urls'])
            for k in ['longitude','latitude','point_method']:row[k]=p[k]
        # Explicit new review applies only to unresolved rows, preserving earlier
        # accepted area exceptions and every previously approved coordinate.
        required=plan['spatial_rules'].get(name,{}).get('required_context')
        context_eligible=not required or required in m['source_context']
        if row['spatial_status']=='unresolved' and key in refs and context_eligible and row['resolution_basis']!='manual_spatial_uncertainty':row.update(refs[key])
        if row['spatial_status']=='unresolved' and row['resolution_basis']!='manual_spatial_uncertainty':
            alias=plan.get('spatial_aliases',{}).get(key)
            target=alias['target'] if alias else name
            cp=[p for p in canonical.values() if g.norm(p['canonical_name'])==g.norm(target) and p['status']=='approved_inside']
            unique={(p['longitude'],p['latitude']) for p in cp}
            if len(unique)==1:
                p=cp[0];row.update(spatial_status='approved_inside',spatial_entity_id=p['canonical_entity_id'],spatial_name=p['canonical_name'],resolution_basis='explicit_spatial_alias' if alias else 'same_named_verified_identity',geographic_review_reason=alias['reason'] if alias else 'Exact same normalized canonical name and unique approved geographic reference.')
                for k in ['longitude','latitude','point_method','source_url']:row[k]=p[k]
            elif g.norm(target) in refs and context_eligible:
                row.update(refs[g.norm(target)])
                if alias:row.update(resolution_basis='explicit_spatial_alias',geographic_review_reason=alias['reason'])
            else:
                import resolve_area_mentions as a
                root=a.root_name(target);options=[r for r in gaz if g.norm(r['root_name'])==g.norm(root)]
                if options:
                    text=(g.ROOT/m['input_text_path']).read_text(encoding='utf-8')
                    scope,reason=a.infer_scope(root,m,text,a.EXTRA_AREAS-set(a.LOCALITIES))
                    match=[r for r in options if r['scope']==scope]
                    if len(match)==1:
                        p=match[0];row.update(spatial_status='approved_inside',spatial_entity_id=p['gazetteer_entity_id'],spatial_name=p['spatial_name'],resolution_basis='verified_area_policy_for_previously_unresolved_mention',geographic_review_reason=reason)
                        for k in ['longitude','latitude','point_method','source_url']:row[k]=p[k]
        if row['spatial_status']=='unresolved' and key in plan.get('outside_names',{}):
            row.update(spatial_status='excluded_outside_study',resolution_basis='contextual_outside_study_identity',geographic_review_reason=plan['outside_names'][key])
        if row['spatial_status']=='unresolved' and m['feature_type'] in {'country_or_territory','continent'}:
            row.update(spatial_status='excluded_outside_study',resolution_basis='nonlocal_country_or_continent',geographic_review_reason='Geographic identity is a country/continent, not a local feature within the city study boundary.')
        specific=plan.get('mention_spatial_rules',{}).get(m['mention_id'])
        if specific and row['spatial_status']=='unresolved' and row['resolution_basis']!='manual_spatial_uncertainty':
            assert specific['analysis_text_sha256']==m['analysis_text_sha256']
            row.update(refs[g.norm(specific['reference'])]);row.update(resolution_basis='occurrence_context_disambiguated_site',geographic_review_reason=specific['reason'])
        broad=plan.get('broad_region_exclusions',{}).get(pid)
        if broad:
            assert row['spatial_status'] in {'unresolved','excluded_broad_region'}, 'Policy would overwrite an established geographic decision'
            row.update(spatial_status='excluded_broad_region',resolution_basis='user_requested_broad_region_kde_exclusion',
                geographic_review_reason=broad['reason'])
        if row['spatial_status']=='unresolved':
            kind=m['feature_type'];nk=g.norm(name)
            if kind.startswith('historical') or any(w in nk for w in ['new granada','gran colombia','bacata']):category='historical_identity_or_extent'
            elif '#' in name or re.match(r'^(calle|carrera|cra |cl |transversal|diagonal|avenida|autopista|dg |ak )',nk) or kind in {'road','address'}:category='address_or_road_extent'
            elif 'univers' in nk or 'campus' in kind:category='campus_or_institution_site'
            elif kind in {'plateau','mountain_range','mountain','metropolitan_area','geographic_region','railway'} or any(w in nk for w in ['andes','plateau','savannah','altiplano','sabana','cordillera']):category='broad_geographic_extent'
            elif kind in {'neighborhood','neighborhood_area','administrative_area','urban_area'}:category='area_identity_or_extent'
            else:category='specific_site_or_branch'
            row['unresolved_category']=category
            if not row['geographic_review_reason']:row['geographic_review_reason']='Retained unresolved after integration and finite candidate review: '+category.replace('_',' ')+'. No reliable unique coordinate assigned.'
        else:row['unresolved_category']=''
        row['uses_operational_proxy']=any(w in row['point_method'] for w in ['proxy','landmark','published_area']) or 'lourdes_salitre' in row['resolution_basis']
        audit.append(row)
    fields=list(dict.fromkeys(k for row in audit for k in row))
    g.write(OUT/'spatial_mentions.csv',audit,fields)
    g.write(OUT/'accepted_mentions.csv',accepted,list(dict.fromkeys(k for row in accepted for k in row)))
    g.write(OUT/'detection_followup.csv',detection,list(dict.fromkeys(k for row in detection for k in row)))
    resolved=[r for r in audit if r['spatial_status']=='approved_inside']
    for key,file in [('doc_id','spatial_counts_per_document.csv'),('group_id','spatial_counts_per_kde_group.csv')]:
        buckets=defaultdict(list)
        for r in resolved:buckets[(r[key],r['spatial_entity_id'])].append(r)
        counts=[{key:k,'spatial_entity_id':sid,'spatial_name':ms[0]['spatial_name'],'mention_count':len(ms),**{f:ms[0][f] for f in ['longitude','latitude','point_method','source_url']}} for (k,sid),ms in sorted(buckets.items())]
        g.write(OUT/file,counts,[key,'spatial_entity_id','spatial_name','mention_count','longitude','latitude','point_method','source_url'])
    coverage=[]
    for group in groups:
        rs=[r for r in audit if r['group_id']==group['group_id']];cs=Counter(r['spatial_status'] for r in rs)
        coverage.append({**{k:v for k,v in group.items() if k not in {'geocoded','normalized_mentions','coordinates_recomputed'}},
            'accepted_mentions':len(rs),'approved_inside':cs['approved_inside'],'unresolved':cs['unresolved'],'outside_study':cs['excluded_outside_study'],
            'broad_region_excluded':cs['excluded_broad_region'],
            'inside_percent_of_all_accepted':round(100*cs['approved_inside']/len(rs),2) if rs else '',
            'unique_spatial_points':len({(r['longitude'],r['latitude']) for r in rs if r['spatial_status']=='approved_inside'})})
    g.write(OUT/'group_coverage.csv',coverage,list(coverage[0]))
    g.write(OUT/'excluded_broad_region_mentions.csv',[r for r in audit if r['spatial_status']=='excluded_broad_region'],fields)
    unresolved=[r for r in audit if r['spatial_status']=='unresolved']
    g.write(OUT/'unresolved_spatial_mentions.csv',unresolved,fields)
    issues=defaultdict(list)
    for r in unresolved:issues[(r['canonical_entity_id'],r['canonical_name'])].append(r)
    priorities=[{'canonical_entity_id':pid,'canonical_name':name,'mentions':len(rs),'reason':rs[0]['geographic_review_reason'] or rs[0]['resolution_basis'],'example_context':rs[0]['source_context']} for (pid,name),rs in sorted(issues.items(),key=lambda x:-len(x[1]))]
    g.write(OUT/'unresolved_places.csv',priorities,['canonical_entity_id','canonical_name','mentions','reason','example_context'])
    g.save(OUT/'new_reference_geometries.geojson',{'type':'FeatureCollection','features':geometry_features})
    g.write(OUT/'documents.csv',list(docs.values()),list(next(iter(docs.values()))))
    statuses=Counter(r['spatial_status'] for r in audit)
    summary={'processed_at':g.now(),'accepted_mentions':len(audit),'original_integrated_mentions':11908,'newly_accepted_detection_mentions':len(accepted)-11908,
        'spatial_statuses':dict(statuses),'inside_percent_of_all_accepted':round(100*len(resolved)/len(audit),2),
        'detection_followup_decisions':dict(Counter(r['followup_decision'] for r in detection)),
        'previously_mapped_mentions_preserved':sum(r['spatial_status']=='approved_inside' for r in old.values()),
        'previously_unresolved_old_mentions_now_mapped':sum(r['mention_id'] in old and old[r['mention_id']]['spatial_status']=='unresolved' and r['spatial_status']=='approved_inside' for r in audit),
        'gpt_addition_mentions_mapped':sum(r['mention_id'] not in old and r['spatial_status']=='approved_inside' for r in audit),
        'unresolved_categories':dict(Counter(r['unresolved_category'] for r in unresolved)),
        'mapped_mentions_using_operational_proxies':sum(r['uses_operational_proxy'] for r in resolved),
        'mapped_mentions_without_operational_proxies':sum(not r['uses_operational_proxy'] for r in resolved),
        'mapped_spatial_identities':len({r['spatial_entity_id'] for r in resolved}),
        'llm_groups':sum(r['corpus']=='llm' for r in groups),'human_groups':sum(r['corpus']=='human' for r in groups),
        'input_fingerprints':{str(p.relative_to(g.ROOT)):g.sha(p.read_bytes()) for p in [SOURCE/'combined_accepted_mentions.csv',SOURCE/'reviewed_gpt_mentions.csv',SOURCE/'documents.csv',SOURCE/'group_coverage.csv',g.BASE/'area_resolution_v1/spatial_mentions.csv',g.BASE/'area_resolution_v1/gazetteer.csv',g.BASE/'geocode_review.csv',g.BASE/'bogota_boundary.geojson',g.BASE/'lourdes_salitre_v1/mention_references.csv',PLAN,Path(__file__)]+sorted((OUT/'lookups').glob('*.json'))+([OUT/'overpass_candidates.json',OUT/'overpass_features.json'] if (OUT/'overpass_candidates.json').exists() else [])+sorted((g.BASE/'entities').glob('*.json'))},
        'limitations':['No independent accuracy evaluation.','Outside-city references remain in accepted linguistic data but do not enter city KDE.','User-excluded broad regional references remain in linguistic counts and are separate from outside-city places and unresolved cases.','Area and parent-site proxies are labelled; no invented exact branch locations.','Old frozen normalization decisions are preserved; detection follow-up is a separately auditable layer.','KDE parameter selection and final maps remain pending.']}
    g.save(OUT/'summary.json',summary)
    blocks=['<!doctype html><meta charset="utf-8"><title>Integrated GPT mapping review</title><style>body{font:16px/1.5 system-ui;background:white;color:#172f40;margin:30px}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccd6de;padding:9px;text-align:left}th{background:#e8eff6}details{max-width:750px}</style><h1>Integrated GPT mapping review</h1>', '<pre>'+html.escape(json.dumps({k:v for k,v in summary.items() if k!='input_fingerprints'},indent=2))+'</pre>', '<h2>Remaining geographic references</h2><table><tr><th>Place</th><th>Mentions</th><th>Source context</th></tr>']
    for r in priorities:blocks.append('<tr><td>'+html.escape(r['canonical_name'])+'</td><td>'+str(r['mentions'])+'</td><td><details><summary>Read context</summary>'+html.escape(r['example_context'])+'</details></td></tr>')
    blocks.append('</table>');(OUT/'review.html').write_text(''.join(blocks),encoding='utf-8')
    (OUT/'README.md').write_text('# Integrated spatial inputs\n\nUse spatial_mentions.csv for occurrence-level provenance and spatial_counts_per_kde_group.csv for mapping. Only approved_inside rows enter counts. group_coverage.csv retains all 112 LLM and 10 human groups, including empty groups.\n\nGeneral Andes and Sabana de Bogota references are excluded from city KDE under the user-requested broad-region policy. They remain in accepted_mentions.csv and the original place/frequency registers. excluded_broad_region_mentions.csv retains exact occurrence provenance. This exclusion is separate from outside-city places and genuinely unresolved references; group_coverage.csv reports broad_region_excluded separately. Specific local hills and named city features remain eligible.\n\nThe 11,908 previous accepted linguistic mentions are preserved. detection_followup.csv records every reconsidered uncertainty. Earlier reviewed coordinates and occurrence exceptions take precedence. New geometry choices and reasons are in project_notes/gpt_mapping_review_plan.json. Lourdes/Salitre are operational proxies. Outside-city and unresolved mentions remain in the audits. No missing coordinate is replaced with the city centre.\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k!='input_fingerprints'},ensure_ascii=True),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--fetch',action='store_true');args=parser.parse_args()
    if args.fetch:fetch()
    else:build()
