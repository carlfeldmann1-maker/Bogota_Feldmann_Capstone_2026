"""Resolve geographic scope per mention and build combined spatial count tables.

Original normalization identities and canonical-only geocoding tables remain
unchanged. Scope-specific spatial identities are linked back to every mention.
This module is offline; all source lookups are cached or explicitly cited.
"""
from collections import Counter,defaultdict
import html
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import quote
from filelock import FileLock
from shapely.geometry import shape,mapping,Point
import geocode_required_places as g
from prepare_area_gazetteer import LOCALITIES

OUT=g.BASE/'area_resolution_v1'
LOCALITY_DEFAULT_ENABLED=True
LOCALITY_POLICY_ID='user_locality_centroid_default_v1'
EXTRA_AREAS={'Chapinero Central','Chapinero Alto','Quinta Camacho','Rosales','Chicó','Chicó Reservado','La Soledad','La Cabrera','El Nogal','El Retiro','Galerías','Santa Ana','Ciudad Salitre','Zona G','Zona T','Zona Rosa','Centro Internacional','San Felipe','Normandía','El Paraíso','Quinta Paredes','Patio Bonito','La Castellana','Castilla','Restrepo','El Salitre','Barrio Las Aguas','Barrio Santa Fe'}
EXTRA_AREAS.add('Cerros Orientales')
LOCAL_BY_KEY={g.norm(n):n for n in LOCALITIES}
PUBLISHED={
 'Quinta Camacho':('neighborhood',4.653682762690188,-74.0604110066707,
 'https://visitbogota.co/es/que-hacer-en-bogota/gastronomia/zona-gastronomica-quinta-camacho',
 'https://lab.visitbogota.co/transmilenio/?latdestino=4.653682762690188&longdestino=-74.0604110066707&title=Zona+gastron%C3%B3mica+Quinta+Camacho'),
 'Zona G':('urban_zone',4.648764570094416,-74.05715736774323,
 'https://visitbogota.co/es/que-hacer-en-bogota/gastronomia/zona-g',
 'https://lab.visitbogota.co/transmilenio/?latdestino=4.648764570094416&longdestino=-74.05715736774323&title=Zona+G'),
 'Zona T':('urban_zone',4.668237756343221,-74.05483871789856,
 'https://visitbogota.co/es/que-hacer-en-bogota/gastronomia/zona-t',
 'https://lab.visitbogota.co/transmilenio/?latdestino=4.668237756343221&longdestino=-74.05483871789856&title=Zona+T'),
 'Zona Rosa':('urban_zone',4.668237756343221,-74.05483871789856,
 'https://visitbogota.co/es/que-hacer-en-bogota/gastronomia/zona-t',
 'https://lab.visitbogota.co/transmilenio/?latdestino=4.668237756343221&longdestino=-74.05483871789856&title=Zona+T'),
 'La Candelaria':('historic_area',4.596463165983267,-74.07167778013931,
 'https://visitbogota.co/es/que-hacer-en-bogota/cultura/la-candelaria',
 'https://lab.visitbogota.co/transmilenio/?latdestino=4.596463165983267&longdestino=-74.07167778013931&title=La+Candelaria'),
 'Rosales':('neighborhood',4.66013889,-74.04836111,
 'https://es.wikipedia.org/wiki/Rosales_(Bogot%C3%A1)',
 'https://www.wikidata.org/wiki/Q7367170'),
}
OVERRIDE_FIELDS=['mention_id','analysis_text_sha256','scope','gazetteer_entity_id','decision','notes']
DECISION_FIELDS=['mention_id','doc_id','source_canonical_entity_id','source_canonical_name','raw_mention','analysis_text_sha256','start_char','end_char','scope','status','spatial_entity_id','spatial_name','longitude','latitude','point_method','source_url','reason','review_basis','source_context','input_text_path']
GAZETTEER_INPUT_FILES=set()

def root_name(name):
    root=re.sub(r'^(?:Localidad|Barrio)\s+','',name,flags=re.I).strip()
    return LOCAL_BY_KEY.get(g.norm(root),root)
def name_matches(name,root):return g.norm(root_name(name))==g.norm(root_name(root))
def build_gazetteer(places,boundary):
    GAZETTEER_INPUT_FILES.clear()
    entries=[];geometries=[]
    def add(root,scope,name,provider_id,geom,source,method,basis,extra='',point_method_override=None):
        if geom['type']=='Point':point=shape(geom);point_method=method
        else:
            p=g.representative(geom,boundary,road_centroid=True);point=Point(p['longitude'],p['latitude'])
            point_method=point_method_override or p['point_method'].replace('road','area')
        if not boundary.covers(point):return
        entity='A_'+g.sha((root+'|'+scope+'|'+provider_id).encode())[:20]
        entry={'gazetteer_entity_id':entity,'root_name':root,'scope':scope,'spatial_name':name,'provider_id':provider_id,
            'longitude':point.x,'latitude':point.y,'point_method':point_method,'source_url':source,
            'review_basis':basis,'limitations':extra,'geometry_sha256':g.sha(json.dumps(geom,sort_keys=True).encode())}
        if not any(e['gazetteer_entity_id']==entity for e in entries):
            entries.append(entry);geometries.append({'type':'Feature','properties':entry,'geometry':geom})
    for file in sorted((OUT/'lookups').glob('locality_*.json')):
        lookup=json.loads(file.read_text(encoding='utf-8'));root=lookup['requested_name']
        found=[r for r in lookup['results'] if r.get('category')=='boundary' and r.get('type')=='administrative'
            and str((r.get('extratags') or {}).get('admin_level'))=='8' and name_matches(r.get('name',''),root)]
        if len(found)!=1:continue
        r=found[0];pid=f"{r['osm_type']}/{r['osm_id']}"
        add(root,'locality','Localidad '+root,pid,r['geojson'],'https://www.openstreetmap.org/'+pid,'projected_area_centroid',
            'Exact locality label, OSM administrative boundary/admin_level 8; UPZ/admin_level 9 alternatives excluded.')
    # Recover genuine neighborhood points from the earlier unfiltered pilot cache.
    known_nodes={7819160451:('Chapinero','neighborhood'),7819160453:('Usaquén','neighborhood')}
    for file in sorted((g.BASE/'cache').glob('*.json')):
        data=json.loads(file.read_text(encoding='utf-8')).get('response',[])
        if not isinstance(data,list):continue
        for r in data:
            if not isinstance(r,dict) or r.get('osm_type')!='node' or r.get('osm_id') not in known_nodes:continue
            root,scope=known_nodes[r['osm_id']]
            if r.get('category')!='place' or r.get('type')!='neighbourhood':continue
            GAZETTEER_INPUT_FILES.add(file)
            pid='node/'+str(r['osm_id']);geom={'type':'Point','coordinates':[float(r['lon']),float(r['lat'])]}
            add(root,scope,'Barrio '+root,pid,geom,'https://www.openstreetmap.org/'+pid,'published_osm_neighborhood_point',
                'Previously cached exact-name OSM neighborhood point; only used for explicitly neighborhood-scale mentions.')
            if root=='Chapinero':add('Chapinero Central','central_sector','Chapinero Central',pid,geom,'https://www.openstreetmap.org/'+pid,
                'published_osm_central_area_point','OSM Chapinero neighborhood core used as representative point for the explicitly named central sector; not the locality centroid.',
                'Central-sector boundary is not independently reconstructed.')
    for root,(scope,lat,lon,source,coordinate_source) in PUBLISHED.items():
        extra='Published area/navigation representative point; not a calculated neighborhood centroid.'
        if root in {'Zona T','Zona Rosa'}:extra+=' Shared published tourism reference point; identities remain separate and equal extents are not assumed.'
        add(root,scope,root,'published/'+g.sha((source+'|'+root).encode())[:18],{'type':'Point','coordinates':[lon,lat]},source,
            'published_area_reference_point','Individually verified named-area reference, with the coordinate-bearing source recorded: '+coordinate_source,extra)
    # The course allows a representative point even without an area polygon.
    # These anchors are explicitly documented as inside the intended area;
    # they are not relabelled as the area's computed centroid or boundary.
    anchors=[('La Soledad','neighborhood','Park Way','relation/5416223',
        'https://es.wikipedia.org/wiki/La_Soledad_(Bogot%C3%A1)',
        'The source explicitly places the linear Park Way along La Soledad. Use its OSM geometry centroid as an internal landmark reference.'),
        ('Centro Internacional','sector','Museo Nacional de Colombia','way/24518462',
        'https://www.museonacional.gov.co/su-visita/como-llegar/Paginas/default.aspx',
        'The museum identifies its location as the heart of Centro Internacional. Use its verified OSM footprint centroid as an internal landmark reference.')]
    by_name={p['canonical_name']:p for p in places}
    for root,scope,anchor,cid,source,reason in anchors:
        path=g.BASE/'entities'/(by_name[anchor]['canonical_entity_id']+'.json');GAZETTEER_INPUT_FILES.add(path)
        record=json.loads(path.read_text(encoding='utf-8'))
        c=next(c for c in record['candidates'] if c['candidate_id']==cid)
        point=g.representative(c['geometry'],boundary,road_centroid=True)
        add(root,scope,root,'anchor/'+cid,{'type':'Point','coordinates':[point['longitude'],point['latitude']]},source,
            'documented_internal_landmark_reference',reason+' OSM geometry: '+c['source_url'],
            'Internal landmark proxy, not an area centroid or a reconstructed neighborhood boundary; area and landmark identities stay distinct.')
    wiki=json.loads((OUT/'wikipedia_articles.json').read_text(encoding='utf-8'))['response']
    for page in wiki.get('query',{}).get('pages',[]):
        if page.get('missing') or not page.get('coordinates'):continue
        title=page['title'];extract=page.get('extract','')
        if title=='El Chicó' and 'barrio' in extract:
            root,scope='Chicó','neighborhood'
        elif title=='Ciudad Salitre' and 'barrios' in extract:
            root,scope='Ciudad Salitre','sector'
        else:continue
        c=page['coordinates'][0]
        add(root,scope,root,'wikipedia/'+str(page['pageid']),{'type':'Point','coordinates':[c['lon'],c['lat']]},
            'https://es.wikipedia.org/wiki/'+quote(title.replace(' ','_')),'published_wikipedia_area_point',
            'Article explicitly identifies the Bogotá neighborhood/sector and publishes its coordinate; source intro and response cached.',
            'Published representative point, not a reconstructed boundary centroid.')
    # Other already-cached unambiguous neighborhoods and explicitly named UPZs.
    for p in places:
        root=root_name(p['canonical_name'])
        if root not in EXTRA_AREAS and p['feature_type'] not in {'neighborhood','neighborhood_area'}:continue
        path=g.BASE/'entities'/(p['canonical_entity_id']+'.json');GAZETTEER_INPUT_FILES.add(path)
        rec=json.loads(path.read_text(encoding='utf-8'))
        for c in rec['candidates']:
            name=c['provider_name'];scope=None
            if name.startswith('UPZ ') and name_matches(name[4:],root):scope='upz'
            elif root not in LOCALITIES and name_matches(name,root) and (c['category']=='place' and c['type'] in {'neighbourhood','quarter'} or c['category']=='boundary' and c['type']=='administrative' and not name.lower().startswith(('upz','localidad'))):scope='neighborhood'
            if scope:add(root,scope,('UPZ ' if scope=='upz' else 'Barrio ')+root,c['candidate_id'],c['geometry'],c['source_url'],
                'published_osm_neighborhood_point','Exact geographic area name and compatible OSM feature; no namesake POI substituted.')
    mountain_folder=g.BASE/'cerros_orientales_v1'
    if (mountain_folder/'provenance.json').exists():
        provenance=json.loads((mountain_folder/'provenance.json').read_text(encoding='utf-8'))
        for source,digest in provenance['input_fingerprints'].items():
            path=g.ROOT/source
            if g.sha(path.read_bytes())!=digest:raise ValueError('Stale Cerros Orientales extent: '+source)
            GAZETTEER_INPUT_FILES.add(path)
        extent_path=mountain_folder/'city_clipped_extent.geojson'
        GAZETTEER_INPUT_FILES.update([extent_path,mountain_folder/'provenance.json'])
        extent=json.loads(extent_path.read_text(encoding='utf-8'))['features'][0]['geometry']
        add('Cerros Orientales','mountain_area','Cerros Orientales (reserve + buffer within Bogotá)',
            'bogota_sda/reserve3_buffer6_city_union',extent,provenance['source_url'],provenance['point_method'],
            'User-authorized union of published SDA reserve and full Franja de Adecuación polygons, clipped to the existing Bogotá study boundary.',
            'Operational reserve-plus-buffer extent; published POT 2021 cartography, not a general geological boundary or certification of current legal limits.',
            point_method_override=provenance['point_method'])
    g.write(OUT/'gazetteer.csv',entries,list(entries[0]));g.save(OUT/'gazetteer_geometries.geojson',{'type':'FeatureCollection','features':geometries})
    return entries

def infer_scope_strict(root,mention,text,known_nonlocal):
    if root=='Cerros Orientales':return 'mountain_area','Named Bogotá Eastern Hills represented by the verified forest-reserve plus full buffer union within the study boundary.'
    start,end=int(mention['start_char']),int(mention['end_char'])
    before=text[max(0,start-450):start];after=text[end:end+180]
    before=g.norm(re.split(r'[.!?;]',before)[-1].replace('\\n',' '));after=g.norm(re.split(r'[.!?;]',after)[0].replace('\\n',' '))
    near=before[-100:]+' '+g.norm(mention['raw_mention'])+' '+after[:100]
    if re.search(r'\b(?:not|rather than|instead of)\b.{0,25}\b(?:locality|localidad|district|neighborhood|neighbourhood|upz)\b.{0,30}$',before):
        return 'ambiguous','Negated or contrasted scope wording requires individual interpretation.'
    if re.search(r'(?:colegio|university|universidad|school|iglesia|church|hotel|hostal|hostel|hospital|restaurante)\b[^,;.!?]{0,45}\b(?:de|of|real)\s*$',before) or re.search(r'\b(?:hotel|hostel|church|iglesia|colegio|novel|restaurant|restaurante|parque|park|station|estacion|quebrada|creek|stream|river|rio|avenida|calle|carrera)\s*$',before) or re.match(r'\s*(?:park|station|restaurant|hotel|shopping centre|shopping center)\b',after):
        return 'ambiguous','Embedded institution/venue name; do not assume this span independently refers to an area.'
    if re.search(r'\bupz(?: de| of)?\s*$',before[-30:]) or re.match(r'\s*(?:upz)\b',after):return 'upz','Explicit UPZ wording.'
    locality=root in LOCALITIES
    formal=r'localit(?:y|ies)|localidad(?:es)?|boroughs?'
    list_words=set('of de del the and or as such like including in east west north south parts part to etc bogota city are'.split())
    for name in LOCALITIES:list_words.update(g.norm(name).split())
    def list_after(pattern,limit):
        found=list(re.finditer(pattern,before))
        if not found:return False
        tail=before[found[-1].end():].strip()
        return len(tail)<=limit and set(tail.split())<=list_words
    if locality and (list_after(r'\b(?:'+formal+r')\b',340) or re.match(r'\s*(?:locality|localidad|borough)\b',after)):
        return 'locality','Explicit locality/localidad/borough statement or same-sentence locality enumeration.'
    if locality and re.search(r'\b(?:neighborhoods|neighbourhoods|barrios)\s+(?:in|within|of|de|en)\s*$',before):
        return 'locality','Mention contains multiple neighborhoods rather than naming one neighborhood.'
    if locality and (list_after(r'\bdistricts?\b',180) or re.match(r'\s*district\b',after)):
        return 'locality','District wording attached to a recognized Bogotá locality name.'
    if re.search(r'absorbed|former municipality|formerly independent|neighboring cities|neighbouring cities',near):
        return 'ambiguous','Former settlement or historical extent; present-day locality/neighborhood meaning is not explicit.'
    if locality:
        # Colloquial lists consisting only of recognized locality names are treated
        # as locality-scale, with their inferential basis explicitly recorded.
        match=list(re.finditer(r'\b(?:neighborhoods|neighbourhoods|areas|sections|districts)\s+(?:like|such as|including|of)?\s*',before))
        if match:
            group=before[match[-1].end():]+' '+g.norm(mention['raw_mention'])+' '+after[:150]
            members=[n for n in LOCALITIES if re.search(r'\b'+re.escape(g.norm(n))+r'\b',group)]
            mixed=[n for n in known_nonlocal if re.search(r'\b'+re.escape(g.norm(n))+r'\b',group)]
            if len(members)>=3 and not mixed:
                return 'ambiguous','Colloquial city-area list suggests locality scale, but neighborhood/locality meanings are not explicit enough to select a point.'
    if root=='La Candelaria' and re.search(r'historic|colonial|cobblestone|museums|museo|botero|gold museum|touris|hostels|old town|plaza|chorro',near):
        return 'historic_area','Historic/visitor-core context; separate published visitor reference point retained apart from the formal locality centroid.'
    if root=='Usaquén' and re.search(r'flea market|colonial|historic cent|historical cent|old town|sunday market',near):
        return 'neighborhood','Historic village/flea-market core identifies the neighborhood-scale reference, not the whole northern locality.'
    if locality:
        if re.search(r'\b(?:neighborhood|neighbourhood|barrio)(?:\s+(?:of|de))?$',before[-55:]) or re.match(r'\s*(?:neighborhood|neighbourhood|barrio)\b',after):
            return ('historic_area' if root=='La Candelaria' else 'neighborhood'),'Explicit singular neighborhood/barrio wording; La Candelaria uses its historic-area reference.'
        match=list(re.finditer(r'\b(?:neighborhoods|neighbourhoods|barrios)\s+(?:like|such as|including)?\s*',before))
        if match and len(before)-match[-1].end()<180:
            return 'ambiguous','Mixed or loosely labelled neighborhood list does not establish which geographic scale is intended.'
        return 'ambiguous','Bare name has both locality and neighborhood/urban-core meanings; context does not establish the scale.'
    if root=='Chapinero Central':return 'central_sector','Explicit central-sector name, distinct from the full locality.'
    if root in {'Zona G','Zona T','Zona Rosa'}:return 'urban_zone','Named informal urban/tourism zone; not treated as an official locality or UPZ.'
    if root in {'Ciudad Salitre','Centro Internacional'}:return 'sector','Published reference identifies a multi-block/multi-neighborhood urban sector.'
    return 'neighborhood','Specific named neighborhood/area without an equally named Bogotá locality; exact source reference still required.'

def infer_scope(root,mention,text,known_nonlocal):
    scope,reason=infer_scope_strict(root,mention,text,known_nonlocal)
    if not LOCALITY_DEFAULT_ENABLED or root not in LOCALITIES:return scope,reason
    # A district name embedded in another entity, or explicitly negated as the
    # intended place, is not silently turned into a genuine locality reference.
    if reason.startswith(('Embedded institution','Negated or contrasted')):return scope,reason
    if scope=='upz':return scope,reason
    start,end=int(mention['start_char']),int(mention['end_char'])
    before=g.norm(text[max(0,start-100):start]);after=g.norm(text[end:end+100])
    core=r'(?:historic|historical|old) (?:center|centre|town|village|core|quarter|district)'
    explicit_core=bool(re.search(r'\b'+core+r'(?: of)?$',before) or re.match(r'^(?:s )?(?:the )?'+core+r'\b',after)
        or re.search(r'\bcentro historico(?: de)?$',before) or re.match(r'^(?:centro historico)\b',after))
    if explicit_core:
        return ('historic_area' if root=='La Candelaria' else 'neighborhood'),'Explicitly named historic center/core: retain its specific area reference rather than the locality default.'
    if root=='Usaquén' and (re.match(r'^(?:s )?flea market\b',after) or re.search(r'\b(?:flea market|mercado de las pulgas)(?: of| de)?$',before)):
        return 'specific_market','Explicit flea-market location needs its own verified reference; it is not replaced by the whole locality centroid.'
    if scope=='locality':return scope,reason
    return 'locality','User-requested locality default: this is a recognized Bogotá localidad name; use the centroid of its full administrative extent unless a smaller location is explicitly identified.'

def run():
    OUT.mkdir(exist_ok=True)
    boundary=g.prepare_boundary(g.Client(False));places=g.read(g.INPUT/'canonical_places.csv');by_id={p['canonical_entity_id']:p for p in places}
    geo={r['canonical_entity_id']:r for r in g.read(g.BASE/'geocode_review.csv')}
    docs={d['doc_id']:d for d in g.read(g.ROOT/'outputs/required_place_extraction/run_1c2104c601763763/documents.csv')}
    groups=g.read(g.ROOT/'outputs/required_place_extraction/run_1c2104c601763763/kde_group_coverage.csv')
    membership={d:group['group_id'] for group in groups for d in group['doc_ids'].split(';')}
    mentions=[m for m in g.read(g.INPUT/'reviewed_mentions.csv') if m['decision']=='approve']
    gazetteer=build_gazetteer(places,boundary);refs=defaultdict(list)
    for entry in gazetteer:refs[(entry['root_name'],entry['scope'])].append(entry)
    target={p['canonical_entity_id'] for p in places if (LOCALITY_DEFAULT_ENABLED and root_name(p['canonical_name']) in LOCALITIES) or
        (geo[p['canonical_entity_id']]['status'].startswith('unresolved') and
        (p['feature_type'] in {'neighborhood','neighborhood_area','administrative_area'} or root_name(p['canonical_name']) in LOCALITIES or root_name(p['canonical_name']) in EXTRA_AREAS))}
    override_path=OUT/'manual_area_overrides.csv'
    if not override_path.exists():g.write(override_path,[],OVERRIDE_FIELDS)
    overrides={r['mention_id']:r for r in g.read(override_path) if r['decision'].strip()}
    unknown=set(overrides)-{m['mention_id'] for m in mentions}
    if unknown:raise ValueError('Unknown/out-of-scope manual area mention IDs: '+','.join(unknown))
    texts={};decisions=[]
    for m in mentions:
        if m['canonical_entity_id'] not in target and m['mention_id'] not in overrides:continue
        doc=m['doc_id']
        if doc not in texts:
            texts[doc]=(g.ROOT/m['input_text_path']).read_text(encoding='utf-8')
            if g.sha(texts[doc].encode())!=m['analysis_text_sha256']:raise ValueError('Source text changed: '+doc)
        root=root_name(m['canonical_name']);scope,reason=infer_scope(root,m,texts[doc],EXTRA_AREAS- set(LOCALITIES))
        if m['canonical_entity_id'] not in target:scope,reason='ambiguous','Explicit manual spatial exception to canonical-level geocoding.'
        options=refs[(root,scope)]
        # Duplicate providers at the same point are allowed only if co-located;
        # otherwise uncertainty is retained rather than selecting the first.
        option=options[0] if len(options)==1 else None
        manual=overrides.get(m['mention_id']);basis='context_rules_and_verified_area_reference'
        if reason.startswith('User-requested locality default:'):basis='user_requested_locality_centroid_default'
        status='resolved_inside' if option else 'unresolved_scope' if scope=='ambiguous' else 'unresolved_reference'
        if manual:
            if manual['analysis_text_sha256']!=m['analysis_text_sha256']:raise ValueError('Stale manual area review: '+m['mention_id'])
            if manual['decision']=='approve':
                option=next((e for e in gazetteer if e['gazetteer_entity_id']==manual['gazetteer_entity_id']),None)
                if option is None:raise ValueError('Manual area approval needs a known gazetteer entity.')
                scope=option['scope'];status='resolved_inside'
            elif manual['decision']=='uncertain':option=None;status='unresolved_manual'
            else:raise ValueError('Manual area decision must be approve or uncertain.')
            basis='manual_area_override';reason=manual['notes']
        row={'mention_id':m['mention_id'],'doc_id':doc,'source_canonical_entity_id':m['canonical_entity_id'],'source_canonical_name':m['canonical_name'],
            'raw_mention':m['raw_mention'],'analysis_text_sha256':m['analysis_text_sha256'],'start_char':m['start_char'],'end_char':m['end_char'],
            'scope':scope,'status':status,'spatial_entity_id':option['gazetteer_entity_id'] if option else '',
            'spatial_name':option['spatial_name'] if option else '',**{k:option[k] if option else '' for k in ['longitude','latitude','point_method','source_url']},
            'reason':reason if option else reason+' No unique verified reference for this scope.' ,'review_basis':basis,
            'source_context':m['source_context'],'input_text_path':m['input_text_path']}
        decisions.append(row)
    g.write(OUT/'area_mention_decisions.csv',decisions,DECISION_FIELDS)
    g.write(OUT/'unresolved_area_mentions.csv',[r for r in decisions if r['status']!='resolved_inside'],DECISION_FIELDS)
    units=defaultdict(list)
    for r in decisions:
        if r['status']!='resolved_inside':units[(r['source_canonical_entity_id'],r['scope'],r['status'],r['reason'],r['source_context'])].append(r)
    unit_rows=[]
    for key,members in units.items():
        first=members[0]
        unit_rows.append({'review_unit_id':'U_'+g.sha(json.dumps(key,ensure_ascii=False).encode())[:16],
            'source_canonical_name':first['source_canonical_name'],'scope':first['scope'],'status':first['status'],'reason':first['reason'],
            'mentions':len(members),'doc_ids':';'.join(sorted({r['doc_id'] for r in members})),
            'mention_ids':';'.join(r['mention_id'] for r in members),'source_context':first['source_context']})
    unit_rows.sort(key=lambda r:-r['mentions'])
    g.write(OUT/'grouped_review_examples.csv',unit_rows,['review_unit_id','source_canonical_name','scope','status','reason','mentions','doc_ids','mention_ids','source_context'])
    decision_by_id={r['mention_id']:r for r in decisions}
    spatial=[]
    for m in mentions:
        p=geo[m['canonical_entity_id']];area=decision_by_id.get(m['mention_id']);d=docs[m['doc_id']]
        row={'mention_id':m['mention_id'],'doc_id':m['doc_id'],'group_id':membership[m['doc_id']],
            'source_canonical_entity_id':m['canonical_entity_id'],'source_canonical_name':m['canonical_name'],'raw_mention':m['raw_mention'],
            'start_char':m['start_char'],'end_char':m['end_char'],'analysis_text_sha256':m['analysis_text_sha256'],
            **{k:d[k] for k in ['corpus','model_or_source','perspective','temperature','reasoning','repetition','input_text_path']},
            'description_source_url':d['source_url'],'description_source_locator':d['source_locator'],
            'spatial_entity_id':'','spatial_name':'','longitude':'','latitude':'','point_method':'','source_url':'',
            'spatial_status':'unresolved','resolution_basis':'unresolved_canonical_identity'}
        if m['mention_id'] in overrides:
            if area and area['status']=='resolved_inside':
                row.update(spatial_status='approved_inside',resolution_basis='manual_area_scope')
                for k in ['spatial_entity_id','spatial_name','longitude','latitude','point_method','source_url']:row[k]=area[k]
            else:row['resolution_basis']='manual_spatial_uncertainty'
        elif LOCALITY_DEFAULT_ENABLED and root_name(m['canonical_name']) in LOCALITIES:
            if area and area['status']=='resolved_inside':
                row.update(spatial_status='approved_inside',resolution_basis='locality_policy_area_scope')
                for k in ['spatial_entity_id','spatial_name','longitude','latitude','point_method','source_url']:row[k]=area[k]
            else:row['resolution_basis']='explicit_area_or_nonarea_exception'
        elif p['status']=='approved_inside':
            row.update(spatial_entity_id=m['canonical_entity_id'],spatial_name=m['canonical_name'],spatial_status='approved_inside',resolution_basis='canonical_geocoding')
            for k in ['longitude','latitude','point_method','source_url']:row[k]=p[k]
        elif area and area['status']=='resolved_inside':
            row.update(spatial_status='approved_inside',resolution_basis='occurrence_area_scope')
            for k in ['spatial_entity_id','spatial_name','longitude','latitude','point_method','source_url']:row[k]=area[k]
        elif p['status'] in {'approved_identity_outside_boundary','excluded_nonstudy_country'}:
            row.update(spatial_status='excluded_outside_study',resolution_basis=p['status'])
        spatial.append(row)
    g.write(OUT/'spatial_mentions.csv',spatial,list(spatial[0]))
    resolved=[r for r in spatial if r['spatial_status']=='approved_inside'];lookup={r['spatial_entity_id']:r for r in resolved}
    for key,file in [('doc_id','spatial_counts_per_document.csv'),('group_id','spatial_counts_per_kde_group.csv')]:
        counter=Counter((r[key],r['spatial_entity_id']) for r in resolved)
        rows=[{key:k,'spatial_entity_id':entity,'spatial_name':lookup[entity]['spatial_name'],'mention_count':n,
            'longitude':lookup[entity]['longitude'],'latitude':lookup[entity]['latitude'],'point_method':lookup[entity]['point_method'],
            'source_url':lookup[entity]['source_url']} for (k,entity),n in sorted(counter.items())]
        g.write(OUT/file,rows,[key,'spatial_entity_id','spatial_name','mention_count','longitude','latitude','point_method','source_url'])
    coverage=[]
    for group in groups:
        rows=[r for r in spatial if r['group_id']==group['group_id']];n=sum(r['spatial_status']=='approved_inside' for r in rows)
        coverage.append({**group,'accepted_name_mentions':len(rows),'resolved_inside_mentions':n,'unresolved_mentions':sum(r['spatial_status']=='unresolved' for r in rows),
            'outside_mentions':sum(r['spatial_status']=='excluded_outside_study' for r in rows),'resolved_percentage':round(100*n/len(rows),2) if rows else '',
            'coverage_status':'no_accepted_place_mentions' if not rows else 'has_accepted_place_mentions'})
    g.write(OUT/'spatial_group_coverage.csv',coverage,list(coverage[0]))
    summary={'processed_at':g.now(),'policy_id':LOCALITY_POLICY_ID if LOCALITY_DEFAULT_ENABLED else 'strict_context_policy',
        'locality_default_enabled':LOCALITY_DEFAULT_ENABLED,
        'defaulted_locality_mentions':sum(r['review_basis']=='user_requested_locality_centroid_default' for r in decisions),
        'accepted_mentions':len(mentions),'area_mentions_reviewed':len(decisions),'area_statuses':dict(Counter(r['status'] for r in decisions)),
        'resolved_area_mentions':sum(r['status']=='resolved_inside' for r in decisions),'scope_counts':dict(Counter(r['scope'] for r in decisions)),
        'unresolved_review_units':len(unit_rows),
        'canonical_only_resolved_mentions':sum(r['resolution_basis']=='canonical_geocoding' for r in spatial),
        'combined_resolved_mentions':len(resolved),'combined_coverage_percent':round(100*len(resolved)/len(mentions),2),
        'spatial_entities':len(lookup),'llm_groups':sum(g['corpus']=='llm' for g in groups),'gazetteer_entries':len(gazetteer),
        'area_resolution_by_point_method':dict(Counter(r['point_method'] for r in decisions if r['status']=='resolved_inside')),
        'internal_landmark_proxy_mentions':sum(r['point_method']=='documented_internal_landmark_reference' for r in decisions if r['status']=='resolved_inside'),
        'combined_resolved_without_internal_landmark_proxies':sum(r['point_method']!='documented_internal_landmark_reference' for r in resolved),
        'combined_coverage_without_internal_landmark_proxies':round(100*sum(r['point_method']!='documented_internal_landmark_reference' for r in resolved)/len(mentions),2),
        'input_fingerprints':{str(p.relative_to(g.ROOT)):g.sha(p.read_bytes()) for p in [g.INPUT/'reviewed_mentions.csv',g.BASE/'geocode_review.csv',g.BASE/'bogota_boundary.geojson',
            g.ROOT/'outputs/required_place_extraction/run_1c2104c601763763/documents.csv',g.ROOT/'outputs/required_place_extraction/run_1c2104c601763763/kde_group_coverage.csv',
            override_path,OUT/'gazetteer.csv',OUT/'wikipedia_articles.json',Path(__file__)]+sorted((OUT/'lookups').glob('*.json'))+sorted(GAZETTEER_INPUT_FILES)},
        'method':'User-directed locality-centroid default for recognized Bogotá localidad names, with explicitly specified smaller locations retained. Other names use context rules and checked references. Original names and mention IDs are preserved. No full-text LLM/API requests.',
        'limitations':['District-level default is a documented assumption, not proof of the author intended extent','Locality polygons are OSM administrative geometries, not certified government boundary files','Published visitor points for other areas are not centroids','No independent accuracy study','Georeferencing does not establish narrative factual correctness']}
    g.save(OUT/'summary.json',summary)
    build_report(decisions,summary)
    print(json.dumps({k:v for k,v in summary.items() if k!='input_fingerprints'},ensure_ascii=True),flush=True)

def build_report(rows,summary):
    by_name=defaultdict(Counter)
    for r in rows:by_name[r['source_canonical_name']][r['status']]+=1
    blocks=['''<!doctype html><html lang="en"><meta charset="utf-8"><title>Area meaning review</title><style>body{font:16px/1.5 system-ui;background:white;color:#182b3b;margin:24px}table{border-collapse:collapse;width:100%}td,th{padding:10px;border:1px solid #cbd4dd;vertical-align:top;text-align:left}th{background:#e9f1f8;position:sticky;top:0}tr:nth-child(even){background:#f5f8fb}summary{color:#07559c;cursor:pointer;font-weight:600}a{color:#07559c}input,select{font:inherit;padding:9px;margin:8px}.wrap{overflow:auto;max-height:72vh}.context{white-space:pre-wrap;max-width:900px}h1,h2{color:#153c59}</style><h1>Area meaning and representative points</h1>''']
    blocks.append('<p>'+str(summary['resolved_area_mentions'])+' additional area mentions resolved. Combined point coverage: <b>'+str(summary['combined_resolved_mentions'])+' / '+str(summary['accepted_mentions'])+' ('+str(summary['combined_coverage_percent'])+'%)</b>. Scope rules and published points are not independent ground verification.</p>')
    blocks.append('<p><b>Current policy:</b> recognized Bogotá localidad names use the centroid of the full OSM administrative locality extent by default, even when a description loosely calls them neighborhoods. A clearly specified smaller location retains its own reference. OSM boundaries are not certified government boundary files. Original canonical names, documents, exact spans and perspective metadata remain intact. Published visitor points for other areas are not claimed as area centroids.</p><p><a href="gazetteer.csv">Geographic references</a> | <a href="spatial_group_coverage.csv">Per-group coverage</a> | <a href="unresolved_area_mentions.csv">Unresolved mentions</a> | <a href="manual_area_overrides.csv">Manual corrections</a></p>')
    blocks.append('<h2>Progress by name</h2><table><tr><th>Name</th><th>Resolved mentions</th><th>Still uncertain</th></tr>'+''.join('<tr><td>'+html.escape(name)+'</td><td>'+str(c['resolved_inside'])+'</td><td>'+str(sum(c.values())-c['resolved_inside'])+'</td></tr>' for name,c in sorted(by_name.items(),key=lambda item:-sum(item[1].values())))+'</table>')
    blocks.append('<h2>Mention decisions</h2><p>Click <b>Read original context</b> to expand each example.</p><input id="q" placeholder="Filter name, document, scope or reason"><select id="s"><option value="">All</option><option value="resolved_inside">Resolved</option><option value="unresolved">Unresolved</option></select><div class="wrap"><table id="cases"><thead><tr><th>Name / document</th><th>Scope</th><th>Status / reason</th><th>Reference</th><th>Context</th></tr></thead><tbody>')
    for r in rows:
        context='<details><summary>Read original context</summary><div class="context">'+html.escape(r['source_context'])+'</div><p>'+html.escape(r['mention_id'])+'; characters '+r['start_char']+'–'+r['end_char']+'</p></details>'
        reference='<a href="'+html.escape(r['source_url'],quote=True)+'">'+html.escape(r['spatial_name'])+'</a><br>'+str(r['latitude'])+', '+str(r['longitude'])+'<br>'+html.escape(r['point_method']) if r['source_url'] else ''
        blocks.append('<tr data-status="'+r['status']+'">'+''.join('<td>'+value+'</td>' for value in [html.escape(r['source_canonical_name'])+'<br>'+r['doc_id'],html.escape(r['scope']),html.escape(r['status'])+'<br>'+html.escape(r['reason']),reference,context])+'</tr>')
    blocks.append('''</tbody></table></div><script>function filter(){let q=document.getElementById('q').value.toLowerCase(),s=document.getElementById('s').value;document.querySelectorAll('#cases tbody tr').forEach(r=>r.hidden=!(r.textContent.toLowerCase().includes(q)&&r.dataset.status.includes(s)))}document.getElementById('q').oninput=filter;document.getElementById('s').onchange=filter;</script></html>''')
    (OUT/'area_review.html').write_text(''.join(blocks),encoding='utf-8')

if __name__=='__main__':
    with FileLock(str(g.BASE/'.geocoding.lock'),timeout=0):run()
