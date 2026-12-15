"""Read the user-supplied QGIS GeoPackage and derive named-road centroids offline.

No GDAL dependency is required: read-only SQLite + GeoPackage binary header/WKB.
The original GeoPackage, narratives, normalization IDs and counts are preserved.
"""
from collections import Counter,defaultdict
from functools import lru_cache
import json
import importlib.metadata
import platform
import re
import shutil
import sqlite3
import struct
from pathlib import Path
from filelock import FileLock
from shapely import from_wkb
from shapely.geometry import mapping
from shapely.ops import unary_union,transform
from pyproj import Transformer
import geocode_required_places as g

SOURCE=g.ROOT/'data/osm/bogota_roads.gpkg'
OUT=g.BASE/'local_roads_v1'
FIELDS=['name','name:es','name:en','alt_name','alt_name1','alt_name_1','alt_name2','alt_name:en','official_name','short_name','loc_name','local_name','nat_name','old_name','street:name','street:old_name']
ROAD_TYPES={'motorway','motorway_link','trunk','trunk_link','primary','primary_link','secondary','secondary_link','tertiary','tertiary_link','residential','unclassified','living_street','road','service','pedestrian','footway','path','steps','cycleway','corridor','track','construction'}

def identifier(value):return '"'+value.replace('"','""')+'"'
def gpkg_geometry(blob,expected_srs):
    if blob[:2]!=b'GP' or blob[2]!=0:raise ValueError('Unsupported GeoPackage geometry header')
    flags=blob[3]
    if flags&16:return None
    if flags&32:raise ValueError('Extended geometry is unsupported')
    srs=struct.unpack(('<' if flags&1 else '>')+'i',blob[4:8])[0]
    if srs!=expected_srs:raise ValueError('Per-feature CRS differs from layer CRS')
    envelope=(flags>>1)&7
    size={0:0,1:32,2:48,3:48,4:64}.get(envelope)
    if size is None:raise ValueError('Invalid GeoPackage envelope flag')
    return from_wkb(blob[8+size:])

@lru_cache(maxsize=100000)
def name_key(name):
    # Preserve lettered streets and Sur/Este qualifiers. Only safe grid prefixes
    # and Spanish ordinal names are standardized; no fuzzy road matching.
    name=str(name).replace('ª','').replace('º','').replace('°','')
    n=g.norm(name)
    n=re.sub(r'^(?:la|el)\s+','',n)
    n=re.sub(r'^(?:av\.?\s+|avenida\s+)(?=(?:calle|carrera)\s)', '',n)
    n=re.sub(r'^(?:cra|kr|cr)\s+', 'carrera ',n)
    n=re.sub(r'^(?:cl|cll)\s+', 'calle ',n)
    n=re.sub(r'^(?:tv|transv)\s+', 'transversal ',n)
    for word,num in [('septima','7'),('octava','8'),('decima','10')]:
        n=re.sub(r'^(calle|carrera) '+word+r'$',r'\g<1> '+num,n)
    grid=re.fullmatch(r'(calle|carrera|transversal|diagonal)\s*(\d+)\s*([a-z]?)(?:\s+(sur|este))?',n)
    if grid:n=grid[1]+' '+grid[2]+grid[3]+(' '+grid[4] if grid[4] else '')
    return n

def run():
    OUT.mkdir(exist_ok=True)
    source_hash=g.sha(SOURCE.read_bytes())
    provenance_path=OUT/'provenance.json'
    if provenance_path.exists() and json.loads(provenance_path.read_text(encoding='utf-8'))['source_sha256']!=source_hash:
        raise ValueError('Source GeoPackage changed; preserve this run and create a new version for review.')
    boundary=g.prepare_boundary(g.Client(False))
    places=[p for p in g.read(g.INPUT/'canonical_places.csv') if p['feature_type'] in {'road','road_corridor','pedestrian_corridor'}]
    by_key=defaultdict(set);excluded_aliases=[]
    for p in places:
        main=re.sub(r'\s*\([^)]*\)','',p['canonical_name']).strip();base=name_key(main)
        names=[main]+list(json.loads(p['spellings']))
        grid=re.fullmatch(r'(calle|carrera|transversal|diagonal) (\d+[a-z]?)(?: (sur|este))?',base)
        for name in names:
            n=name_key(re.sub(r'\s*\([^)]*\)','',name))
            other=re.fullmatch(r'(calle|carrera|transversal|diagonal) (\d+[a-z]?)(?: (sur|este))?',n)
            if grid and other and n!=base:
                excluded_aliases.append({'canonical_entity_id':p['canonical_entity_id'],'alias':name,'reason':'Conflicting grid number/letter/qualifier; not assumed to be an ordinal or equivalent road.'});continue
            by_key[n].add(p['canonical_entity_id'])
    grouped=defaultdict(dict);matches=[];stats=Counter()
    connection=sqlite3.connect(SOURCE.resolve().as_uri()+'?mode=ro',uri=True)
    layers=connection.execute('select table_name,column_name,geometry_type_name,srs_id from gpkg_geometry_columns').fetchall()
    if len(layers)!=1:raise ValueError('Choose a unique road layer explicitly')
    table,geometry_column,geometry_type,srs=layers[0]
    if geometry_type not in {'LINESTRING','MULTILINESTRING'}:raise ValueError('Expected line geometry')
    extent=connection.execute('select min_x,min_y,max_x,max_y,last_change from gpkg_contents where table_name=?',(table,)).fetchone()
    columns={r[1] for r in connection.execute('pragma table_info('+identifier(table)+')')}
    names=[n for n in FIELDS if n in columns]
    selected=['fid',geometry_column,'osm_id','highway']+names
    if not set(selected)<=columns:raise ValueError('Missing road IDs, name fields or geometry')
    to_wgs=Transformer.from_crs(srs,4326,always_xy=True).transform if srs!=4326 else None
    for row in connection.execute('select '+','.join(identifier(c) for c in selected)+' from '+identifier(table)):
        stats['features_read']+=1
        fid,blob,osm_id,highway,*values=row
        if highway not in ROAD_TYPES:continue
        hit=defaultdict(list)
        for field,value in zip(names,values):
            if value:
                for variant in value.split(';'):
                    for pid in by_key.get(name_key(variant),()):hit[pid].append((field,variant))
        if not hit:continue
        geom=gpkg_geometry(blob,srs)
        if geom is None or geom.is_empty:continue
        if geom.geom_type not in {'LineString','MultiLineString'}:raise ValueError('Unexpected feature geometry')
        if to_wgs:geom=transform(to_wgs,geom)
        for pid,matched in hit.items():
            grouped[pid][fid]=(geom,osm_id,highway)
            matches.append({'canonical_entity_id':pid,'gpkg_fid':fid,'osm_way_id':osm_id,'highway':highway,
                'matched_names':json.dumps(matched,ensure_ascii=False)})
    connection.close()
    forward=Transformer.from_crs(4326,32618,always_xy=True).transform
    reviews={r['canonical_entity_id']:r for r in g.read(g.BASE/'geocode_review.csv')}
    decisions={r['canonical_entity_id']:r for r in g.read(g.BASE/'assistant_geocode_decisions.csv')}
    audit_path=g.BASE/'review_pass_v1/candidate_review.csv';audits=g.read(audit_path)
    audit_by_id={(a['canonical_entity_id'],a['candidate_id']):a for a in audits}
    centroids=[];point_features=[]
    for p in places:
        pid=p['canonical_entity_id'];parts=grouped.get(pid,{})
        row={'canonical_entity_id':pid,'canonical_name':p['canonical_name'],'mentions':p['mentions'],'matched_segments':len(parts)}
        if not parts:
            row.update(status='no_local_name_match');centroids.append(row);continue
        geom=unary_union([part[0] for part in parts.values()])
        point=g.representative(mapping(geom),boundary,road_centroid=True)
        projected=transform(forward,geom)
        diagnostic=projected.buffer(20)
        components=list(diagnostic.geoms) if diagnostic.geom_type=='MultiPolygon' else [diagnostic]
        share=max(projected.intersection(c).length for c in components)/projected.length if projected.length else 0
        cid='local_osm_road_union/'+pid+'/'+source_hash[:12]
        source_url=f"https://www.openstreetmap.org/?mlat={point['latitude']:.7f}&mlon={point['longitude']:.7f}#map=13/{point['latitude']:.7f}/{point['longitude']:.7f}"
        warnings='Centroid of the union of matching named OSM segments in the supplied extract; mapped-name/tag completeness is not independently established.'
        if len(components)>1:warnings+=f' Geometry has {len(components)} components at 20 m connectivity tolerance; all matched named parts contribute to the centroid.'
        candidate={'candidate_id':cid,'provider_name':p['canonical_name'],'display_name':p['canonical_name']+' — local OSM named-road geometry',
            'category':'highway','type':'named_road_union','source_url':source_url,'match_similarity':1.0,
            'feature_type_compatible':True,'point_policy':'road_centroid','warning':warnings,
            'local_source':'data/osm/bogota_roads.gpkg','local_source_sha256':source_hash,'matched_segment_count':len(parts),
            'osm_way_ids':sorted({str(part[1]) for part in parts.values()}),**point}
        path=g.BASE/'entities'/(pid+'.json');record=json.loads(path.read_text(encoding='utf-8'))
        backup=OUT/'original_entities'/path.name;backup.parent.mkdir(exist_ok=True)
        if not backup.exists():shutil.copy2(path,backup)
        record['candidates']=[c for c in record['candidates'] if c['candidate_id']!=cid]+[candidate]
        record['status']='candidates_need_review';g.save(path,record)
        reason='Local OSM road centroid: exact canonical/accepted alias or safe grid-prefix match; all matched named segments dissolved before centroid calculation in EPSG:32618. '+point['point_method']+'. '+warnings
        if point['feature_intersects_boundary']:
            # Explicitly record this methodology-based derived coordinate. Export
            # preserves user edits over generated assistant decisions as before.
            decisions[pid]={'canonical_entity_id':pid,'input_sha256':g.place_fingerprint(p),'canonical_name':p['canonical_name'],
                'review_decision':'approve','selected_candidate_id':cid,'review_notes':reason+' Source SHA256: '+source_hash}
            outcome='approve'
        else:outcome='unresolved'
        audit_by_id[(pid,cid)]={'canonical_entity_id':pid,'canonical_name':p['canonical_name'],'candidate_id':cid,'provider_name':p['canonical_name'],
            'provider_type':'named_road_union','inside_boundary':point['inside_boundary'],'candidate_decision':outcome,'reason':reason,
            'review_basis':'local_named_geometry_projected_centroid','source_url':source_url}
        row.update(status='centroid_inside' if point['inside_boundary'] else 'outside_city',longitude=point['longitude'],latitude=point['latitude'],
            point_method=point['point_method'],length_km=round(projected.length/1000,4),component_count=len(components),largest_component_length_share=round(share,4),
            candidate_id=cid,source_url=source_url)
        centroids.append(row)
        point_features.append({'type':'Feature','properties':row,'geometry':{'type':'Point','coordinates':[point['longitude'],point['latitude']]}})
    g.write(OUT/'matched_segments.csv',matches,['canonical_entity_id','gpkg_fid','osm_way_id','highway','matched_names'])
    g.write(OUT/'excluded_aliases.csv',excluded_aliases,['canonical_entity_id','alias','reason'])
    g.write(OUT/'road_centroids.csv',centroids,['canonical_entity_id','canonical_name','mentions','status','matched_segments','longitude','latitude','point_method','length_km','component_count','largest_component_length_share','candidate_id','source_url'])
    g.save(OUT/'road_centroids.geojson',{'type':'FeatureCollection','features':point_features})
    g.write(g.BASE/'assistant_geocode_decisions.csv',list(decisions.values()),['canonical_entity_id','input_sha256','canonical_name','review_decision','selected_candidate_id','review_notes'])
    audit_rows=list(audit_by_id.values());g.write(audit_path,audit_rows,list(audits[0]))
    summary={'processed_at':g.now(),'source_sha256':source_hash,'source_file':'data/osm/bogota_roads.gpkg','layer':table,'source_crs':srs,
        'source_extent_and_last_change':extent,'source_features':stats['features_read'],'road_identities':len(places),
        'outcomes':dict(Counter(r['status'] for r in centroids)),'matched_segment_assignments':len(matches),
        'centroid_crs':'EPSG:32618','coordinate_crs':'EPSG:4326','network_requests':0,
        'software_versions':{'python':platform.python_version(),'sqlite':sqlite3.sqlite_version,'shapely':importlib.metadata.version('shapely'),'pyproj':importlib.metadata.version('pyproj')},
        'code_sha256':g.sha(Path(__file__).read_bytes()),'geocoder_code_sha256':g.sha(Path(g.__file__).read_bytes()),
        'method':'Union of exact canonical/accepted alias and safe grid-prefix matched OSM lines; projected length-weighted centroid. Off-line centroids are allowed when inside city. Outside-city centroids use city-clipped geometry then an in-city road point if needed.',
        'limitations':['Extract and OSM name completeness unverified','Disconnected matching parts are retained and reported, not silently reduced to one segment','Ambiguous conflicting grid-letter aliases are excluded','No fuzzy name matching or manual coordinate guessing'],
        'attribution':'© OpenStreetMap contributors, ODbL 1.0; user-supplied QGIS export'}
    g.save(provenance_path,summary);print(json.dumps(summary,ensure_ascii=True),flush=True)

if __name__=='__main__':
    with FileLock(str(g.BASE/'.geocoding.lock'),timeout=0):run()
