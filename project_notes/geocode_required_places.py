"""Cached one-off geocoding of this project's reviewed public place names.

No descriptions, phone numbers, email addresses or credentials are submitted.
Nominatim policy: single machine/thread, persistent cache, >=1.5 s between
requests; stop on 403/429. This is not a generic public geocoding application.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
from difflib import SequenceMatcher
import hashlib
import html
import json
import os
from pathlib import Path
import re
import time
import unicodedata

ROOT=Path(__file__).resolve().parents[1]
INPUT=ROOT/'outputs/place_normalization/review_v1'
BASE=ROOT/'outputs/geocoding'
OFFICIAL='https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/Mapa_Referencia/Mapa_Referencia/MapServer'
ENDPOINT=os.environ.get('CAPSTONE_NOMINATIM_ENDPOINT','https://nominatim.openstreetmap.org/search')
USER_AGENT='BogotaCapstonePlaceStudy/1.0 (one-off academic named-place analysis; cached; single-thread)'
MIN_INTERVAL=1.5

def now():return datetime.now(timezone.utc).isoformat()
def sha(b):return hashlib.sha256(b).hexdigest()
def norm(s):
    s=''.join(c for c in unicodedata.normalize('NFKD',str(s).casefold()) if not unicodedata.combining(c))
    return re.sub(r'\s+',' ',re.sub(r'[^a-z0-9\s]',' ',s)).strip()
def namekey(s):
    return ''.join(w for w in norm(s).split() if w not in {'de','del','la','las','el','los','the','estacion','transmilenio','bogota','colombia','campus'})
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(path,rows,fields):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
def save(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.tmp')
    with temp.open('w',encoding='utf-8') as f:
        json.dump(obj,f,ensure_ascii=False,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())
    temp.replace(path)

class Client:
    def __init__(self,allow_network=True):
        import requests
        self.session=requests.Session();self.session.headers.update({'User-Agent':USER_AGENT,'Accept-Language':'es,en;q=0.8'})
        self.allow_network=allow_network;self.new_nominatim=0;self.new_official=0
        (BASE/'cache').mkdir(parents=True,exist_ok=True)
    def get(self,url,params,kind='official'):
        key=sha(json.dumps([url,params],sort_keys=True,ensure_ascii=False).encode())
        path=BASE/'cache'/(key+'.json')
        if path.exists():return json.loads(path.read_text(encoding='utf-8'))['response'],key
        if not self.allow_network:raise RuntimeError('Uncached network request in read-only mode.')
        if kind=='nominatim' and (BASE/'service_halt.json').exists():
            raise RuntimeError('Provider halt recorded. Resolve it manually before new requests.')
        rate=BASE/'last_nominatim_request.json'
        if kind=='nominatim':
            if rate.exists():time.sleep(max(0,MIN_INTERVAL-(time.time()-json.loads(rate.read_text(encoding='utf-8'))['unix_time'])))
            save(rate,{'unix_time':time.time(),'requested_at':now()})
        response=self.session.get(url,params=params,timeout=(15,60))
        if kind=='nominatim':self.new_nominatim+=1
        else:self.new_official+=1
        if response.status_code in {403,429}:
            save(BASE/'service_halt.json',{'at':now(),'service':url,'status':response.status_code,'action':'Stopped. Do not retry automatically or bypass provider restrictions.'})
            raise RuntimeError(f'Provider returned {response.status_code}; stopped without retries: {url}')
        response.raise_for_status()
        data=json.loads(response.content.decode('utf-8-sig'))
        if isinstance(data,dict) and data.get('error'):raise RuntimeError('Provider error: '+str(data['error']))
        save(path,{'retrieved_at':now(),'url':response.url,'params':params,'response':data,
                   'provider':kind,'response_sha256':sha(response.content)})
        return data,key

def official_layer(client,layer,where='1=1'):
    metadata,mkey=client.get(f'{OFFICIAL}/{layer}',{'f':'json'})
    save(BASE/f'official_layer_{layer}_metadata.json',metadata)
    data,key=client.get(f'{OFFICIAL}/{layer}/query',{'where':where,'outFields':'*','outSR':'4326','f':'geojson','returnGeometry':'true','resultRecordCount':1000})
    if data.get('exceededTransferLimit'):raise ValueError('Official layer truncated; pagination required.')
    save(BASE/f'official_layer_{layer}.geojson',data)
    return data

def prepare_boundary(client):
    from shapely.geometry import shape, mapping
    from shapely.ops import unary_union, transform
    from pyproj import Transformer
    path=BASE/'bogota_boundary.geojson'
    if not path.exists():
        # The official national-hosted services may be unreachable from this machine.
        # Use an explicitly recorded OSM district boundary, not the smaller urban city.
        params={'state':'Bogotá, Distrito Capital','country':'Colombia','format':'jsonv2','countrycodes':'co','polygon_geojson':1,'addressdetails':1,'limit':3}
        results,key=client.get(ENDPOINT,params,'nominatim')
        selected=[]
        project=Transformer.from_crs(4326,32618,always_xy=True).transform
        for result in results:
            if 'geojson' not in result:continue
            geom=shape(result['geojson']);area=transform(project,geom).area/1e6
            if result.get('category')=='boundary' and result.get('type')=='administrative' and 1000<area<2500:
                selected.append((result,area))
        if len(selected)!=1:raise ValueError('Could not uniquely resolve the full Bogotá district boundary: '+str([(r.get('name'),r.get('addresstype')) for r in results]))
        result,area=selected[0]
        data={'type':'FeatureCollection','features':[{'type':'Feature','properties':{k:v for k,v in result.items() if k!='geojson'},'geometry':result['geojson']}]}
        save(path,data)
        save(BASE/'boundary_provenance.json',{'source':f"https://www.openstreetmap.org/{result['osm_type']}/{result['osm_id']}",'source_dataset':'OpenStreetMap district administrative boundary via Nominatim',
            'scope':'Bogotá D.C. administrative municipality, urban and rural; not urban built-up footprint',
            'query':params,'downloaded_at':now(),'sha256':sha(path.read_bytes()),'crs':'EPSG:4326','area_km2':area,
            'projected_calculation_crs':'EPSG:32618','attribution':'OpenStreetMap contributors, ODbL 1.0',
            'limitation':'Official Bogotá CKAN and Catastro services timed out from this machine; OSM boundary is explicit fallback and requires study-area review.'})
    data=json.loads(path.read_text(encoding='utf-8'))
    boundary=unary_union([shape(f['geometry']) for f in data['features']])
    if not boundary.is_valid:boundary=boundary.buffer(0)
    project=Transformer.from_crs(4326,32618,always_xy=True).transform
    area=transform(project,boundary).area/1e6
    if not 1000<area<2500:raise ValueError('Unexpected Bogotá administrative area: '+str(area))
    return boundary

def station_matches(place):
    if place['feature_type']!='transport_station':return []
    if not (BASE/'official_layer_9.geojson').exists():return []
    data=json.loads((BASE/'official_layer_9.geojson').read_text(encoding='utf-8'))
    desired=namekey(place['canonical_name'])
    matches=[]
    for feature in data['features']:
        p=feature['properties'];name=p.get('NOMBRE_EST','');key=namekey(name)
        if desired==key or (len(desired)>=6 and key.startswith(desired)):
            matches.append({'provider':'Bogotá official TransMilenio layer','provider_name':name,'geometry':feature['geometry'],
                'provider_id':str(p.get('OBJECTID',p.get('NUMERO_EST',''))),'source_url':OFFICIAL+'/9',
                'match_basis':'official_station_name','properties':p})
    return matches

def representative(geometry,boundary,road_centroid=False):
    from shapely.geometry import shape, mapping
    from shapely.ops import transform
    from pyproj import Transformer
    geom=shape(geometry)
    if not geom.is_valid:
        from shapely import make_valid
        geom=make_valid(geom)
    if geom.is_empty:raise ValueError('Empty provider geometry')
    intersects=geom.intersects(boundary)
    selected=geom.intersection(boundary) if intersects and geom.geom_type!='Point' else geom
    forward=Transformer.from_crs(4326,32618,always_xy=True).transform
    backward=Transformer.from_crs(32618,4326,always_xy=True).transform
    projected=transform(forward,selected)
    if road_centroid and geom.geom_type!='Point':
        # A line centroid normally need not lie on the line. The course asks for
        # a representative point, not a snapped point on the road centerline.
        whole=transform(forward,geom)
        point=transform(backward,whole.centroid)
        method='projected_centroid_of_matched_road_geometry';used_clip=False
        if not boundary.covers(point) and intersects:
            point=transform(backward,projected.centroid);used_clip=True
            method='projected_centroid_of_city_clipped_road_geometry'
            if not boundary.covers(point):
                from shapely.ops import nearest_points
                point=transform(backward,nearest_points(projected,projected.centroid)[0])
                method='point_on_city_road_nearest_clipped_centroid'
        return {'longitude':point.x,'latitude':point.y,'inside_boundary':boundary.covers(point),
                'feature_intersects_boundary':intersects,'point_method':method,'geometry_type':geom.geom_type,
                'clipped_to_boundary':used_clip,'geometry':mapping(geom)}
    if geom.geom_type=='Point':point=geom;method='provider_point'
    else:
        centroid=projected.centroid
        if projected.covers(centroid):chosen=centroid;method='projected_centroid'
        else:chosen=projected.representative_point();method='projected_point_on_surface'
        point=transform(backward,chosen)
    return {'longitude':point.x,'latitude':point.y,'inside_boundary':boundary.covers(point),
            'feature_intersects_boundary':intersects,'point_method':method,'geometry_type':geom.geom_type,
            'clipped_to_boundary':intersects and not boundary.covers(geom),'geometry':mapping(geom)}


POLICY_VERSION='osm-candidates-v2'
REVIEW_FIELDS=['canonical_entity_id','input_sha256','canonical_name','feature_type','mentions','status',
    'candidate_count','proposed_candidate_id','proposed_name','longitude','latitude','inside_boundary',
    'match_similarity','provider_category','provider_type','point_method','warning','source_url',
    'review_decision','selected_candidate_id','manual_longitude','manual_latitude','review_notes','review_input_sha256','review_boundary_sha256']

def place_fingerprint(place):
    # Changes to examples or spelling assignments invalidate previous identity decisions.
    return sha(json.dumps(place,sort_keys=True,ensure_ascii=False).encode())

def query_for(place):
    name=place['canonical_name']
    name=re.sub(r'\s*\([^)]*\)\s*',' ',name).strip()
    # Country and city mentions must not be coerced into a local business match.
    if place['feature_type'] not in {'city','country','country_or_territory'}:
        name+=', Bogotá, Colombia'
    return name

def fetch_place(client,place,boundary,query_override=None,params_override=None):
    record={'canonical_entity_id':place['canonical_entity_id'],'input_sha256':place_fingerprint(place),
            'policy_version':POLICY_VERSION,'processed_at':now(),'query':query_override or query_for(place),'candidates':[]}
    if norm(place['canonical_name'])=='madrid':
        record.update(status='identity_review_required',warning='Source occurrences conflate Madrid, Spain and Madrid, Cundinamarca. Split identities before geocoding.')
        return record
    if place['feature_type'] in {'country','country_or_territory'}:
        record.update(status='excluded_nonstudy_country',warning='Foreign country/territory identity; outside Bogotá study area. Preserved in counts and audit; no point invented.')
        return record
    params={'q':record['query'],'format':'jsonv2','addressdetails':1,'namedetails':1,
            'polygon_geojson':1,'polygon_threshold':0.00005,'limit':5}
    kind=place['feature_type']
    if kind in {'road','address','neighborhood','neighborhood_area','city'}:params['layer']='address'
    if kind in {'neighborhood','neighborhood_area'}:params['featureType']='settlement'
    if kind=='city':params['featureType']='city'
    if kind in {'hill','mountain','mountain_range','river','lake','wetland'}:params['layer']='natural'
    for key,value in (params_override or {}).items():
        if value is None:params.pop(key,None)
        else:params[key]=value
    results,key=client.get(ENDPOINT,params,'nominatim')
    record['cache_key']=key
    for result in results:
        geometry=result.get('geojson') or {'type':'Point','coordinates':[float(result['lon']),float(result['lat'])]}
        try:point=representative(geometry,boundary)
        except (ValueError,TypeError) as exc:
            record.setdefault('geometry_errors',[]).append(str(exc));continue
        names=[result.get('name','')]+list((result.get('namedetails') or {}).values())
        desired=namekey(place['canonical_name'])
        similarity=max((SequenceMatcher(None,desired,namekey(n)).ratio() for n in names if isinstance(n,str)),default=0)
        cid=f"{result.get('osm_type')}/{result.get('osm_id')}"
        warnings=[]
        category=result.get('category','');ptype=result.get('type','')
        compatible=True
        if kind=='road' and category!='highway':compatible=False
        if kind in {'neighborhood','neighborhood_area'} and category not in {'place','boundary'}:compatible=False
        if kind=='hill' and not (category=='natural' and ptype in {'peak','hill','ridge'}):compatible=False
        if kind=='museum' and ptype!='museum':compatible=False
        allowed={'park':{'park','nature_reserve','recreation_ground'},'square':{'square','pedestrian'},
                 'church':{'place_of_worship','church','cathedral','chapel'},'library':{'library'},'shopping_centre':{'mall','retail'}}
        if kind in allowed:compatible=ptype in allowed[kind]
        if kind=='transport_station':compatible=ptype in {'bus_stop','bus_station','platform','stop_position','station','halt'}
        if not compatible:warnings.append('FEATURE TYPE MISMATCH: do not accept this candidate without resolving identity.')
        if place['feature_type'] in {'road','address'}:warnings.append('Road/address: inspect location; OSM geometry may cover only one segment.')
        if place['feature_type'] in {'neighborhood','neighborhood_area','named_geographic_feature_type_pending'}:warnings.append('Check feature type and neighborhood/locality extent.')
        if place['feature_type']=='transport_station' and ptype not in {'bus_stop','bus_station','platform','stop_position','station','halt'}:warnings.append('Check transport-station identity and mode.')
        if similarity<0.85:warnings.append('Provider name differs; inspect spelling and identity.')
        if not point['inside_boundary']:warnings.append('Outside study boundary; do not use in KDE unless crossing geometry is verified.')
        if point['geometry_type']=='Point' and place['feature_type'] in {'river','mountain_range','road','neighborhood_area'}:warnings.append('Provider point does not establish full feature extent or intersection.')
        record['candidates'].append({'candidate_id':cid,'provider_name':result.get('name',''),
            'display_name':result.get('display_name',''),'category':category,'type':ptype,
            'address':result.get('address') or {},
            'source_url':'https://www.openstreetmap.org/'+cid,'match_similarity':round(similarity,4),
            'feature_type_compatible':compatible,'warning':' '.join(warnings),**point})
    # Ranking creates a proposal, never an automatic approval.
    record['candidates'].sort(key=lambda c:(c['feature_type_compatible'],c['inside_boundary'] if place['feature_type'] not in {'city','country','country_or_territory'} else True,c['match_similarity']),reverse=True)
    record['status']='candidates_need_review' if record['candidates'] else 'no_match'
    return record

def export_results(boundary):
    places=read(INPUT/'canonical_places.csv')
    existing={r['canonical_entity_id']:r for r in read(BASE/'geocode_review.csv')} if (BASE/'geocode_review.csv').exists() else {}
    curated={r['canonical_entity_id']:r for r in read(BASE/'assistant_geocode_decisions.csv')} if (BASE/'assistant_geocode_decisions.csv').exists() else {}
    applied={r['canonical_entity_id']:r for r in read(BASE/'applied_assistant_geocode_decisions.csv')} if (BASE/'applied_assistant_geocode_decisions.csv').exists() else {}
    audit_path=BASE/'review_pass_v1/candidate_review.csv'
    audited={(r['canonical_entity_id'],r['candidate_id']):r for r in read(audit_path)} if audit_path.exists() else {}
    rows=[];candidate_rows=[];approved={};statuses=Counter()
    boundary_hash=sha((BASE/'bogota_boundary.geojson').read_bytes())
    for place in places:
        pid=place['canonical_entity_id'];path=BASE/'entities'/(pid+'.json')
        record=json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
        digest=place_fingerprint(place)
        if record and (record['input_sha256']!=digest or record.get('policy_version')!=POLICY_VERSION):record=None
        candidates=[]
        if record:
            address_lookup={}
            if record.get('cache_key'):
                cached=json.loads((BASE/'cache'/(record['cache_key']+'.json')).read_text(encoding='utf-8'))['response']
                address_lookup={f"{r.get('osm_type')}/{r.get('osm_id')}":r.get('address') or {} for r in cached}
            # Recompute point and boundary status from cached geometry, including on boundary changes.
            for candidate in record['candidates']:
                c={**candidate,**representative(candidate['geometry'],boundary,road_centroid=candidate.get('point_policy')=='road_centroid')};candidates.append(c)
                evidence=audited.get((pid,c['candidate_id']),{})
                c['candidate_review_decision']=evidence.get('candidate_decision','')
                c['candidate_review_reason']=evidence.get('reason','')
                if place['feature_type']=='address' and '#' in place['canonical_name']:
                    expected=norm(place['canonical_name'].split('#',1)[1]).replace(' ','')
                    address=c.get('address') or address_lookup.get(c['candidate_id'],{})
                    actual=norm(address.get('house_number','')).replace(' ','')
                    c['house_number_match']=bool(actual and actual==expected)
                    if not c['house_number_match']:c['warning']=c.get('warning','')+' HOUSE NUMBER UNVERIFIED: a street-only match is not this full address.'
                candidate_rows.append({'canonical_entity_id':pid,'canonical_name':place['canonical_name'],**{k:v for k,v in c.items() if k!='geometry'}})
        eligible=[c for c in candidates if c.get('candidate_review_decision')!='reject']
        top=eligible[0] if eligible else {}
        row={'canonical_entity_id':pid,'input_sha256':digest,'canonical_name':place['canonical_name'],
             'feature_type':place['feature_type'],'mentions':place['mentions'],'status':record['status'] if record else 'not_queried',
             'candidate_count':len(candidates),'proposed_candidate_id':top.get('candidate_id',''),'proposed_name':top.get('provider_name',''),
             **{k:top.get(k,'') for k in ['longitude','latitude','inside_boundary','match_similarity','point_method','source_url']},
             'provider_category':top.get('category',''),'provider_type':top.get('type',''),
             'warning':top.get('warning',record.get('warning','') if record else '')}
        old=existing.get(pid,{})
        editable=['review_decision','selected_candidate_id','manual_longitude','manual_latitude','review_notes']
        unchanged_assistant=pid in applied and all(old.get(k,'')==applied[pid].get(k,'') for k in editable)
        if (not old.get('review_decision') or unchanged_assistant) and pid in curated and curated[pid]['input_sha256']==digest:
            old={**old,**curated[pid]}
        for key in ['review_decision','selected_candidate_id','manual_longitude','manual_latitude','review_notes']:row[key]=old.get(key,'')
        row['review_input_sha256']=old.get('review_input_sha256') or old.get('input_sha256',digest)
        row['review_boundary_sha256']=old.get('review_boundary_sha256') or boundary_hash
        if row['review_decision'] and (row['review_input_sha256']!=digest or row['review_boundary_sha256']!=boundary_hash):
            row['status']='stale_review_inputs_changed'
        decision=row['review_decision'].strip().lower()
        if decision and decision not in {'approve','reject','uncertain'}:raise ValueError('Invalid review decision for '+pid)
        if decision=='approve' and row['status']!='stale_review_inputs_changed':
            chosen=next((c for c in candidates if c['candidate_id']==row['selected_candidate_id']),None)
            if row['manual_longitude'] or row['manual_latitude']:
                if not row['review_notes'].strip():raise ValueError('Manual coordinates require provenance notes: '+pid)
                chosen=representative({'type':'Point','coordinates':[float(row['manual_longitude']),float(row['manual_latitude'])]},boundary)
                chosen.update(source_url='manual; see geocode_review.csv',candidate_id='manual')
            if chosen is None:raise ValueError('Approval requires an explicitly selected candidate or documented manual coordinates: '+pid)
            if chosen['inside_boundary']:approved[pid]=chosen;row['status']='approved_inside'
            else:row['status']='approved_identity_outside_boundary'
            # The report must show the selected feature, not a different leading proposal.
            row.update(longitude=chosen['longitude'],latitude=chosen['latitude'],inside_boundary=chosen['inside_boundary'],
                       point_method=chosen['point_method'],source_url=chosen['source_url'],proposed_candidate_id=chosen['candidate_id'],
                       provider_category=chosen.get('category','manual'),provider_type=chosen.get('type','manual'),match_similarity=chosen.get('match_similarity',''))
            if chosen.get('provider_name'):row['proposed_name']=chosen['provider_name']
        elif decision=='reject':row['status']='rejected_match'
        elif decision=='uncertain' and row['status']!='stale_review_inputs_changed':
            row['status']='unresolved_no_match' if not candidates else 'unresolved_no_valid_candidate' if not eligible else 'unresolved_identity_or_extent'
            row['warning']=row['review_notes']
        statuses[row['status']]+=1;rows.append(row)
    write(BASE/'geocode_review.csv',rows,REVIEW_FIELDS)
    if curated:write(BASE/'applied_assistant_geocode_decisions.csv',list(curated.values()),list(next(iter(curated.values()))))
    candidate_fields=['canonical_entity_id','canonical_name','candidate_id','provider_name','display_name','category','type','source_url','match_similarity','warning','candidate_review_decision','candidate_review_reason','house_number_match','longitude','latitude','inside_boundary','feature_intersects_boundary','point_method','geometry_type','clipped_to_boundary']
    write(BASE/'geocode_candidates.csv',candidate_rows,candidate_fields)
    # Only explicitly approved in-boundary identities enter analysis-ready tables.
    for source,target in [('canonical_counts_per_document.csv','geocoded_counts_per_document.csv'),('canonical_counts_per_kde_group.csv','geocoded_counts_per_kde_group.csv')]:
        source_rows=read(INPUT/source);joined=[]
        for r in source_rows:
            if r['canonical_entity_id'] in approved:
                p=approved[r['canonical_entity_id']]
                joined.append({**r,'longitude':p['longitude'],'latitude':p['latitude'],'source_url':p['source_url'],'status':'approved_inside'})
        fields=list(source_rows[0])+[k for k in ['longitude','latitude','source_url','status'] if k not in source_rows[0]]
        write(BASE/target,joined,fields)
    group_counts=defaultdict(Counter)
    row_by_id={r['canonical_entity_id']:r for r in rows}
    for r in read(INPUT/'canonical_counts_per_kde_group.csv'):
        group_counts[r['group_id']]['total_accepted_name_mentions']+=int(r['mention_count'])
        if r['canonical_entity_id'] in approved:group_counts[r['group_id']]['approved_geocoded_mentions']+=int(r['mention_count'])
    coverage=[{'group_id':g,**{k:c[k] for k in ['total_accepted_name_mentions','approved_geocoded_mentions']}} for g,c in sorted(group_counts.items())]
    write(BASE/'geocoding_group_coverage.csv',coverage,['group_id','total_accepted_name_mentions','approved_geocoded_mentions'])
    summary={'exported_at':now(),'canonical_places':len(places),'statuses':dict(statuses),'boundary_sha256':boundary_hash,
             'queried_or_routed':len(rows)-statuses['not_queried'],'approved_inside':len(approved),
             'candidate_rows':len(candidate_rows),'policy_version':POLICY_VERSION,
             'attribution':'© OpenStreetMap contributors, ODbL 1.0','limitation':'Candidates are proposals. No coordinate is analysis-ready until explicitly approved; road segments and ambiguous feature extents need review.'}
    save(BASE/'summary.json',summary)
    body=[]
    for r in rows:
        link=f'<a href="{html.escape(r["source_url"],quote=True)}" target="_blank">OSM feature</a>' if r['source_url'] else ''
        body.append('<tr>'+''.join('<td>'+html.escape(str(r.get(k,'')))+'</td>' for k in ['canonical_name','feature_type','mentions','status','proposed_name','latitude','longitude','inside_boundary','warning'])+'<td>'+link+'</td></tr>')
    page='''<!doctype html><html lang="en"><meta charset="utf-8"><title>Bogotá geocoding review</title><style>body{font:16px system-ui;color:#172333;background:#fff;margin:24px}table{border-collapse:collapse;width:100%}th,td{border:1px solid #cad2dc;padding:9px;text-align:left;vertical-align:top}th{background:#e8eef5;position:sticky;top:0}tr:nth-child(even){background:#f4f7fa}td{min-width:100px}input{font:inherit;padding:9px;width:60%}a{color:#0757a3}.wrap{overflow:auto;max-height:75vh}</style><h1>Bogotá place geocoding</h1><p>Search the proposed matches below. Coordinates are <b>unapproved proposals</b> until reviewed. To approve, edit geocode_review.csv: review_decision = approve and selected_candidate_id = the chosen ID from geocode_candidates.csv. Use reject or uncertain where appropriate. Save the CSV and rebuild exports in notebook 07. Original descriptions and counts are preserved.</p><p>Full district boundary: OpenStreetMap relation 12893646. © OpenStreetMap contributors, ODbL 1.0. Nonpoint geometries use a projected representative point, clipped to the study boundary when intersecting. A returned street segment is not the whole street.</p><input id="search" placeholder="Filter names, status or warnings"><p>'''+html.escape(json.dumps(dict(statuses)))+'</p><div class="wrap"><table><thead><tr>'+''.join('<th>'+h+'</th>' for h in ['Place','Type','Mentions','Status','OSM name','Latitude','Longitude','Inside','Review warning','Source'])+'</tr></thead><tbody>'+''.join(body)+'''</tbody></table></div><script>document.querySelector('#search').oninput=e=>{let q=e.target.value.toLowerCase();document.querySelectorAll('tbody tr').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(q))}</script></html>'''
    (BASE/'geocoding_review.html').write_text(page,encoding='utf-8')
    return summary

def run_geocoding(client,boundary,max_new,export_only):
    (BASE/'entities').mkdir(exist_ok=True)
    places=sorted(read(INPUT/'canonical_places.csv'),key=lambda p:-int(p['mentions']))
    count=0
    try:
        if not export_only:
            for place in places:
                path=BASE/'entities'/(place['canonical_entity_id']+'.json')
                if path.exists():
                    old=json.loads(path.read_text(encoding='utf-8'))
                    if old['input_sha256']==place_fingerprint(place) and old.get('policy_version')==POLICY_VERSION:continue
                if max_new is not None and count>=max_new:break
                record=fetch_place(client,place,boundary);save(path,record);count+=1
                print(f"{count}: {place['canonical_name']} — {record['status']} ({len(record['candidates'])} candidates)",flush=True)
                if count%20==0:export_results(boundary)
    finally:
        summary=export_results(boundary)
        print(json.dumps(summary,ensure_ascii=True),flush=True)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--probe-provider',action='store_true')
    parser.add_argument('--max-new-entities',type=int);parser.add_argument('--export-only',action='store_true')
    args=parser.parse_args()
    from filelock import FileLock
    BASE.mkdir(parents=True,exist_ok=True)
    with FileLock(str(BASE/'.geocoding.lock'),timeout=0):
        client=Client(allow_network=not args.export_only)
        if args.probe_provider:
            data,key=client.get(ENDPOINT,{'q':'Bogotá, Colombia','format':'jsonv2','countrycodes':'co','polygon_geojson':1,'addressdetails':1,'limit':1},'nominatim')
            save(BASE/'nominatim_boundary_probe.json',data)
            print([(r.get('display_name'),r.get('osm_type'),r.get('osm_id'),r.get('geojson',{}).get('type')) for r in data],flush=True)
            return
        boundary=prepare_boundary(client)
        print('Boundary ready:',boundary.bounds,flush=True)
        for layer in [47,48,9]:
            p=BASE/f'official_layer_{layer}.geojson'
            if not p.exists():continue
            data=json.loads(p.read_text(encoding='utf-8'))
            print('Layer',layer,'features',len(data['features']),'first properties',data['features'][0]['properties'],flush=True)
        if not args.prepare_only:run_geocoding(client,boundary,args.max_new_entities,args.export_only)

if __name__=='__main__':main()
