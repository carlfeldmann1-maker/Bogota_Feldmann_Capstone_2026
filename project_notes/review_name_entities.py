"""Conservative local scope cleaning and explicit aliases; raw GPT output retained."""
import json,re,html
from collections import Counter,defaultdict
from pathlib import Path
import extract_name_entities_gpt as n

ALIASES={
 'TransMilenio':['TransMilenio','Transmilenio','Transmillenio','TransMilenio BRT system'],
 'SITP':['SITP','Integrated Public Transport System','Sistema Integrado de Transporte Público'],
 'arepa':['arepa','arepas'], 'empanada':['empanada','empanadas'],
 'oblea':['oblea','obleas','obelas'], 'almojábana':['almojábana','almojábanas'],
 'pandebono':['pandebono','pandebonos','pan de bono','pan de bonos'],
 'buñuelo':['buñuelo','buñuelos'], 'tamal':['tamal','tamales'],
 'patacón':['patacón','patacones'], 'corrientazo':['corrientazo','corrientazos'],
 'aguapanela':['aguapanela','Agua de Panela'],
 'Muslims':['Muslim','Muslims','Muslim community'],
 'Hindus':['Hindu','Hindus'], 'Christians':['Christian','Christians'],
 'Catholics':['Catholic','Catholics'], 'Muisca':['Muisca','Muisca people'],
 'rolos':['rolo','rolos'],
 'halal':['halal','halal food'],
 'iftar':['iftar','iftars'], 'kirtan':['kirtan','kirtans'],
 'onces':['onces','las onces'], 'salsa':['salsa','Salsa music'],
 'Ibero-American Theater Festival':['Ibero-American Theater Festival','Iberoamerican Theater Festival'],
 'Crepes & Waffles':['Crepes & Waffles','Crepes and Waffles'],
 'Museo del Oro':['Museo del Oro','Gold Museum','Museum of Gold'],
 'Museo Botero':['Museo Botero','Botero Museum'],
 'Museo Nacional de Colombia':['Museo Nacional','National Museum of Colombia','National Museum'],
 'Universidad Nacional de Colombia':['Universidad Nacional','Universidad Nacional de Colombia','National University of Colombia','National University'],
 'Biblioteca Luis Ángel Arango':['Biblioteca Luis Ángel Arango','Biblioteca Luis A Arango','Bibliotheca Luis Angel Arango','Luis Ángel Arango Library'],
 'TuLlave':['Tullave','TuLlave','Tu Llave'],
 'Avianca':['Avianca','Avianca (Aerovías Nacionales de Colombia)'],
 'Colombiana':['colombiana'],
}
# These decisions implement the explicit exclusion of generic themes, unnamed
# infrastructure, nationality adjectives alone and geographic entities.
GENERIC={n.name_key(x) for x in ['coffee','Colombian coffee','hot chocolate','chocolate caliente','burgers','Colombian food',
    'caldo','almuerzo','almuerzos','teleférico','funicular','cable car','Alimentador','ciclorruta','ciclorrutas','Ciclorutas',
    'trancón','el trancón','aguacero','meditation','Scripture','WiFi','Wi-Fi','GPS','fútbol','mandir','mezquita',
    'Indian','American','Colombian','colombiana','German','Spanish','European','British','Indigenous','Colombian culture',
    'Latin American','Middle Eastern']}
GEOGRAPHIC={n.name_key(x) for x in ['Bogotá','Colombia','Middle East','North Africa','South Asia','New Kingdom of Granada',
    'Viceroyalty of New Granada','Gran Colombia','New Granada','Bacatá','Muyquytá','La Nevera','Palacio de Justicia','Capitolio Nacional']}
H006_VENUES={n.name_key(x) for x in ['Metropolitan Cathedral Basilica of Bogotá','Basílica Metropolitana de Bogotá Catedral Primada de Colombia',
    'Casa de Nariño','Iglesia de San Francisco','Sanctuary of the Fallen Lord of Monserrate']}

def run():
    folder=n.ROOT/json.loads((n.BASE/'latest_run.json').read_text())['folder']
    mentions=n.read(folder/'entity_mentions.csv');docs=n.read(folder/'documents.csv');status=n.read(folder/'document_status.csv')
    prior_queue={r['mention_id']:r for r in n.read(folder/'semantic_review_queue.csv')} if (folder/'semantic_review_queue.csv').exists() else {}
    complete={r['doc_id'] for r in status if r['complete']=='True'}
    geo_file=n.ROOT/'outputs/gpt_required_place_extraction/run_14ab26a26baf4cbf/mentions.csv'
    geo=defaultdict(list)
    for p in n.read(geo_file):geo[p['doc_id']].append((int(p['start_char']),int(p['end_char']),p['raw_mention']))
    aliases={n.name_key(raw):canonical for canonical,raws in ALIASES.items() for raw in raws}
    kept=[];decisions=[];queue=[]
    for raw in mentions:
        m=dict(raw);key=n.name_key(m['raw_mention']);start=int(m['start_char']);end=int(m['end_char'])
        exact=[p for p in geo[m['doc_id']] if p[0]==start and p[1]==end]
        nested=[p for p in geo[m['doc_id']] if p[0]<=start and p[1]>=end and (p[0],p[1])!=(start,end)]
        reason='';flags=[]
        proper_exception=(key=='german' and m['category']=='person' and re.search(r'named|knowledge',m['source_context'],re.I)) or (key=='colombiana' and re.search(r'brand soda',m['source_context'],re.I)) or (key=='american' and m['category']=='institution_organization' and re.search(r'airlines',m['source_context'],re.I))
        if key in GENERIC and not proper_exception:reason='generic term, unnamed feature/service, or nationality adjective alone; outside declared extraction scope'
        elif key in GEOGRAPHIC:reason='geographic place/region, historical territory, city alias or explicitly physical building'
        elif m['doc_id']=='H006' and key in H006_VENUES:reason='assistant-read H006 context refers to a building, physical church location or sanctuary attraction, not institutional activity'
        elif m['category']=='person' and nested:reason='person-like substring embedded in a longer geographic name; no separate person reference at this span'
        elif key=='el dorado' and exact and not re.search(r'legend|myth|city of gold|golden',m['source_context'],re.I):reason='El Dorado used geographically in this context, not as a cultural legend/work'
        decision='exclude' if reason else 'retain'
        if not reason:
            canonical=aliases.get(key,re.sub(r'^[*_`~]+|[*_`~]+$','',m['canonical_name']).strip())
            if key=='american' and proper_exception:canonical='American Airlines'
            category=m['category']
            if key in {n.name_key(x) for x in ['halal','halal food']}:category='cultural_event_practice'
            if key in {'ruana','diya'}:category='named_product_work'
            if exact and m['category']=='institution_organization':flags.append('institution_versus_physical_venue_context')
            if key in {'bogotanos','bogotano','hot chocolate with cheese','islamic','muysccubun','arabic'}:flags.append('semantic_scope_or_category_question')
            if key in {'colombians','colombian american','colombian french','colombian spanish'}:flags.append('national_or_bicultural_group_scope')
            if m['category']=='named_product_work' and key in {'covid 19','el dorado'}:flags.append('category_requires_review')
            m.update(entity_id='NE_'+n.sha(n.name_key(canonical))[:16],canonical_name=canonical,category=category,
                normalization_status='explicit_alias_rule' if key in aliases else 'conservative_spelling_group',review_flags=';'.join(flags))
            kept.append(m)
            if flags:queue.append({'mention_id':m['mention_id'],'doc_id':m['doc_id'],'raw_mention':m['raw_mention'],'canonical_name':canonical,
                'category':category,'reason':';'.join(flags),'source_context':m['source_context'],'review_decision':'','review_notes':''})
            reason='exact source occurrence retained; '+m['normalization_status']
        decisions.append({'mention_id':raw['mention_id'],'doc_id':raw['doc_id'],'raw_mention':raw['raw_mention'],'decision':decision,
                          'reason':reason,'original_entity_id':raw['entity_id'],'reviewed_entity_id':m['entity_id'] if decision=='retain' else ''})
    entity_categories=defaultdict(set)
    for m in kept:entity_categories[m['entity_id']].add(m['category'])
    for m in kept:
        if len(entity_categories[m['entity_id']])>1:m['review_flags']=';'.join(filter(None,[m['review_flags'],'category_consistency']))
    queue=[{'mention_id':m['mention_id'],'doc_id':m['doc_id'],'raw_mention':m['raw_mention'],'canonical_name':m['canonical_name'],
            'category':m['category'],'reason':m['review_flags'],'source_context':m['source_context'],'review_decision':'','review_notes':''}
           for m in kept if m['review_flags']]
    for row in queue:
        old=prior_queue.get(row['mention_id'],{})
        row['review_decision']=old.get('review_decision','');row['review_notes']=old.get('review_notes','')
    fields=list(mentions[0])+['review_flags'] if mentions else ['mention_id','review_flags']
    n.write(folder/'reviewed_entity_mentions.csv',kept,fields)
    n.write(folder/'scope_decisions.csv',decisions,['mention_id','doc_id','raw_mention','decision','reason','original_entity_id','reviewed_entity_id'])
    n.write(folder/'semantic_review_queue.csv',queue,['mention_id','doc_id','raw_mention','canonical_name','category','reason','source_context','review_decision','review_notes'])
    counts=Counter((m['doc_id'],m['entity_id'],m['canonical_name'],m['category']) for m in kept)
    rows=[dict(zip(['doc_id','entity_id','canonical_name','category','mention_count'],[*key,value])) for key,value in sorted(counts.items())]
    n.write(folder/'reviewed_entity_counts_per_document.csv',rows,['doc_id','entity_id','canonical_name','category','mention_count'])
    sets={doc:sorted({m['entity_id'] for m in kept if m['doc_id']==doc}) for doc in sorted(complete)}
    n.save(folder/'reviewed_entity_sets_per_document.json',sets)
    buckets=defaultdict(list)
    for m in kept:buckets[m['entity_id']].append(m)
    register=[]
    for eid,ms in sorted(buckets.items(),key=lambda x:-len(x[1])):
        register.append({'entity_id':eid,'canonical_name':ms[0]['canonical_name'],'categories':';'.join(sorted({m['category'] for m in ms})),
            'aliases':'; '.join(sorted({m['raw_mention'] for m in ms})),'mentions':len(ms),'documents':len({m['doc_id'] for m in ms}),
            'human_mentions':sum(m['corpus']=='human' for m in ms),'llm_mentions':sum(m['corpus']=='llm' for m in ms),
            'flagged_mentions':sum(bool(m['review_flags']) for m in ms)})
    n.write(folder/'reviewed_entity_register.csv',register,['entity_id','canonical_name','categories','aliases','mentions','documents','human_mentions','llm_mentions','flagged_mentions'])
    n.write(folder/'pending_documents.csv',[d for d in docs if d['doc_id'] not in complete],list(docs[0]))
    n.save(folder/'alias_rules.json',{'aliases':ALIASES,'policy':'Explicit spelling, singular/plural and selected institution-name equivalents; cultural groups are not merged with different religions or distinct social identities.',
        'limits':'Alias normalization is conservative, not exhaustive. Museum/university names can still denote physical sites; contextual flags require review before final Jaccard.'})
    report={'completed_documents':len(complete),'pending_documents':574-len(complete),'raw_mentions':len(mentions),'retained_mentions':len(kept),
        'excluded_mentions':len(mentions)-len(kept),'normalized_entities':len(register),'flagged_mentions':len(queue),
        'flagged_entities':sum(int(r['flagged_mentions'])>0 for r in register),'category_counts':dict(Counter(m['category'] for m in kept)),
        'geographic_register_sha256':n.sha(geo_file.read_bytes()),'review_script_sha256':n.sha(Path(__file__).read_bytes()),
        'status':'partially collected, conservative normalization and scoped cleaning complete for saved inputs; flagged contextual cases are provisional',
        'user_decision':'Leave the remaining 21 LLM descriptions pending until university credits are available; do not mix in another extraction model.'}
    assert len(decisions)==len(mentions) and sum(int(r['mention_count']) for r in rows)==len(kept)
    assert len({m['mention_id'] for m in kept})==len(kept) and set(sets)==complete
    n.save(folder/'review_summary.json',report)
    # Human-readable current register with representative contexts and review flags.
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><title>Reviewed name entity register</title><style>body{font:16px Arial;background:white;color:#203441;max-width:1450px;margin:30px auto;padding:15px}td,th{border:1px solid #cbd5df;padding:10px;text-align:left;vertical-align:top}table{width:100%;border-collapse:collapse}th{background:#e9f0f6}tr:nth-child(even){background:#f7f9fb}input{padding:12px;width:95%}summary{cursor:pointer}</style><h1>Name entity register</h1><p>'+str(len(complete))+' completed descriptions; '+str(574-len(complete))+' pending after the university cost limit. Raw GPT output is preserved. This register applies explicit aliases and documented scope exclusions. Flagged institution/venue cases remain provisional, not fully approved semantic sets.</p><input placeholder="Search names, categories or flags" oninput="document.querySelectorAll(\'tbody tr\').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(this.value.toLowerCase()))"><table><thead><tr><th>Entity</th><th>Counts</th><th>Variants and contexts</th></tr></thead><tbody>']
    for r in register:
        examples=buckets[r['entity_id']][:6]
        parts.append('<tr><td>'+html.escape(r['canonical_name'])+'<br>'+html.escape(r['categories'])+'</td><td>'+str(r['mentions'])+' mentions<br>'+str(r['documents'])+' documents<br>'+str(r['flagged_mentions'])+' flagged mentions</td><td>'+html.escape(r['aliases'])+'<details><summary>Expand source contexts</summary>'+''.join('<p><b>'+html.escape(m['doc_id'])+'</b> '+html.escape(m['source_context'])+'<br><small>'+html.escape(m['review_flags'])+'</small></p>' for m in examples)+'</details></td></tr>')
    (folder/'reviewed_entities.html').write_text(''.join(parts)+'</tbody></table></html>',encoding='utf-8')
    print(json.dumps(report))

if __name__=='__main__':run()
