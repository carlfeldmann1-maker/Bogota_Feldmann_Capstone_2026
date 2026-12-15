"""Render the user-approved map set: one 300-dpi PNG per included group."""
from collections import Counter
import importlib.metadata
import json,math,shutil
from pathlib import Path
import numpy as np
from shapely import contains_xy
from shapely.ops import transform
import geocode_required_places as g
import kde_mapping as k

OUT=g.ROOT/'outputs/kde_maps'
OMIT='reddit_thread_1xd3197'

def run():
    import argparse
    parser = argparse.ArgumentParser(description="Rebuild KDE maps from the released point tables.")
    parser.add_argument("--group", help="Render one map into rebuilt_maps.")
    args = parser.parse_args()
    target = g.ROOT / "rebuilt_maps"
    target.mkdir(exist_ok=True)
    k.OUT = target
    settings = json.loads((OUT / "settings.json").read_text(encoding="utf-8"))
    ext = OUT.parent / "kde_llm_extension"
    original_mentions = g.read(k.SOURCE / "spatial_mentions.csv")
    original_groups = g.read(OUT / "group_manifest.csv")
    membership = {d: r["group_id"] for r in original_groups for d in r["doc_ids"].split(";")}
    for row in original_mentions:
        row["kde_group_id"] = membership.get(row["doc_id"], "")
    for source, mentions, groups in (
        (OUT, original_mentions, original_groups),
        (ext, g.read(ext / "geocoded_mentions.csv"), g.read(ext / "group_manifest.csv")),
    ):
        points = g.read(source / "weighted_locations.csv")
        for row in points:
            for name in ("easting_m", "northing_m"):
                row[name] = float(row[name])
            row["mention_count"] = int(row["mention_count"])
        shutil.copyfile(OUT / "major_roads_utm.json", target / "major_roads_utm.json")
        context = ({}, groups, mentions, points, settings)
        for group in groups:
            if not args.group or group["group_id"] == args.group:
                result = k.sample(group["group_id"], batch_context=context,
                                  shared_vmax=settings["shared_legend_max"][group["corpus"]])
                print(result["file"], flush=True)
                if args.group:
                    return
    if args.group:
        parser.error(f"Unknown group {args.group}")


def original_run():
    OUT.mkdir(parents=True,exist_ok=True)
    g.save(OUT/'render_progress.json',{'rendered':0,'expected':125,'colour_normalization':'square_root','updated_at':g.now()})
    k.OUT=OUT;context=k.prepare();docs,all_groups,mentions,weighted,config=context
    groups=[r for r in all_groups if r['group_id']!=OMIT]
    assert len(groups)==125 and sum(r['corpus']=='llm' for r in groups)==112
    omitted=next(r for r in all_groups if r['group_id']==OMIT);assert omitted['mapped_mentions']==0 and omitted['registered_mentions']==0
    boundary=transform(k.FORWARD.transform,g.prepare_boundary(g.Client(False)))
    minx,miny,maxx,maxy=boundary.bounds
    xe=np.arange(math.floor(minx/k.CELL_M)*k.CELL_M,math.ceil(maxx/k.CELL_M)*k.CELL_M+k.CELL_M,k.CELL_M)
    ye=np.arange(math.floor(miny/k.CELL_M)*k.CELL_M,math.ceil(maxy/k.CELL_M)*k.CELL_M+k.CELL_M,k.CELL_M)
    xc=(xe[1:]+xe[:-1])/2;yc=(ye[1:]+ye[:-1])/2;xx,yy=np.meshgrid(xc,yc);mask=contains_xy(boundary,xx,yy)
    peaks={};maxima={'llm':0.,'human':0.}
    for i,group in enumerate(groups,1):
        points=[r for r in weighted if r['group_id']==group['group_id']]
        grid=k.gaussian_grid(xc,yc,[r['easting_m'] for r in points],[r['northing_m'] for r in points],[r['mention_count'] for r in points],k.BANDWIDTH_M)
        peak=float(np.max(grid[mask]));peaks[group['group_id']]=peak;maxima[group['corpus']]=max(maxima[group['corpus']],peak)
        if i%25==0:print('Calibrated shared scales: '+str(i)+' / 125',flush=True)
    scales={c:max(1,math.ceil(v/10)*10) for c,v in maxima.items()}
    config.update(status='approved_full_batch',group_count=125,llm_groups=112,human_groups=13,full_batch_generated=True,
        output_format='PNG only',dpi=300,per_map_raster_files=False,also_saved='no per-map numeric rasters; inputs/settings reproduce the KDE',
        legend_policy='one shared square-root colour scale for all 112 LLM maps; a separate shared square-root scale for all 13 human outputs; legend ticks retain raw density units',
        colour_normalization='square_root',colour_gamma=0.5,
        shared_legend_max=scales,excluded_group={'group_id':OMIT,'reason':'user excluded Reddit thread with no place names'},
        user_authorization='Generate all maps, replace the pilot and retain one PNG per map; each Tripadvisor review stays separate.')
    g.save(OUT/'settings.json',config)
    g.write(OUT/'group_manifest.csv',groups,list(groups[0]))
    print('Shared legend maxima (mentions/km2): '+str(scales),flush=True)
    results=[]
    for i,group in enumerate(groups,1):
        result=k.sample(group['group_id'],batch_context=context,shared_vmax=scales[group['corpus']])
        assert math.isclose(result['peak_mentions_per_km2'],peaks[group['group_id']],rel_tol=1e-12,abs_tol=1e-12)
        results.append(result)
        if i%5==0 or i==len(groups):
            g.save(OUT/'render_progress.json',{'rendered':i,'expected':125,'last_group':group['group_id'],'updated_at':g.now()})
            print('Rendered '+str(i)+' / 125 PNGs',flush=True)
    g.write(OUT/'map_index.csv',results,list(results[0]))
    inputs=[k.SOURCE/'spatial_mentions.csv',k.SOURCE/'documents.csv',k.SOURCE/'validation.json',g.BASE/'bogota_boundary.geojson',k.roads.SOURCE,Path(k.__file__),Path(__file__)]
    summary={'generated_at':g.now(),'map_count':len(results),'llm_maps':112,'human_outputs':13,'tripadvisor_reviews':5,
        'density_maps':sum(r['map_status']!='no_local_mentions' for r in results),'no_local_point_panels':sum(r['map_status']=='no_local_mentions' for r in results),
        'sparse_exploratory_maps':sum(r['map_status']=='sparse_exploratory' for r in results),'excluded_reddit_thread':OMIT,
        'mapped_mentions':sum(r['mapped_mentions'] for r in results),'formats':['PNG'],'dpi':300,'shared_legend_max':scales,'colour_normalization':'square_root','colour_gamma':0.5,
        'total_png_bytes':sum((g.ROOT/r['file']).stat().st_size for r in results),
        'input_fingerprints':{str(p.relative_to(g.ROOT)):g.sha(p.read_bytes()) for p in inputs},
        'packages':{p:importlib.metadata.version(p) for p in ['numpy','matplotlib','shapely','pyproj']}}
    g.save(OUT/'summary.json',summary)
    # Remove only explicitly superseded plot artifacts, after the replacement
    # exists; never remove inputs or recursively delete any directory.
    old_dir=(g.ROOT/'outputs/kde_pilot').resolve();assert old_dir.is_relative_to(g.ROOT.resolve())
    assert (OUT/'LLM_001.png').exists()
    removed=[]
    for name in ['LLM_001_sample.png','LLM_001_sample.pdf','LLM_001_kde_grid.npz']:
        path=(old_dir/name).resolve();assert path.parent==old_dir
        if path.exists():path.unlink();removed.append(str(path.relative_to(g.ROOT)))
    summary['superseded_artifacts_removed']=removed;g.save(OUT/'summary.json',summary)
    (OUT/'README.md').write_text('''# Bogota KDE maps

One 300-dpi PNG per group. There are 112 LLM maps and 13 human outputs, including each of the five Tripadvisor reviews separately. Reddit thread H001 (1xd3197) is omitted by user request. Tripadvisor H014 has a no-local-point panel; its KDE is not invented. One/two-location sources are labelled sparse/exploratory.

Weights count every occurrence, pooling the five repetitions for each LLM model/configuration/perspective. Gaussian bandwidth 500 m; cells 100 m; EPSG:32618; full Bogota boundary mask; no edge correction. The main urban window is fixed, and all mapped locations appear in the enlarged full-city inset. Best-fit and representative-point counts remain visible. Density reflects place mentions, not actual activity/population.

All LLM figures share one square-root colour scale (gamma 0.5, limits 0-30). All human figures share another (gamma 0.5, limits 0-140). Only colour mapping is transformed; KDE densities, input weights and bandwidth are unchanged. Legend ticks retain actual weighted mentions/km2. Consult the numeric legends when comparing human with LLM figures, and remember that source lengths differ. Shared scales and all settings are recorded in settings.json. The earlier reviewed-only location layer remains available for sensitivity work.

map_index.csv links file names, group IDs, exact image hashes, peaks and legend limits. group_manifest.csv retains source/configuration/perspective/repetition membership. weighted_locations.csv contains the shared reproducible input weights. summary.json records input hashes and software versions. No individual PDFs, metadata files or raster arrays are written per map. Reproduce with project_notes/generate_kde_maps.py. No model API requests or generation notebooks are involved.

Basemap roads and full municipal boundary: OpenStreetMap contributors, https://www.openstreetmap.org/copyright. Roads use the user-supplied QGIS export data/osm/bogota_roads.gpkg. Original narratives retain their source-specific rights.
''',encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k!='input_fingerprints'},ensure_ascii=True),flush=True)

if __name__=='__main__':run()
