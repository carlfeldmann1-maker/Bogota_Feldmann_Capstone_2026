"""Readable review outcomes, original-text context and weighted coverage."""
from collections import Counter,defaultdict
import html
import json
import os
import geocode_required_places as g
OUT=g.BASE/'review_pass_v1'
def esc(x):return html.escape(str(x),quote=True)
def bucket(p,r):
    if p['feature_type'] in {'road','road_corridor','pedestrian_corridor'}:return 'Road extent'
    text=r['review_notes'].lower()
    if any(s in text for s in ['neighborhood','locality','upz','named geographic area']):return 'Area identity or extent'
    if p['feature_type'] in {'mountain_range','river','plateau','historical_territory','historical_state','historical_settlement','continent'}:return 'Broad or historical feature'
    if r['status']=='unresolved_no_match':return 'No search result'
    if r['status']=='unresolved_no_valid_candidate':return 'Returned candidates rejected'
    return 'Specific identity or type'

def build():
    rows=g.read(g.BASE/'geocode_review.csv');places={p['canonical_entity_id']:p for p in g.read(g.INPUT/'canonical_places.csv')}
    audit=g.read(OUT/'candidate_review.csv');examples=defaultdict(list)
    for m in g.read(g.INPUT/'reviewed_mentions.csv'):
        if m['decision']=='approve' and len(examples[m['canonical_entity_id']])<3:examples[m['canonical_entity_id']].append(m)
    unresolved=[];categories=Counter();weighted=Counter()
    for r in rows:
        if r['status'].startswith('unresolved'):
            p=places[r['canonical_entity_id']];category=bucket(p,r);categories[category]+=1;weighted[category]+=int(r['mentions'])
            unresolved.append({'canonical_entity_id':r['canonical_entity_id'],'canonical_name':r['canonical_name'],'feature_type':r['feature_type'],
                'mentions':r['mentions'],'category':category,'priority':'high' if int(r['mentions'])>=20 else 'normal',
                'candidate_count':r['candidate_count'],'reason':r['review_notes'],'example_contexts':p['example_contexts']})
    unresolved.sort(key=lambda r:-int(r['mentions']))
    g.write(OUT/'unresolved_priority_queue.csv',unresolved,['canonical_entity_id','canonical_name','feature_type','mentions','category','priority','candidate_count','reason','example_contexts'])
    original={r['canonical_entity_id']:r for r in g.read(OUT/'input_geocode_review.csv')}
    covered=sum(int(r['mentions']) for r in rows if r['status']=='approved_inside');total=sum(int(r['mentions']) for r in rows)
    targeted=[]
    for p in places.values():
        record=json.loads((g.BASE/'entities'/(p['canonical_entity_id']+'.json')).read_text(encoding='utf-8'))
        targeted.extend(record.get('targeted_searches',{}).values())
    remaining_plan=[]
    for plan in json.loads((g.BASE/'targeted_search_plan.json').read_text(encoding='utf-8')):
        rec=json.loads((g.BASE/'entities'/(plan['canonical_entity_id']+'.json')).read_text(encoding='utf-8'))
        sig=g.sha(json.dumps(plan,sort_keys=True,ensure_ascii=False).encode())
        saved=rec.get('targeted_searches',{}).get(sig)
        if saved is None or saved.get('status')=='deferred_provider_error':remaining_plan.append({**plan,'followup_status':'not_attempted' if saved is None else 'deferred_provider_error'})
    g.save(OUT/'remaining_targeted_searches.json',remaining_plan)
    summary={'reviewed_at':g.now(),'identity_statuses':dict(Counter(r['status'] for r in rows)),
        'candidate_decisions':dict(Counter(r['candidate_decision'] for r in audit)),
        'approved_inside_mentions':covered,'accepted_name_mentions':total,'approved_mention_coverage_percent':round(100*covered/total,2),
        'unresolved_categories':dict(categories),'unresolved_mentions_by_category':dict(weighted),
        'initial_no_match_now_approved_inside':sum(original[r['canonical_entity_id']]['status']=='no_match' and r['status']=='approved_inside' for r in rows),
        'saved_successful_followup_searches':sum(t.get('cache_key') is not None for t in targeted),
        'deferred_provider_errors':sum(t.get('status')=='deferred_provider_error' for t in targeted),
        'remaining_planned_followups':len(remaining_plan),
        'method':'Earlier individual landmark checks, conservative name/type/address rules, explicit source-context decisions, and user-supplied local OSM named-road centroids where available. Not independent ground validation.',
        'limitation':'Unresolved features are preserved, not treated as absent. Current point coverage is insufficient to claim complete spatial signatures. Roads and mixed neighborhood/locality extents require further work.'}
    area_path=g.BASE/'area_resolution_v1/summary.json'
    area=None
    if area_path.exists():
        candidate=json.loads(area_path.read_text(encoding='utf-8'))
        if all((g.ROOT/path).exists() and g.sha((g.ROOT/path).read_bytes())==digest for path,digest in candidate['input_fingerprints'].items()):
            area=candidate
            summary['combined_area_stage']={k:area[k] for k in ['combined_resolved_mentions','combined_coverage_percent','resolved_area_mentions']}
    g.save(OUT/'review_summary.json',summary)
    chunks=['''<!doctype html><html lang="en"><meta charset="utf-8"><title>Bogotá geocoding review results</title><style>
body{font:16px/1.5 system-ui;background:white;color:#172738;margin:24px;max-width:1500px}h1,h2{color:#142f47}table{border-collapse:collapse;width:100%;margin:18px 0}th,td{border:1px solid #c7d1db;padding:10px;text-align:left;vertical-align:top}th{background:#e8eff7;position:sticky;top:0}tr:nth-child(even){background:#f4f7fa}a{color:#0756a1}input,select{font:inherit;padding:8px;margin-right:12px}.table-wrap{overflow:auto;max-height:75vh}.context{white-space:pre-wrap;max-width:850px;margin:12px 0;padding:12px;background:#eef4fa}summary{cursor:pointer;color:#0756a1;font-weight:600}.note{background:#fff2cb;padding:15px}td:first-child{min-width:170px}</style>
<h1>Bogotá geocoding review results</h1><p>Every cached candidate was checked with conservative rules; selected difficult cases also received individual context review. This is not an independent site survey or held-out accuracy assessment. Original descriptions, mention offsets, source metadata and counts are preserved.</p>''']
    if area:
        chunks.append('<p><b>Latest combined point coverage including area scope decisions: '+str(area['combined_resolved_mentions'])+' / '+str(area['accepted_mentions'])+' ('+str(area['combined_coverage_percent'])+'%).</b> <a href="../area_resolution_v1/area_review.html">Open the newer occurrence-level area review and combined count tables</a>. Some original names remain unresolved as a whole because their individual mentions have different meanings.</p>')
    chunks.append('<p><b>Canonical-only approved inside mentions: '+str(covered)+' / '+str(total)+' ('+str(summary['approved_mention_coverage_percent'])+'%).</b> Remaining area names and unmatched features can bias KDE; maps are not ready for final comparison.</p>')
    if (g.BASE/'local_roads_v1/provenance.json').exists():
        chunks.append('<p>Road centroids were derived offline from the user-supplied OSM GeoPackage. <a href="../local_roads_v1/road_centroids.csv">Road centroids and unmatched names</a> | <a href="../local_roads_v1/matched_segments.csv">Matched OSM segments</a>. Centroids can lie off the road line while remaining inside Bogotá. All matching named parts contribute; disconnected parts and source completeness are documented.</p>')
    chunks.append('<p>'+esc('; '.join(f'{k}: {v}' for k,v in summary['identity_statuses'].items()))+'</p>')
    chunks.append('<p class="note">Wrong candidates are rejected without deleting the intended place. An unmatched place stays unresolved. Foreign countries and verified outside-city features are retained in the audit and excluded from KDE. Temporary provider errors stopped new requests; the remaining planned searches are recorded separately.</p>')
    chunks.append('<h2>Unresolved categories</h2><table><tr><th>Category</th><th>Place identities</th><th>Mentions</th></tr>'+''.join('<tr><td>'+esc(k)+'</td><td>'+str(v)+'</td><td>'+str(weighted[k])+'</td></tr>' for k,v in categories.most_common())+'</table>')
    chunks.append('<h2>Place decisions and source contexts</h2><p>Click <b>Read source context</b> in any row to expand the examples. The document IDs link to the exact analysis text. Edit the main <a href="../geocode_review.csv">geocode_review.csv</a> for manual corrections; user edits take priority over later rule refreshes.</p><input id="filter" placeholder="Filter by name, status or reason"><select id="status"><option value="">All statuses</option><option value="approved_inside">Approved inside</option><option value="unresolved">Unresolved</option><option value="outside_boundary">Approved identity outside</option></select><div class="table-wrap"><table id="decisions"><thead><tr><th>Place</th><th>Mentions</th><th>Status</th><th>Selected feature / reason</th><th>Source context</th></tr></thead><tbody>')
    for r in sorted(rows,key=lambda r:-int(r['mentions'])):
        contexts=[]
        for m in examples[r['canonical_entity_id']]:
            link=os.path.relpath(g.ROOT/m['input_text_path'],OUT).replace('\\','/')
            contexts.append('<div class="context"><a href="'+esc(link)+'">'+esc(m['doc_id'])+'</a> — '+esc(m['raw_mention'])+'<br>'+esc(m['source_context'])+'</div>')
        details='<details><summary>Read source context</summary>'+''.join(contexts)+'</details>'
        note=esc(r['review_notes'] or r['warning'])
        if r['status'].startswith('approved'):
            note='<a href="'+esc(r['source_url'])+'">'+esc(r['selected_candidate_id'])+'</a><br>'+esc(r['latitude'])+', '+esc(r['longitude'])+'<br>'+note
        chunks.append('<tr data-status="'+esc(r['status'])+'">'+''.join('<td>'+v+'</td>' for v in [esc(r['canonical_name']),r['mentions'],esc(r['status']),note,details])+'</tr>')
    chunks.append('''</tbody></table></div><h2>Evidence files</h2><ul><li><a href="candidate_review.csv">Every candidate decision and reason</a></li><li><a href="unresolved_priority_queue.csv">Unresolved queue, ranked by mention count</a></li><li><a href="remaining_targeted_searches.json">Pending or deferred searches</a></li><li><a href="individual_review_evidence.json">Individual review evidence and references</a></li></ul><p>© OpenStreetMap contributors, ODbL 1.0. Coordinates are from cached OSM geometry; no coordinates were guessed.</p><script>
function filter(){let q=document.getElementById('filter').value.toLowerCase(),s=document.getElementById('status').value;document.querySelectorAll('#decisions tbody tr').forEach(r=>r.hidden=!(r.textContent.toLowerCase().includes(q)&&r.dataset.status.includes(s)))}document.getElementById('filter').oninput=filter;document.getElementById('status').onchange=filter;</script></html>''')
    (OUT/'review_report.html').write_text(''.join(chunks),encoding='utf-8')
    print(json.dumps(summary))

if __name__=='__main__':build()
