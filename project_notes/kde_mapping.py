"""Frequency-weighted fixed-bandwidth KDE pilot. One figure only per invocation."""
import argparse
from collections import Counter,defaultdict
import importlib.metadata
import json,math,sqlite3,os
from pathlib import Path
_MPL_CACHE=Path(__file__).resolve().parents[1]/'tmp/matplotlib'
_MPL_CACHE.mkdir(parents=True,exist_ok=True)
os.environ.setdefault('MPLCONFIGDIR',str(_MPL_CACHE))
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import PowerNorm
from matplotlib.collections import LineCollection
from matplotlib.path import Path as PlotPath
from matplotlib.patches import PathPatch,Rectangle
from matplotlib.ticker import MaxNLocator
from shapely.geometry import shape,Point,box
from shapely.geometry.polygon import orient
from shapely.ops import transform
from shapely import contains_xy
from pyproj import Transformer
import geocode_required_places as g
import import_local_osm_roads as roads

SOURCE=g.BASE/'best_fit_v1'
OUT=g.ROOT/'outputs/kde_pilot'
SAMPLE='LLM_001'
BANDWIDTH_M=500.0
CELL_M=100.0
URBAN_EXTENT=[570000,615000,490000,535000] # xmin,xmax,ymin,ymax, fixed for all future maps
FORWARD=Transformer.from_crs(4326,32618,always_xy=True)

def source_label(d):
    url=d['source_url']
    for host,label in [('wikitravel.org','Wikitravel'),('wikivoyage.org','Wikivoyage'),('wikipedia.org','Wikipedia'),('colombia.travel','Colombia Travel'),('wendyperrin.com','Wendy Perrin'),('britannica.com','Britannica'),('reuters.com','Reuters')]:
        if host in url:return label
    if 'tripadvisor.' in url:return 'Tripadvisor review '+str(int(d['doc_id'][1:])-9)
    if 'reddit.com' in url:return 'Reddit thread '+d['doc_id']
    return d['model_or_source']

def prepare():
    OUT.mkdir(exist_ok=True)
    validation=json.loads((SOURCE/'validation.json').read_text(encoding='utf-8'));assert validation['status']=='passed'
    prior=json.loads((SOURCE/'summary.json').read_text(encoding='utf-8'))
    for path,digest in prior['input_fingerprints'].items():assert g.sha((g.ROOT/path).read_bytes())==digest,('Stale mapping source',path)
    docs={d['doc_id']:d for d in g.read(SOURCE/'documents.csv')}
    groups=[r for r in g.read(SOURCE/'group_coverage.csv') if r['corpus']=='llm']
    manifest=[]
    for r in groups:
        ids=r['doc_ids'].split(';');assert len(ids)==5
        manifest.append({**{k:r[k] for k in ['group_id','corpus','comparison','model','perspective','temperature','reasoning','doc_ids']},
            'display_name':r['model']+' | '+r['perspective'],'documents':5,'grouping_basis':'course: same model/configuration/perspective, all five repetitions'})
    # User explicitly chose one map for EACH Tripadvisor review. Forum thread
    # membership is retained; the remaining human sources each have one document.
    for doc,d in docs.items():
        if d['corpus']!='human':continue
        group=d['human_kde_group'] if 'reddit.com' in d['source_url'] else doc
        manifest.append({'group_id':group,'corpus':'human','comparison':'human_source_or_thread','model':d['model_or_source'],
            'perspective':d['perspective'],'temperature':'','reasoning':'','doc_ids':doc,'display_name':source_label(d),'documents':1,
            'grouping_basis':'user: individual Tripadvisor review' if 'tripadvisor.' in d['source_url'] else 'tutor: individual human source or forum thread'})
    membership={doc:r['group_id'] for r in manifest for doc in r['doc_ids'].split(';')}
    assert len(manifest)==126 and len(membership)==len(docs)==574
    mentions=g.read(SOURCE/'spatial_mentions.csv')
    for m in mentions:
        m['kde_group_id']=membership[m['doc_id']]
        assert m['analysis_text_sha256']==docs[m['doc_id']]['input_sha256']
    for d in docs.values():
        if d['corpus']=='human':assert d['analysis_language']=='English'
    weighted=[]
    for group in manifest:
        rows=[m for m in mentions if m['kde_group_id']==group['group_id']]
        mapped=[m for m in rows if m['mapping_included']=='True']
        buckets=defaultdict(list)
        for m in mapped:buckets[(float(m['longitude']),float(m['latitude']))].append(m)
        group.update(registered_mentions=len(rows),mapped_mentions=len(mapped),unique_locations=len(buckets),
            new_best_fit_mentions=sum(m['spatial_status']=='assigned_inside_best_fit' for m in mapped),
            representative_proxy_mentions=sum(m['uses_operational_proxy']=='True' for m in mapped),
            unresolved_mentions=sum(m['spatial_status']=='unresolved' for m in rows),
            outside_city_mentions=sum(m['spatial_status']=='excluded_outside_study' for m in rows),
            broad_region_exclusions=sum(m['spatial_status']=='excluded_broad_region' for m in rows),
            nonspecific_exclusions=sum(m['spatial_status']=='excluded_nonspecific_detection' for m in rows),
            map_status='no_local_mentions' if not mapped else 'sparse_exploratory' if len(buckets)<3 else 'ready')
        for (lon,lat),ms in buckets.items():
            x,y=FORWARD.transform(lon,lat)
            weighted.append({'group_id':group['group_id'],'longitude':lon,'latitude':lat,'easting_m':x,'northing_m':y,'mention_count':len(ms),
                'new_best_fit_mentions':sum(m['spatial_status']=='assigned_inside_best_fit' for m in ms),
                'place_names':'; '.join(sorted({m['canonical_name'] for m in ms})),
                'mention_ids':';'.join(m['mention_id'] for m in ms),'doc_ids':';'.join(sorted({m['doc_id'] for m in ms}))})
    assert sum(r['mapped_mentions'] for r in manifest)==11129
    g.write(OUT/'group_manifest.csv',manifest,list(manifest[0]))
    g.write(OUT/'weighted_locations.csv',weighted,list(weighted[0]))
    config={'status':'pilot_only_waiting_for_style_feedback','sample_group':SAMPLE,'group_count':126,'llm_groups':112,'human_groups':14,
        'tripadvisor':'five separate reviews, H010-H014; no pooling','kernel':'isotropic Gaussian','bandwidth_m':BANDWIDTH_M,'cell_size_m':CELL_M,
        'calculation_crs':'EPSG:32618','source_crs':'EPSG:4326','weights':'all mention occurrences, including repetitions within each narrative; five LLM repetitions pooled per configuration/perspective',
        'display_units':'weighted mentions per square kilometre','also_saved':'relative density per 100 mapped mentions per square kilometre',
        'spatial_filter':'only mapping_included points; raster display masked to full Bogota district boundary','edge_correction':'none; KDE tails outside the city are clipped without redistributing mass',
        'urban_extent_utm':URBAN_EXTENT,'color_map':'YlOrRd','legend_policy':'pilot uses its own linear range; freeze common comparison-set limits after style approval',
        'sparse_policy':'fixed Gaussian bandwidth can show one/two locations but labels identify sparse exploratory support; zero-location groups get no-data panels',
        'full_batch_generated':False,'tutor_sources':{'Spatial Signature.pdf':'PDF page 4 (representative points), page 5 (weights/repetitions), page 6 (112 mandatory LLM maps)',
            'Reproducibility, Metadata and Documentation.pdf':'traceable inputs, metadata, connected automated stages and README',
            'email':'project_notes/tutor_analysis_clarifications.md: one human map per source, one per forum thread'},
        'proposed_choices_not_prescribed_by_tutor':['500 m bandwidth','100 m cells','Gaussian kernel','color palette and urban detail plus full-boundary inset','relative-density companion grid']}
    g.save(OUT/'settings.json',config)
    return docs,manifest,mentions,weighted,config

def gaussian_grid(xcentres,ycentres,px,py,weights,bandwidth):
    """Exact sum of separable isotropic Gaussian kernels at raster centres."""
    denom=math.sqrt(2*math.pi)*bandwidth
    gx=np.exp(-0.5*((np.asarray(xcentres)[:,None]-np.asarray(px)[None,:])/bandwidth)**2)/denom
    gy=np.exp(-0.5*((np.asarray(ycentres)[:,None]-np.asarray(py)[None,:])/bandwidth)**2)/denom
    return (gy*np.asarray(weights)[None,:])@gx.T*1_000_000 # mentions/km2

def polygon_path(geom):
    vertices=[];codes=[]
    for p in ([geom] if geom.geom_type=='Polygon' else geom.geoms):
        p=orient(p,sign=1)
        for ring in [p.exterior,*p.interiors]:
            coords=np.asarray(ring.coords);vertices.extend(coords)
            codes.extend([PlotPath.MOVETO]+[PlotPath.LINETO]*(len(coords)-2)+[PlotPath.CLOSEPOLY])
    return PlotPath(np.asarray(vertices),codes)

def base_roads():
    cache=OUT/'major_roads_utm.json'
    if cache.exists():return json.loads(cache.read_text(encoding='utf-8'))
    connection=sqlite3.connect(roads.SOURCE.resolve().as_uri()+'?mode=ro',uri=True)
    table,col,_,srs=connection.execute('select table_name,column_name,geometry_type_name,srs_id from gpkg_geometry_columns').fetchone()
    query='select '+roads.identifier(col)+' from '+roads.identifier(table)+" where highway in ('motorway','trunk','primary','secondary')"
    parts=[];window=box(URBAN_EXTENT[0],URBAN_EXTENT[2],URBAN_EXTENT[1],URBAN_EXTENT[3])
    to_project=Transformer.from_crs(srs,32618,always_xy=True).transform
    for (blob,) in connection.execute(query):
        geom=roads.gpkg_geometry(blob,srs)
        if geom is None:continue
        geom=transform(to_project,geom)
        if not geom.intersects(window):continue
        for line in ([geom] if geom.geom_type=='LineString' else geom.geoms):parts.append(np.asarray(line.coords).tolist())
    connection.close();g.save(cache,parts);return parts

def sample(group_id=SAMPLE,*,batch_context=None,shared_vmax=None):
    docs,manifest,mentions,weighted,config=batch_context if batch_context is not None else prepare()
    group=next(r for r in manifest if r['group_id']==group_id)
    points=[r for r in weighted if r['group_id']==group_id]
    boundary=transform(FORWARD.transform,g.prepare_boundary(g.Client(False)))
    minx,miny,maxx,maxy=boundary.bounds
    xedges=np.arange(math.floor(minx/CELL_M)*CELL_M,math.ceil(maxx/CELL_M)*CELL_M+CELL_M,CELL_M)
    yedges=np.arange(math.floor(miny/CELL_M)*CELL_M,math.ceil(maxy/CELL_M)*CELL_M+CELL_M,CELL_M)
    xc=(xedges[1:]+xedges[:-1])/2;yc=(yedges[1:]+yedges[:-1])/2
    density=gaussian_grid(xc,yc,[r['easting_m'] for r in points],[r['northing_m'] for r in points],[r['mention_count'] for r in points],BANDWIDTH_M)
    xx,yy=np.meshgrid(xc,yc);mask=contains_xy(boundary,xx,yy)
    raw=np.where(mask,density,np.nan)
    peak=float(np.nanmax(raw));step=2 if peak<=20 else 5 if peak<=50 else 10;vmax=math.ceil(peak/step)*step
    vmax=shared_vmax if shared_vmax is not None else max(vmax,1)
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.edgecolor':'#cad2d8','text.color':'#213847','axes.labelcolor':'#43545f','xtick.color':'#60717c','ytick.color':'#60717c'})
    fig=plt.figure(figsize=(14,10.5),facecolor='white')
    fig.text(.055,.953,'BOGOTÁ  /  SPATIAL SIGNATURE',fontsize=11,fontweight='bold',color='#16777d')
    if group['corpus']=='llm':
        title='A single person living in Bogotá' if group_id=='LLM_001' else group['perspective'].replace(' living in','').capitalize()
        subtitle=group['model'].upper()+'  ·  Temperature '+group['temperature']+'  ·  Reasoning '+group['reasoning']+'  ·  '+str(group['documents'])+' repetitions'
    else:title=group['display_name'];subtitle='Human narrative  ·  '+group_id
    fig.text(.055,.909,title,fontsize=25,fontweight='bold')
    fig.text(.055,.875,subtitle,fontsize=11.5,color='#526671')
    ax=fig.add_axes([.055,.15,.58,.68]);ax.set_facecolor('#eef1f3')
    path=polygon_path(boundary)
    ax.add_patch(PathPatch(path,facecolor='white',edgecolor='none',zorder=0))
    ax.add_collection(LineCollection(base_roads(),colors='#d1d8dc',linewidths=.32,alpha=.8,zorder=1))
    cmap=plt.get_cmap('YlOrRd').copy();cmap.set_bad((1,1,1,0))
    displayed=np.where(mask & (density>=max(.005,vmax*.003)),density,np.nan)
    extent=[xedges[0],xedges[-1],yedges[0],yedges[-1]]
    color_norm=PowerNorm(gamma=0.5,vmin=0,vmax=vmax)
    image=ax.imshow(displayed,extent=extent,origin='lower',cmap=cmap,norm=color_norm,interpolation='bilinear',alpha=.88,zorder=2)
    image.set_clip_path(PathPatch(path,transform=ax.transData))
    ax.add_patch(PathPatch(path,facecolor='none',edgecolor='#6b7f89',linewidth=.9,zorder=4))
    ax.set_xlim(URBAN_EXTENT[:2]);ax.set_ylim(URBAN_EXTENT[2:]);ax.set_aspect('equal')
    ax.set_xticks([]);ax.set_yticks([]);ax.set_title('Urban detail',loc='left',fontsize=11,fontweight='bold',pad=10)
    if not points:
        ax.text(.5,.55,'No mapped local place mentions',transform=ax.transAxes,ha='center',fontsize=14,fontweight='bold',
            bbox={'facecolor':'white','edgecolor':'#ccd6dc','boxstyle':'round,pad=.7'})
        ax.text(.5,.47,'No KDE surface can be estimated for this review.',transform=ax.transAxes,ha='center',fontsize=10,color='#526671')
    for p in points:
        ax.scatter(p['easting_m'],p['northing_m'],s=13+1.7*p['mention_count'],facecolors='white',edgecolors='#2c5165',linewidths=.65,zorder=5,alpha=.85)
    # Sparse place labels identify a few familiar peaks, not every feature.
    label_specs={
        'Localidad Chapinero':('Chapinero\n(district centroid)',(9,14)),
        'Quinta Camacho':('Quinta Camacho',(-100,12)),
        'Cerro de Monserrate':('Monserrate',(10,-18)),
        'Aeropuerto Internacional El Dorado':('El Dorado airport',(-105,12)),
        'Plaza de Bolívar':('Plaza de Bolívar',(12,-12)),
        'La Candelaria':('La Candelaria',(12,-17)),
    }
    labelled=set()
    sample_mentions=[m for m in mentions if m['kde_group_id']==group_id and m['mapping_included']=='True']
    # Adjacent downtown labels need separate sides of their anchor points.
    if any(m['spatial_name']=='La Candelaria' for m in sample_mentions):
        for name in label_specs:
            if name.startswith('Plaza de Bol'):
                label_specs[name]=(label_specs[name][0],(-105,-12))
    for m in sample_mentions:
        name=m['spatial_name']
        if name not in label_specs or name in labelled:continue
        labelled.add(name);x,y=FORWARD.transform(float(m['longitude']),float(m['latitude']));label,offset=label_specs[name]
        ax.annotate(label,(x,y),xytext=offset,textcoords='offset points',fontsize=8.5,color='#244555',zorder=7,
            bbox={'boxstyle':'round,pad=.28','facecolor':'white','edgecolor':'#d4dde1','alpha':.95},
            arrowprops={'arrowstyle':'-','color':'#526f80','lw':.7})
    ax.annotate('',xy=(.935,.948),xytext=(.935,.887),xycoords='axes fraction',arrowprops={'arrowstyle':'-|>','lw':1.3,'color':'#244555'})
    ax.text(.935,.958,'N',transform=ax.transAxes,ha='center',fontsize=12,fontweight='bold',color='#244555')
    sx=URBAN_EXTENT[0]+3000;sy=URBAN_EXTENT[2]+2500
    ax.plot([sx,sx+5000],[sy,sy],color='#244555',lw=3,zorder=7)
    for x in [sx,sx+2500,sx+5000]:ax.plot([x,x],[sy-220,sy+220],color='#244555',lw=1,zorder=7)
    ax.text(sx,sy+650,'0',fontsize=8,color='#244555');ax.text(sx+5000,sy+650,'5 km',ha='right',fontsize=8,color='#244555')
    if points:
        cbax=fig.add_axes([.653,.30,.016,.36]);cb=fig.colorbar(image,cax=cbax)
        cb.set_label('Weighted place mentions / km²\n(square-root colour scale)',fontsize=9,labelpad=9)
        ticks=[0,1,2,5,10,20,30] if vmax==30 else [0,1,5,10,25,50,100,140] if vmax==140 else None
        if ticks is not None:cb.set_ticks(ticks)
        cb.ax.tick_params(labelsize=8);cb.outline.set_visible(False)
    fig.text(.735,.807,'FULL BOGOTÁ DISTRICT',fontsize=10,fontweight='bold',color='#244555')
    inset=fig.add_axes([.735,.375,.23,.405]);inset.set_facecolor('#eef1f3')
    inset.add_patch(PathPatch(path,facecolor='white',edgecolor='none'))
    inset.imshow(displayed,extent=extent,origin='lower',cmap=cmap,norm=color_norm,interpolation='bilinear')
    inset.add_patch(PathPatch(path,facecolor='none',edgecolor='#6b7f89',linewidth=.8))
    inset.scatter([p['easting_m'] for p in points],[p['northing_m'] for p in points],
        s=[7+.45*p['mention_count'] for p in points],facecolors='#255a70',edgecolors='white',linewidths=.25,zorder=5,alpha=.9)
    inset.add_patch(Rectangle((URBAN_EXTENT[0],URBAN_EXTENT[2]),URBAN_EXTENT[1]-URBAN_EXTENT[0],URBAN_EXTENT[3]-URBAN_EXTENT[2],fill=False,edgecolor='#176b88',lw=1,ls='--'))
    inset.set_xlim(minx-3500,maxx+3500);inset.set_ylim(miny-3500,maxy+3500);inset.set_aspect('equal');inset.set_xticks([]);inset.set_yticks([])
    fig.text(.735,.352,'Dots: all mapped locations · Box: urban detail',fontsize=8,color='#60717c')
    fig.text(.735,.312,'DATA BEHIND THIS MAP',fontsize=10,fontweight='bold',color='#244555')
    stats=[str(group['mapped_mentions'])+' mapped place mentions',str(group['unique_locations'])+' distinct coordinate locations',str(group['new_best_fit_mentions'])+' new best-fit assignments',str(group['representative_proxy_mentions'])+' mentions at representative proxies',str(group['unresolved_mentions'])+' mentions without coordinates']
    fig.text(.735,.285,'\n'.join(stats),fontsize=9.2,linespacing=1.55,va='top',color='#405866')
    fig.text(.735,.155,'KDE SETTINGS',fontsize=9,fontweight='bold',color='#244555')
    fig.text(.735,.132,f'Gaussian bandwidth: {BANDWIDTH_M:g} m\nGrid: {CELL_M:g} × {CELL_M:g} m\nMetric projection: UTM 18N\nDensity clipped to the city boundary',fontsize=8.5,va='top',linespacing=1.45,color='#526671')
    scope='LLM comparisons' if group['corpus']=='llm' else 'human narratives'
    notice='SQUARE-ROOT COLOUR SCALE  ·  Shared across '+scope
    if len(points)<3:notice='NO LOCAL POINTS  ·  No density estimated' if not points else 'SPARSE SOURCE  ·  '+str(len(points))+' distinct location(s); exploratory kernel only'
    fig.text(.055,.091,notice,fontsize=9,color='#16777d')
    fig.text(.055,.064,'Circle size indicates mention frequency. Peaks reflect named-place references and chosen representative points, not measured activity.',fontsize=8.5,color='#526671')
    fig.text(.055,.039,'Boundary & roads: © OpenStreetMap contributors  |  Points: project place register  |  No edge correction  |  '+group_id,fontsize=8,color='#71818b')
    png=OUT/(group_id+'.png')
    fig.savefig(png,dpi=300,facecolor='white');plt.close(fig)
    result={'group_id':group_id,'file':str(png.relative_to(g.ROOT)),'mapped_mentions':group['mapped_mentions'],'unique_locations':len(points),
        'peak_mentions_per_km2':peak,'legend_max':vmax,'scale_scope':scope,'colour_normalization':'square_root','colour_gamma':0.5,'map_status':group['map_status'],'sha256':g.sha(png.read_bytes())}
    if batch_context is None:print(json.dumps(result,ensure_ascii=True))
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--sample',default=SAMPLE);args=parser.parse_args();sample(args.sample)
