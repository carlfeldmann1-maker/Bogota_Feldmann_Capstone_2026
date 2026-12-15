"""User-authorized best-fit georeferencing, separate from verified references."""
from collections import Counter,defaultdict
from difflib import SequenceMatcher
import html,json,re,sqlite3
from pathlib import Path
from shapely.geometry import Point,shape,mapping
from shapely.ops import transform,unary_union,nearest_points
from pyproj import Transformer
import geocode_required_places as g
import normalize_required_places as n
import integrate_gpt_mapping as previous
import import_local_osm_roads as roads

OUT=g.BASE/'best_fit_v1'
PLAN=g.ROOT/'project_notes/best_fit_place_plan.json'
FORWARD=Transformer.from_crs(4326,32618,always_xy=True).transform
BACK=Transformer.from_crs(32618,4326,always_xy=True).transform
STOP=set('the of de del la las el los en in bogota colombia a and y centre centro site campus universidad university museo museum hotel hostel hostal restaurante restaurant church iglesia avenida calle carrera library biblioteca building edificio'.split())
WORDS={'gold':'oro','military':'militar','national':'nacional','independence':'independencia','modern':'moderno','art':'arte','arts':'artes','natural':'naturales','history':'historia','children':'ninos','childrens':'ninos','theater':'teatro','theatre':'teatro','coliseum':'coliseo','aquatic':'acuatico','palace':'palacio','sports':'deportes','stadium':'estadio','geological':'geologico','archaeological':'arqueologico','archeological':'arqueologico','colonial':'colonial','square':'plaza','saint':'san','our':'nuestra','lady':'senora','holy':'santa','public':'publica','district':'distrital','botanical':'botanico','observatory':'observatorio','astronomical':'astronomico','british':'britanico','french':'francesa','alliance':'alianza','temple':'templo','planetarium':'planetario'}

def tokens(name):return {WORDS.get(w,w) for w in g.norm(name).split() if w not in STOP}
def key(name):return ' '.join(sorted(tokens(name)))
def name_score(name,candidate):
    a,b=tokens(name),tokens(candidate)
    if not a or not b:return 0
    if g.norm(name)==g.norm(candidate) or a==b:return 1.0
    overlap=len(a&b)/max(len(a),len(b))
    if not a&b:return 0
    return max(overlap,SequenceMatcher(None,key(name),key(candidate)).ratio()*0.88)

def address_parts(name):
    raw=re.sub(r'\bN(?:o\b|[º°])\.?\s*','#',name,flags=re.I)
    raw=re.sub(r'(\d+)\s*S\b',r'\1 Sur',raw,flags=re.I)
    raw=raw.replace('º','').replace('ª','').replace('°','')
    text=g.norm(raw)
    text=re.sub(r'^(?:av |ave |avenida )(?=(?:calle|carrera) )','',text)
    text=re.sub(r'^(?:cra|kr|cr|carretera)\s*','carrera ',text)
    text=re.sub(r'^(?:cl|cll)\s*','calle ',text)
    text=re.sub(r'^(?:transv|tv|transfersal)\s*','transversal ',text)
    text=re.sub(r'^dg\s*','diagonal ',text)
    text=re.sub(r'^(?:av|avenida)\s+19\b','carrera 19',text)
    text=re.sub(r'^(?:av|avenida)\s+82\b','calle 82',text)
    m=re.match(r'^(calle|carrera|transversal|diagonal)\s*(\d+)(?:\s*([a-z])\b)?(?:\s+(sur|este))?',text)
    if not m:return None
    main=roads.name_key(m[1]+' '+m[2]+(m[3] or '')+(' '+m[4] if m[4] else ''))
    rest=raw
    split=re.split(r'#|\bNo(?:\.|\b)\s*|\bN[º°.]\s*|\bcon\s+',rest,flags=re.I)
    tail=split[1] if len(split)>1 else ''
    if not tail:
        rm=re.match(r'^(?:[A-Za-z. ]+)\s*\d+\s*[A-Za-z]?\s+(\d+[A-Za-z]?\s*[-–]\s*\d+)',raw)
        if rm:tail=rm[1]
    cross=re.match(r'\s*(\d+)\s*([a-zA-Z]?)(?:\s*[-–]\s*(\d+))?',tail)
    secondary=roads.name_key(('carrera' if m[1] in {'calle','diagonal'} else 'calle')+' '+cross[1]+cross[2]) if cross else None
    return main,secondary

def load_roads(required):
    groups=defaultdict(list)
    connection=sqlite3.connect(roads.SOURCE.resolve().as_uri()+'?mode=ro',uri=True)
    table,col,_,srs=connection.execute('select table_name,column_name,geometry_type_name,srs_id from gpkg_geometry_columns').fetchone()
    columns={r[1] for r in connection.execute('pragma table_info('+roads.identifier(table)+')')}
    names=[f for f in roads.FIELDS if f in columns]
    sql='select '+','.join(roads.identifier(f) for f in [col]+names)+' from '+roads.identifier(table)
    for blob,*values in connection.execute(sql):
        hits={roads.name_key(s) for v in values if v for s in str(v).split(';')}&required
        if not hits:continue
        geom=roads.gpkg_geometry(blob,srs)
        if geom is None or geom.is_empty:continue
        if srs!=4326:geom=transform(Transformer.from_crs(srs,4326,always_xy=True).transform,geom)
        projected=transform(FORWARD,geom)
        for hit in hits:groups[hit].append(projected)
    connection.close()
    return {k:unary_union(v) for k,v in groups.items()}

def run():
    OUT.mkdir(exist_ok=True);plan=json.loads(PLAN.read_text(encoding='utf-8'))
    rows=g.read(previous.OUT/'spatial_mentions.csv');old_count=len(rows)
    preserved_non_targets={r['mention_id'] for r in rows if r['spatial_status']!='unresolved'}
    docs={r['doc_id']:r for r in g.read(previous.OUT/'documents.csv')}
    group_source=g.read(previous.OUT/'group_coverage.csv');membership={d:r['group_id'] for r in group_source for d in r['doc_ids'].split(';')}
    texts={d:(g.ROOT/r['input_text_path']).read_text(encoding='utf-8') for d,r in docs.items()}
    for d,r in docs.items():assert g.sha(texts[d].encode())==r['input_sha256']
    detections=[]
    for m in g.read(previous.OUT/'detection_followup.csv'):
        if m['followup_decision']!='uncertain':continue
        edit=plan.get('detection_rules',{}).get(g.norm(m['raw_mention']),{})
        name=edit.get('name',m['raw_mention']);kind=edit.get('kind','named_geographic_feature_type_pending')
        if g.norm(m['raw_mention'])=='paramo':
            prior=texts[m['doc_id']][max(0,int(m['start_char'])-500):int(m['start_char'])]
            parks=re.findall(r'Parque\s+Nacional(?:\s+Natural)?\s+(Sumapaz|Chingaza)',prior,re.I)
            if parks:name='Parque Nacional Natural Chingaza' if parks[-1].lower()=='chingaza' else 'Parque Nacional Sumapaz'
        pid=n.identity(name,kind)
        d=docs[m['doc_id']]
        row={**m,'canonical_entity_id':pid,'canonical_name':name,'feature_type':kind,'source_canonical_entity_id':pid,'source_canonical_name':name,
            'group_id':membership[m['doc_id']],**{k:d[k] for k in ['corpus','model_or_source','perspective','temperature','reasoning','repetition']},
            'description_source_url':d['source_url'],'description_source_locator':d['source_locator'],
            'spatial_status':'unresolved','spatial_entity_id':'','spatial_name':'','longitude':'','latitude':'','point_method':'','source_url':'',
            'resolution_basis':'user_authorized_detection_best_fit','geographic_review_reason':'','unresolved_category':'','uses_operational_proxy':'False',
            'best_fit_detection_origin':'previously_uncertain_gpt'}
        if edit.get('decision')=='reject':row.update(spatial_status='excluded_nonspecific_detection',geographic_review_reason=edit['reason'])
        elif edit.get('decision')=='broad':row.update(spatial_status='excluded_broad_region',geographic_review_reason=edit['reason'])
        detections.append(row)
    # No earlier accepted source span may be duplicated by a reconsidered detection.
    for r in detections:
        overlaps=[m for m in rows if m['doc_id']==r['doc_id'] and int(m['start_char'])<int(r['end_char']) and int(r['start_char'])<int(m['end_char'])]
        assert not overlaps,r['mention_id']
    rows+=detections
    pool=previous.candidates()
    if (g.BASE/'eje_ambiental_v1/overpass_candidates.json').exists():
        for c in json.loads((g.BASE/'eje_ambiental_v1/overpass_candidates.json').read_text(encoding='utf-8')):pool.setdefault(c['candidate_id'],c)
    for file in plan.get('supplementary_candidates',[]):
        for c in json.loads((g.ROOT/file).read_text(encoding='utf-8')):pool[c['candidate_id']]=c
    boundary=g.prepare_boundary(g.Client(False))
    own=defaultdict(list)
    for path in (g.BASE/'entities').glob('*.json'):
        record=json.loads(path.read_text(encoding='utf-8'))
        for c in record.get('candidates',[]):own[record['canonical_entity_id']].append(c['candidate_id'])
    known=defaultdict(list)
    for r in rows:
        if r['spatial_status']=='approved_inside':known[g.norm(r['canonical_name'])].append(r)
    for r in rows:
        r.update(best_fit_confidence='previous_review' if r['spatial_status']=='approved_inside' else '',best_fit_basis='',interpreted_place_name=r['canonical_name'],chosen_candidate_id='',mapping_included=r['spatial_status']=='approved_inside')
    def contextual_address(r):
        addr=address_parts(r['canonical_name'])
        if addr and not addr[1]:
            expanded=texts[r['doc_id']][int(r['start_char']):int(r['end_char'])+70]
            full=address_parts(expanded)
            if full and full[1]:return full
        return addr
    required=set()
    for r in rows:
        if r['spatial_status']=='unresolved':
            addr=contextual_address(r)
            if addr:required.update(k for k in addr if k)
            rule=plan.get('place_rules',{}).get(g.norm(r['canonical_name']),{})
            required.update(roads.name_key(k) for k in rule.get('junction',[]))
    road_geoms=load_roads(required)
    for c in pool.values():
        if not c['candidate_id'].startswith('local_osm_road_union/'):continue
        roadkey=roads.name_key(c.get('provider_name',''))
        if roadkey in required and roadkey not in road_geoms:road_geoms[roadkey]=transform(FORWARD,shape(c['geometry']))
    grouped_candidates=defaultdict(list)
    for c in pool.values():
        for t in tokens(c.get('provider_name','')):grouped_candidates[t].append(c['candidate_id'])
    def assign(r,p,name,basis,confidence,cid='',method=None):
        if not boundary.covers(Point(float(p['longitude']),float(p['latitude']))):
            r.update(spatial_status='excluded_outside_study',mapping_included=False,best_fit_basis=basis,best_fit_confidence=confidence,interpreted_place_name=name,chosen_candidate_id=cid);return
        sid=('BF_'+g.sha(cid.encode())[:18]) if cid else p.get('spatial_entity_id','BF_'+g.sha((name+'|'+str(p['longitude'])+'|'+str(p['latitude'])).encode())[:18])
        r.update(spatial_status='assigned_inside_best_fit',mapping_included=True,spatial_entity_id=sid,spatial_name=name,
            longitude=p['longitude'],latitude=p['latitude'],source_url=p['source_url'],point_method=method or p['point_method'],
            resolution_basis='user_authorized_best_fit',best_fit_basis=basis,best_fit_confidence=confidence,
            interpreted_place_name=name,chosen_candidate_id=cid,uses_operational_proxy='True',unresolved_category='',geographic_review_reason=basis)
    def geometry_assignment(r,c,name,basis,confidence):
        p=g.representative(c['geometry'],boundary,road_centroid=True);p['source_url']=c['source_url']
        assign(r,p,name,basis,confidence,c['candidate_id'],p['point_method'].replace('road','feature'))
    for r in rows:
        if r['spatial_status']!='unresolved':continue
        name=r['canonical_name'];nk=g.norm(name);rule=plan.get('place_rules',{}).get(nk,{})
        if rule.get('decision') in {'broad','outside','reject'}:
            r.update(spatial_status={'broad':'excluded_broad_region','outside':'excluded_outside_study','reject':'excluded_nonspecific_detection'}[rule['decision']],best_fit_basis=rule['reason'],interpreted_place_name=rule.get('name',name),geographic_review_reason=rule['reason']);continue
        alias=rule.get('alias',name);r['interpreted_place_name']=alias
        if rule.get('candidate_id'):
            c=pool[rule['candidate_id']];geometry_assignment(r,c,alias,rule['reason'],'medium');continue
        if rule.get('junction'):continue
        matches=known.get(g.norm(alias),[])
        if matches:
            variants=Counter((m['spatial_entity_id'],m['longitude'],m['latitude']) for m in matches)
            chosen=variants.most_common(1)[0][0]
            p=next(m for m in matches if (m['spatial_entity_id'],m['longitude'],m['latitude'])==chosen)
            assign(r,p,alias,'Documented parent-site/area proxy under user best-fit instruction.' if rule.get('proxy') else 'Most common previously reviewed reference for the explicitly matched place/alias; user authorizes primary-site interpretation.','low' if rule.get('proxy') else 'medium',method='best_fit_parent_site_proxy' if rule.get('proxy') else None);continue
        if r['feature_type'].startswith('historical') or nk in plan.get('broad_names',[]):
            r.update(spatial_status='excluded_broad_region',best_fit_basis='Historical/regional referent identified; no single local city footprint. Kept in entity counts, not placed at a fabricated city point.',geographic_review_reason='Historical/regional reference without a meaningful unique city-scale point.');continue
        if address_parts(name):continue
        ids=set(own.get(r['canonical_entity_id'],[]))
        for t in tokens(alias):ids.update(grouped_candidates.get(t,[]))
        proposals=[]
        for cid in ids:
            if cid in rule.get('exclude_candidate_ids',[]):continue
            c=pool[cid];score=name_score(alias,c.get('provider_name',''))
            if score<0.66:continue
            kind=rule.get('kind',r['feature_type']);cat,typ=c.get('category',''),c.get('type','')
            tags=c.get('tags') or {}
            cname=g.norm(c.get('provider_name',''))
            if cat=='highway' or typ in {'bus_stop','stop_position','charging_station','parking','bicycle_parking'}:continue
            if tags.get('public_transport') in {'stop_position','platform'} or tags.get('highway')=='bus_stop':continue
            if kind=='lodging' and typ in {'university','school','college','bank','clothes','apartments'}:continue
            if kind in {'shopping_centre','park','nightclub','church'}:
                allowed={'shopping_centre':{'mall','retail','commercial'},'park':{'park','garden','recreation_ground'},'nightclub':{'nightclub','bar','pub','restaurant'},'church':{'place_of_worship','church','cathedral'}}[kind]
                if typ not in allowed:continue
            if kind in {'neighborhood','neighborhood_area','urban_area'} and tags.get('residential') in {'condominium','apartments'}:continue
            if kind=='transport_station' and not (typ in {'bus_station','station','halt','terminal'}):continue
            if kind in {'neighborhood','neighborhood_area','urban_area','administrative_area'} and not(cat in {'place','boundary','landuse'}):continue
            if kind in {'lodging','restaurant','cafe','museum','church','library','university_site','university_campus'}:
                expected={'lodging':{'hotel','hostel','guest_house','apartments'},'restaurant':{'restaurant','cafe'},'cafe':{'cafe'},'museum':{'museum','arts_centre'},'church':{'place_of_worship','church','cathedral'},'library':{'library'},'university_site':{'university','college'},'university_campus':{'university','college'}}[kind]
                if typ in expected:score+=0.16
                elif cat not in {'building','landuse'}:score-=0.3
            if cat=='boundary' and kind not in {'administrative_area','neighborhood','neighborhood_area','urban_area'}:score-=0.3
            if typ in {'neighbourhood','suburb','quarter','city','town','village'} and kind not in {'neighborhood','neighborhood_area','urban_area','administrative_area','city','settlement','named_geographic_feature_type_pending'}:score-=0.2
            # Full-source context can distinguish a northern campus or a venue branch.
            for field in ['addr:street','addr:housenumber','operator','alt_name']:
                tag=str((c.get('tags') or {}).get(field,''))
                if tag and g.norm(tag) in g.norm(r['source_context']):score+=0.08
            if cid in own.get(r['canonical_entity_id'],[]):score+=0.03
            if score>=0.78:proposals.append((score,cid))
        if proposals:
            proposals.sort(reverse=True);score,cid=proposals[0];c=pool[cid]
            geometry_assignment(r,c,c['provider_name'],'Highest compatible saved name/type candidate; primary site/branch selected under user best-fit instruction. This is an inferred identity, not independently verified.','medium' if score>=1 else 'low')
    # Exact street/cross-street proximity, not a whole-road centroid, for addresses.
    for r in rows:
        if r['spatial_status']!='unresolved':continue
        rule=plan.get('place_rules',{}).get(g.norm(r['canonical_name']),{})
        addr=tuple(roads.name_key(k) for k in rule['junction']) if rule.get('junction') else contextual_address(r)
        if not addr:continue
        main,cross=addr
        if main in road_geoms and cross in road_geoms:
            a,b=nearest_points(road_geoms[main],road_geoms[cross]);dist=a.distance(b)
            if dist<=60:
                p=transform(BACK,Point((a.x+b.x)/2,(a.y+b.y)/2))
                if boundary.covers(p):assign(r,{'longitude':p.x,'latitude':p.y,'point_method':'approximate_named_feature_intersection_proxy' if rule.get('junction') else 'approximate_street_crossing_not_house_number','source_url':'local OSM roads: data/osm/bogota_roads.gpkg'},r['canonical_name'],rule.get('reason','Approximate street/cross-street junction inferred from address. House number is not geocoded; nearest mapped street segments are '+str(round(dist,1))+' metres apart.'),'low',cid='junction/'+main+'/'+cross)
        elif main in road_geoms and not cross:
            p=transform(BACK,road_geoms[main].centroid)
            if boundary.covers(p):assign(r,{'longitude':p.x,'latitude':p.y,'point_method':'incomplete_address_road_centroid_proxy','source_url':'local OSM roads: data/osm/bogota_roads.gpkg'},r['canonical_name'],'Incomplete address: assigned only to the centroid of its named road, not an exact property.','low',cid='road/'+main)
    by_doc=defaultdict(list)
    for r in rows:by_doc[r['doc_id']].append(r)
    # Transfer coordinates between an explicitly adjacent venue/address in the
    # original source listing; no free matching to distant mentions in the text.
    for _ in range(3):
        changed=0
        for r in rows:
            if r['spatial_status']!='unresolved':continue
            text=texts[r['doc_id']];start,end=int(r['start_char']),int(r['end_char'])
            options=[]
            for other in by_doc[r['doc_id']]:
                if not other['mapping_included']:continue
                is_address=bool(address_parts(r['canonical_name']));other_address=bool(address_parts(other['canonical_name']))
                if is_address==other_address:continue
                os,oe=int(other['start_char']),int(other['end_char'])
                gap=text[min(end,oe):max(start,os)] if (end<=os or oe<=start) else ''
                distance=min(abs(end-os),abs(start-oe))
                if distance>160 or '\n\n' in gap or re.search(r'[.!?]\s+[A-Z]',gap):continue
                simple=re.sub(r'\b(?:located at|address|direccion|dirección|housed in|ubicado en)\b','',gap,flags=re.I)
                if re.fullmatch(r'[\s,;:()\-–\[\]0-9]*',simple):options.append((distance,other))
            if options:
                _,p=min(options,key=lambda t:t[0]);assign(r,p,r['interpreted_place_name'],'Direct venue/address pairing in the same source listing; coordinate inherited from '+p['canonical_name']+'.','low' if p['best_fit_confidence']=='low' else 'medium',cid='listing/'+p['spatial_entity_id'],method='source_listing_site_or_address_reference');changed+=1
        if not changed:break
    # Most specific explicitly mentioned place in the same paragraph is a
    # disclosed approximate area/site anchor when a branch cannot be resolved.
    anchor_kinds={'neighborhood','neighborhood_area','administrative_area','urban_area','university_campus','square','shopping_centre','church'}
    for r in rows:
        if r['spatial_status']!='unresolved':continue
        text=texts[r['doc_id']];start,end=int(r['start_char']),int(r['end_char'])
        lo=text.rfind('\n\n',0,start)+2;hi=text.find('\n\n',end);hi=len(text) if hi<0 else hi
        options=[]
        for p in by_doc[r['doc_id']]:
            if not p['mapping_included'] or p.get('point_method')=='context_area_proxy_best_fit':continue
            ps,pe=int(p['start_char']),int(p['end_char'])
            road_anchor=p['feature_type']=='road' and bool(re.search(r'\b(?:on|near|along|around|at)\s*(?:the\s*)?$',text[max(lo,ps-30):ps],re.I))
            if not (lo<=ps<=hi) or (p['feature_type'] not in anchor_kinds and not road_anchor):continue
            dist=min(abs(ps-end),abs(start-pe))
            if dist>450:continue
            if p['feature_type']=='administrative_area':dist+=150
            options.append((dist,p))
        if options:
            _,p=min(options,key=lambda t:t[0]);assign(r,p,r['interpreted_place_name'],'Approximate context anchor only: same paragraph explicitly locates the reference near '+p['canonical_name']+'. Exact property/branch remains unverified.','low',cid='context/'+r['canonical_entity_id']+'/'+p['spatial_entity_id'],method='context_road_proxy_best_fit' if p['feature_type']=='road' else 'context_area_proxy_best_fit')
    # Every target receives a final disposition; location-unavailable is not a
    # guessed city-centre point and remains visible for reporting.
    for r in rows:
        if r['spatial_status']=='unresolved':
            r.update(best_fit_basis='Most likely named identity retained, but no compatible saved feature, usable street crossing or explicit local context anchor exists.',best_fit_confidence='identity_only',interpreted_place_name=r.get('interpreted_place_name') or r['canonical_name'])
    fields=list(dict.fromkeys(k for r in rows for k in r));g.write(OUT/'spatial_mentions.csv',rows,fields)
    targets=[r for r in rows if r['mention_id'] not in preserved_non_targets]
    g.write(OUT/'assignment_review.csv',targets,fields)
    mapped=[r for r in rows if r['mapping_included']]
    for field,file in [('doc_id','spatial_counts_per_document.csv'),('group_id','spatial_counts_per_kde_group.csv')]:
        buckets=defaultdict(list)
        for r in mapped:buckets[(r[field],r['spatial_entity_id'])].append(r)
        counts=[{field:k,'spatial_entity_id':sid,'spatial_name':ms[0]['spatial_name'],'mention_count':len(ms),'best_fit_mentions':sum(m['spatial_status']=='assigned_inside_best_fit' for m in ms),**{f:ms[0][f] for f in ['longitude','latitude','source_url','point_method']}} for (k,sid),ms in sorted(buckets.items())]
        g.write(OUT/file,counts,[field,'spatial_entity_id','spatial_name','mention_count','best_fit_mentions','longitude','latitude','source_url','point_method'])
    coverage=[]
    for group in group_source:
        members=[r for r in rows if r['group_id']==group['group_id']];cs=Counter(r['spatial_status'] for r in members)
        coverage.append({**{k:v for k,v in group.items() if k not in {'accepted_mentions','approved_inside','unresolved','outside_study','broad_region_excluded','inside_percent_of_all_accepted','unique_spatial_points'}},'registered_mentions':len(members),**{k:cs[k] for k in ['approved_inside','assigned_inside_best_fit','unresolved','excluded_outside_study','excluded_broad_region','excluded_nonspecific_detection']},'mapped_mentions':sum(r['mapping_included'] for r in members)})
    g.write(OUT/'group_coverage.csv',coverage,list(coverage[0]));g.write(OUT/'documents.csv',list(docs.values()),list(next(iter(docs.values()))))
    missing=[r for r in targets if r['spatial_status']=='unresolved'];g.write(OUT/'location_unavailable.csv',missing,fields)
    summary={'processed_at':g.now(),'source_accepted_mentions':old_count,'reconsidered_gpt_detections':len(detections),'registered_mentions':len(rows),'mapped_mentions':len(mapped),'status_counts':dict(Counter(r['spatial_status'] for r in rows)),'target_mentions_reviewed':len(targets),'best_fit_confidence':dict(Counter(r['best_fit_confidence'] for r in targets)),'assignment_methods':dict(Counter(r['point_method'] for r in targets if r['mapping_included'])),'limitations':['User-authorized primary-site and branch choices are estimates, not verified geographic truth.','Street junctions do not resolve house numbers.','Context anchors do not establish an exact branch location.','Previously verified spatial layer is preserved separately.','Broad-region exclusions remain separate from out-of-city places.'],
        'input_fingerprints':{str(p.relative_to(g.ROOT)):g.sha(p.read_bytes()) for p in list(dict.fromkeys([previous.OUT/'spatial_mentions.csv',previous.OUT/'documents.csv',previous.OUT/'group_coverage.csv',previous.OUT/'detection_followup.csv',roads.SOURCE,PLAN,Path(__file__)]+[g.ROOT/k for k in json.loads((previous.OUT/'summary.json').read_text(encoding='utf-8'))['input_fingerprints']]+[g.ROOT/f for f in plan.get('supplementary_candidates',[])]))}}
    g.save(OUT/'summary.json',summary)
    display=['canonical_name','raw_mention','interpreted_place_name','spatial_status','best_fit_confidence','best_fit_basis','longitude','latitude']
    report=['<!doctype html><meta charset="utf-8"><title>Best fit place assignments</title><style>body{font:16px/1.5 system-ui;background:white;color:#182d3c;margin:25px}table{border-collapse:collapse}td,th{border:1px solid #ccd;padding:8px;vertical-align:top}th{background:#e9f0f6;position:sticky;top:0}input{padding:10px;width:450px}.wrap{overflow:auto;max-height:75vh}</style><h1>Best fit place assignments</h1><p>Estimated site, branch, street-junction and contextual-area references are labelled. Earlier reviewed coordinates are preserved.</p><pre>'+html.escape(json.dumps({k:v for k,v in summary.items() if k!='input_fingerprints'},indent=2))+'</pre><input id="q" placeholder="Search place, source, decision or method"><div class="wrap"><table><thead><tr>'+''.join('<th>'+k+'</th>' for k in display)+'</tr></thead><tbody>']
    for r in targets:report.append('<tr>'+''.join('<td>'+html.escape(str(r.get(k,'')))+'</td>' for k in display)+'</tr>')
    report.append('</tbody></table></div><script>document.getElementById("q").oninput=e=>document.querySelectorAll("tbody tr").forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(e.target.value.toLowerCase()))</script>')
    (OUT/'review.html').write_text(''.join(report),encoding='utf-8')
    (OUT/'README.md').write_text('# Best-fit mapping inputs\n\nUser requested most likely assignments on 15 November 2026. Use spatial_mentions.csv with mapping_included, or the weighted spatial_counts_per_kde_group.csv. Prior verified inputs remain in ../gpt_integrated_v1. assigned_inside_best_fit is an estimate, not a verified site. Review assignment_review.csv or review.html for every reconsidered mention. Street-crossing, incomplete-address and paragraph-area proxies are explicitly labelled. location_unavailable.csv contains identities without a defensible coordinate. Original broad-region exclusions are retained. All source, perspective and repetition links are preserved.\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k!='input_fingerprints'},ensure_ascii=True),flush=True)

if __name__=='__main__':run()
