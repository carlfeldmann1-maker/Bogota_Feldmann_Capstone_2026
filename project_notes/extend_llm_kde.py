"""Extend the original KDE series with cached geocodes and offline road geometry."""
import argparse
import json
import re
import shutil
import sqlite3
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache

from pyproj import Transformer
from shapely.geometry import Point, mapping
from shapely.ops import transform, unary_union

import geocode_required_places as geo
import import_local_osm_roads as roads
import kde_mapping as kde
import normalize_required_places as names

ROOT = geo.ROOT
OUT = ROOT / 'outputs/kde_llm_extension'
PREVIOUS = ROOT / 'outputs/kde_maps'
POINTS = geo.BASE / 'best_fit_v1/spatial_mentions.csv'
INPUTS = ROOT / 'outputs/semantic_signature_complete/normalization_audit.csv'
MANIFEST = ROOT / 'outputs/semantic_embeddings/document_manifest.csv'
MAPPED = {'approved_inside', 'assigned_inside_best_fit'}
LOCALITIES = {names.norm(n) for n in ('Chapinero','La Candelaria','Usaquén','Suba','Santa Fe','Teusaquillo','Ciudad Bolívar',
                                     'Bosa','Kennedy','Usme','Fontibón','Engativá','San Cristóbal','Rafael Uribe Uribe')}


def local_road_points(wanted, boundary):
    """Reuse the original exact grid-name matching and line centroid policy."""
    if not wanted:
        return {}
    found = defaultdict(list)
    osm_ids = defaultdict(set)
    with sqlite3.connect(roads.SOURCE.resolve().as_uri()+'?mode=ro', uri=True) as db:
        table,geom,_,srid=db.execute('select table_name,column_name,geometry_type_name,srs_id from gpkg_geometry_columns').fetchone()
        id_ = roads.identifier
        columns={r[1] for r in db.execute('pragma table_info('+id_(table)+')')}
        namecols=[name for name in roads.FIELDS if name in columns]
        convert=Transformer.from_crs(srid,4326,always_xy=True).transform
        query = 'select '+','.join(id_(n) for n in (geom,'osm_id','highway',*namecols))+' from '+id_(table)
        for blob,osm_id,highway,*fields in db.execute(query):
            if highway not in roads.ROAD_TYPES:
                continue
            hits={roads.name_key(v) for field in fields if field for v in field.split(';')} & wanted
            if not hits:
                continue
            shape=roads.gpkg_geometry(blob,srid)
            if shape is None or shape.is_empty:
                continue
            for key in hits:
                found[key].append(transform(convert,shape) if srid!=4326 else shape)
                osm_ids[key].add(str(osm_id))
    points={}
    for key,parts in found.items():
        result=geo.representative(mapping(unary_union(parts)),boundary,road_centroid=True)
        if result['inside_boundary'] and result['feature_intersects_boundary']:
            points[key]={**result,'source_url':'https://www.openstreetmap.org/?mlat='+str(result['latitude'])+'&mlon='+str(result['longitude']),
                         'source_osm_ids':';'.join(sorted(osm_ids[key]))}
    return points


def prepare():
    OUT.mkdir(exist_ok=True)
    boundary=geo.prepare_boundary(geo.Client(False))
    old_groups=[r for r in geo.read(PREVIOUS/'group_manifest.csv') if r['corpus']=='llm']
    old_docs={d for r in old_groups for d in r['doc_ids'].split(';')}
    docs={r['doc_id']:r for r in geo.read(MANIFEST) if r['doc_id'] not in old_docs}
    assert len(old_groups)==112 and len(old_docs)==560 and len(docs)==880
    configurations=defaultdict(list)
    for row in docs.values():
        configurations[tuple(row[k] for k in ('model_or_source','temperature','reasoning','perspective'))].append(row)
    assert len(configurations)==176
    groups=[]
    for i,((model,temp,reason,perspective),rows) in enumerate(configurations.items(),113):
        rows=sorted(rows,key=lambda r:int(r['repetition']))
        assert [int(r['repetition']) for r in rows]==[1,2,3,4,5]
        groups.append({'group_id':f'LLM_{i:03d}','corpus':'llm','comparison':'additional_configuration',
                       'model':model,'perspective':perspective,'temperature':temp,'reasoning':reason,
                       'doc_ids':';'.join(r['doc_id'] for r in rows),'display_name':model+' | '+perspective,
                       'documents':5,'grouping_basis':'same model/configuration/perspective, all five repetitions'})
    membership={doc:r['group_id'] for r in groups for doc in r['doc_ids'].split(';')}

    old=geo.read(POINTS)
    by_id=defaultdict(list)
    by_name=defaultdict(list)
    by_spatial_name=defaultdict(list)
    for r in old:
        by_id[r['canonical_entity_id']].append(r)
        by_name[names.norm(r['canonical_name'])].append(r)
        if r['mapping_included']=='True' and r['spatial_name']:
            by_spatial_name[names.norm(r['spatial_name'])].append(r)

    def previous_references(row):
        key=names.norm(row['canonical_name'])
        return by_id.get(row['canonical_id']) or by_name.get(key) or by_spatial_name.get(key,[])

    source=[r for r in geo.read(INPUTS) if r['kind']=='places' and r['doc_id'] in docs]
    road_names=set()
    for r in source:
        if r['review_decision'] not in {'retain','literal'}:
            continue
        key=roads.name_key(r['canonical_name'])
        if not previous_references(r) and re.fullmatch(r'(calle|carrera|transversal|diagonal) \d+[a-z]?(?: (sur|este))?',key):
            road_names.add(key)
    road_points=local_road_points(road_names,boundary)

    def reused(previous,row):
        if not previous:
            return None
        active=[r for r in previous if r['mapping_included']=='True']
        statuses={r['spatial_status'] for r in previous}
        if not active:
            if len(statuses)==1 and next(iter(statuses)).startswith('excluded_'):
                return previous[0]
            return None
        if statuses- MAPPED - {'unresolved'}:
            return None
        key=names.norm(row['canonical_name'])
        if key in LOCALITIES:
            before=names.norm(row['source_context'].split(row['raw_mention'],1)[0]) if row['raw_mention'] in row['source_context'] else ''
            fine=bool(re.search(r'(?:barrio|neighbou?rhood)(?: (?:of|de))?$',before))
            desired=[r for r in active if names.norm(r['spatial_name']).startswith('barrio ' if fine else 'localidad ')]
            if desired:
                active=desired
            elif fine and any(names.norm(r['spatial_name']).startswith('localidad ') for r in active):
                return None
        # Collapse machine-precision differences only (eight decimal degrees
        # is about a millimetre), not nearby independent features.
        points={(round(float(r['longitude']),8),round(float(r['latitude']),8)) for r in active}
        if len(points)==1:
            return next((r for r in active if r['spatial_status']=='approved_inside'),active[0])
        return None

    mentions=[]
    for row in source:
        d=row['doc_id']
        assert row['extraction_text_sha256']==docs[d]['input_sha256']
        name=row['canonical_name']
        raw=row['raw_mention']
        item={**row,'mention_id':'EXT_'+geo.sha(f'{d}:{row["start"]}:{row["end"]}'.encode())[:20],
              'kde_group_id':membership[d],'longitude':'','latitude':'','source_url':'','point_method':'',
              'spatial_name':'','uses_operational_proxy':'False','source_mention_id':'','source_osm_ids':'',
              'spatial_status':'unresolved','mapping_included':'False','geocode_basis':'no unique reviewed point'}
        if row['review_decision']=='exclude':
            item.update(spatial_status='excluded_nonspecific_detection',geocode_basis=row['review_reason'])
        elif row['review_decision']=='hold':
            item['geocode_basis']='normalization held: '+row['review_reason']
        else:
            previous=previous_references(row)
            picked=reused(previous,row)
            if picked:
                for key in ('longitude','latitude','source_url','point_method','spatial_name','uses_operational_proxy',
                            'spatial_status','mapping_included'):
                    item[key]=picked[key]
                item.update(source_mention_id=picked['mention_id'],geocode_basis='reused existing reviewed reference')
            elif not previous and roads.name_key(name) in road_points:
                point=road_points[roads.name_key(name)]
                item.update({k:point[k] for k in ('longitude','latitude','source_url','point_method','source_osm_ids')})
                item.update(spatial_status='approved_inside',mapping_included='True',spatial_name=name,
                            geocode_basis='local OSM exact named-road geometry')
        if item['mapping_included']=='True':
            assert boundary.covers(Point(float(item['longitude']),float(item['latitude'])))
        mentions.append(item)
    assert len({r['mention_id'] for r in mentions})==len(mentions)
    by_group=defaultdict(list)
    for row in mentions:
        by_group[row['kde_group_id']].append(row)
    weighted=[]
    for group in groups:
        rows=by_group[group['group_id']]
        mapped=[r for r in rows if r['mapping_included']=='True']
        buckets=defaultdict(list)
        for row in mapped:
            buckets[(float(row['longitude']),float(row['latitude']))].append(row)
        counts=Counter(r['spatial_status'] for r in rows)
        group.update(registered_mentions=len(rows),mapped_mentions=len(mapped),unique_locations=len(buckets),
                     new_best_fit_mentions=counts['assigned_inside_best_fit'],
                     representative_proxy_mentions=sum(r['uses_operational_proxy']=='True' for r in mapped),
                     unresolved_mentions=counts['unresolved'],outside_city_mentions=counts['excluded_outside_study'],
                     broad_region_exclusions=counts['excluded_broad_region'],nonspecific_exclusions=counts['excluded_nonspecific_detection'],
                     map_status='no_local_mentions' if not mapped else 'sparse_exploratory' if len(buckets)<3 else 'ready')
        for (lon,lat),batch in buckets.items():
            x,y=kde.FORWARD.transform(lon,lat)
            weighted.append({'group_id':group['group_id'],'longitude':lon,'latitude':lat,'easting_m':x,'northing_m':y,
                             'mention_count':len(batch),'new_best_fit_mentions':sum(r['spatial_status']=='assigned_inside_best_fit' for r in batch),
                             'place_names':'; '.join(sorted({r['canonical_name'] for r in batch})),
                             'mention_ids':';'.join(r['mention_id'] for r in batch),
                             'doc_ids':';'.join(sorted({r['doc_id'] for r in batch}))})
    assert sum(r['mention_count'] for r in weighted)==sum(r['mapped_mentions'] for r in groups)
    geo.write(OUT/'geocoded_mentions.csv',mentions,list(mentions[0]))
    geo.write(OUT/'weighted_locations.csv',weighted,list(weighted[0]))
    geo.write(OUT/'group_manifest.csv',groups,list(groups[0]))
    needs=defaultdict(list)
    for r in mentions:
        if r['spatial_status']=='unresolved':
            needs[r['canonical_id'] or names.norm(r['raw_mention'])].append(r)
    queue=[]
    for key,rows in sorted(needs.items(),key=lambda x:-len(x[1])):
        first=rows[0]
        queue.append({'review_key':key,'place':first['canonical_name'] or first['raw_mention'],
                      'mentions':len(rows),'reason':first['geocode_basis'],'example':first['source_context'],
                      'doc_ids':';'.join(sorted({r['doc_id'] for r in rows}))})
    geo.write(OUT/'geocoding_review_queue.csv',queue,list(queue[0]))
    status=dict(Counter(r['spatial_status'] for r in mentions))
    summary={'additional_groups':len(groups),'additional_descriptions':len(docs),'all_llm_groups_including_original':288,
             'mention_status_counts':status,'unresolved_name_keys':len(queue),
             'mapping_bases':dict(Counter(r['geocode_basis'] for r in mentions if r['mapping_included']=='True')),
             'bandwidth_m':kde.BANDWIDTH_M,'grid_cell_m':kde.CELL_M,'shared_llm_legend_max':30,
             'colour_gamma':.5,'api_requests':0,'state':'local draft with unresolved geocodes'}
    geo.save(OUT/'summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)


def render(only=None):
    groups=geo.read(OUT/'group_manifest.csv')
    for row in groups:
        for key in ('documents','registered_mentions','mapped_mentions','unique_locations','new_best_fit_mentions',
                    'representative_proxy_mentions','unresolved_mentions'):
            row[key]=int(row[key])
    weighted=geo.read(OUT/'weighted_locations.csv')
    for row in weighted:
        for key in ('easting_m','northing_m','longitude','latitude'):
            row[key]=float(row[key])
        row['mention_count']=int(row['mention_count'])
    mentions=geo.read(OUT/'geocoded_mentions.csv')
    mapdir=OUT/'maps'
    mapdir.mkdir(exist_ok=True)
    cache=PREVIOUS/'major_roads_utm.json'
    if cache.exists():
        shutil.copyfile(cache,mapdir/cache.name)
    kde.OUT=mapdir
    settings=json.loads((PREVIOUS/'settings.json').read_text(encoding='utf8'))
    points_by_group=defaultdict(list)
    mentions_by_group=defaultdict(list)
    for row in weighted:
        points_by_group[row['group_id']].append(row)
    for row in mentions:
        mentions_by_group[row['kde_group_id']].append(row)
    selected=[g for g in groups if only is None or g['group_id'] in only]
    tasks=((g,mentions_by_group[g['group_id']],points_by_group[g['group_id']],settings) for g in selected)
    records={r['group_id']:r for r in geo.read(OUT/'map_index.csv')} if only is not None else {}
    with ProcessPoolExecutor(max_workers=3,initializer=setup_renderer) as pool:
        for i,record in enumerate(pool.map(render_one,tasks,chunksize=3),1):
            records[record['group_id']]=record
            if i%20==0 or i==len(selected):
                print(f'Rendered {i}/{len(selected)} extension maps',flush=True)
    result=[records[g['group_id']] for g in groups]
    geo.write(OUT/'map_index.csv',result,list(result[0]))
    write_combined_index(groups, records)
    summary=json.loads((OUT/'summary.json').read_text())
    summary.update(maps_rendered=len(result),maps_above_legend_max=sum(float(r['peak_mentions_per_km2'])>30 for r in result),
                   max_peak_mentions_per_km2=max(float(r['peak_mentions_per_km2']) for r in result))
    geo.save(OUT/'summary.json',summary)


def write_combined_index(groups, records):
    original_groups=[r for r in geo.read(PREVIOUS/'group_manifest.csv') if r['corpus']=='llm']
    original_records={r['group_id']:r for r in geo.read(PREVIOUS/'map_index.csv')}
    combined=[]
    for batch,index,folder in ((original_groups,original_records,'../kde_maps'),(groups,records,'maps')):
        for g in batch:
            group_id=g['group_id']
            row={k:g[k] for k in ('group_id','model','temperature','reasoning','perspective','doc_ids','unresolved_mentions')}
            row.update(png=f'{folder}/{group_id}.png',
                       mapped_mentions=index[group_id]['mapped_mentions'],
                       peak_mentions_per_km2=index[group_id]['peak_mentions_per_km2'])
            combined.append(row)
    geo.write(OUT/'all_llm_maps.csv',combined,list(combined[0]))


def setup_renderer():
    kde.OUT=OUT/'maps'
    kde.base_roads=lru_cache(maxsize=1)(kde.base_roads)


def render_one(task):
    group,mentions,weighted,settings=task
    context=({},[group],mentions,weighted,settings)
    return kde.sample(group['group_id'],batch_context=context,shared_vmax=30)


def rendered_inputs():
    grouped=defaultdict(list)
    for r in geo.read(OUT/'geocoded_mentions.csv'):
        grouped[r['kde_group_id']].append(tuple(r[k] for k in (
            'mention_id','canonical_name','spatial_status','mapping_included','longitude','latitude',
            'spatial_name','uses_operational_proxy')))
    return grouped


if __name__=='__main__':
    args=argparse.ArgumentParser()
    mode=args.add_mutually_exclusive_group()
    mode.add_argument('--render',action='store_true')
    mode.add_argument('--refresh',action='store_true')
    opts=args.parse_args()
    if opts.render:
        render()
    elif opts.refresh:
        before=rendered_inputs()
        prepare()
        after=rendered_inputs()
        render({key for key,rows in after.items() if before.get(key)!=rows})
    else:
        prepare()
