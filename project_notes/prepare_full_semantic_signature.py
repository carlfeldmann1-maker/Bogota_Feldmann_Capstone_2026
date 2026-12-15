"""Normalize the full-corpus extension and assemble checked semantic inputs offline."""
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import extract_name_entities_gpt as n
import normalize_required_places as geo
import review_name_entities as entity_rules
import resolve_name_entity_flags as context

ROOT = n.ROOT
SOURCE = ROOT/'outputs/full_corpus_extraction'
OUT = ROOT/'outputs/semantic_signature_complete'
OUT.mkdir(exist_ok=True)
SPATIAL = ROOT/'outputs/geocoding/best_fit_v1'
NORMAL = ROOT/'outputs/place_normalization/gpt_integration_v1'
REVIEW = ROOT/'outputs/name_entity_review/review_v1'
EMBED = ROOT/'outputs/semantic_embeddings'
MUNDANE_PLACES = {geo.norm(x) for x in (
    'Andean', 'Colombian', 'South American', 'Latin American', 'TransMilenio stations',
    'Ciclovia', 'autopista', 'avenida', 'neighborhood', 'district', 'city', 'airport',
    'bus stop', 'the eastern side', 'TransMiZonal',
)}
PLACES_ONLY = {n.name_key(x) for x in (
    'Palacio de Justicia', 'Palace of Justice', 'Capitolio Nacional', 'National Capitol',
    'Jardin Botanico', 'Bogota Botanical Garden', 'Centro Comercial Andino',
    'Salt Cathedral of Zipaquira', 'Plaza de Bolivar', 'Eastern Hills',
)}
FOOD_ALIASES = {'sancochos':'sancocho','calentados':'calentado','picadas':'picada',
                'ajiacos':'ajiaco','chicharrones':'chicharrón','chicharron':'chicharrón'}
VENUE_ALIASES = {
    'andres dc':'Andrés D.C. (De Corazón)',
    'quiebra canto':'Quiebracanto',
    'libertario':'Libertario Coffee Roasters',
    'leo cocina y cava':'Leo',
    'cinemateca':'Cinemateca de Bogotá',
    'cinemateca distrital':'Cinemateca de Bogotá',
    'gold museum museo del oro':'Museo del Oro',
}
NAMED_PROVIDERS = {'la puerta de la candelaria','el gato gris','el goce pagano',
                   'misia','club el nogal','country club de bogota','azahar'}


def load(path):
    return json.loads(path.read_text(encoding='utf8'))


def place_reviewer(prior):
    inventory=geo.read(geo.OUT/'original_review_files/place_register.csv')
    plan=load(geo.PLAN)
    assert geo.digest((geo.OUT/'original_review_files/place_register.csv').read_bytes())==plan['input_register_sha256']
    lookup={geo.norm(r['name_for_review']):(i,r) for i,r in enumerate(inventory)}
    aliases={}
    for group in plan['alias_groups']:
        for i in group['indices']:
            aliases[geo.norm(inventory[i]['name_for_review'])]=(group['canonical_name'],group['feature_type'])
    curated=load(ROOT/'project_notes/gpt_place_normalization_plan.json')['name_rules']
    canonical={}
    names=defaultdict(set)
    observed=defaultdict(set)
    for row in prior + geo.read(geo.OUT/'canonical_places.csv'):
        if not row.get('canonical_entity_id') or row.get('spatial_status')=='excluded_nonspecific_detection':
            continue
        key=row['canonical_entity_id']
        canonical[key]=(row['canonical_name'],row['feature_type'])
        names[geo.norm(row['canonical_name'])].add(key)
        if row.get('raw_mention'):
            observed[geo.norm(row['raw_mention'])].add(key)
    for row in geo.read(NORMAL/'reviewed_gpt_mentions.csv'):
        if row['decision']=='approve' and row['canonical_entity_id'] in canonical:
            observed[geo.norm(row['raw_mention'])].add(row['canonical_entity_id'])
    for alias,target in {
        'gold museum (museo del oro)':'museo del oro',
        'primada cathedral':'catedral primada de colombia',
    }.items():
        if len(names[target])==1:
            observed[alias].update(names[target])

    def review(row,text,start,end):
        raw=row['raw_mention']
        key=geo.norm(raw)
        if row['target_city_country']=='True':
            return 'exclude','','','study city/country'
        if key in MUNDANE_PLACES:
            return 'exclude','','','unnamed feature, adjective, event or transit service'
        rule=curated.get(key)
        if rule and rule['decision']=='alias' and rule['canonical_entity_id'] in canonical:
            identity=rule['canonical_entity_id']
            return 'retain',identity,canonical[identity][0],'existing reviewed alias'
        if rule and rule['decision'] in {'reject','exclude_target'}:
            return 'exclude','','',rule['reason']
        if rule and rule['decision']=='approve':
            judgment=geo.accept(rule['canonical_name'],rule['feature_type'],rule['reason'])
        else:
            index,record=lookup.get(key,(-1,{'name_for_review':raw}))
            judgment=geo.classify(record,index,text,start,end,plan,aliases)
        if judgment['decision']=='uncertain':
            local=geo.norm(text[max(0,start-100):end+75])
            area_names={'lourdes':'Lourdes area (Chapinero, Bogotá)', 'salitre':'Salitre urban area (Bogotá)'}
            if key in area_names and re.search(r'\b(?:area|sector|neighborhoods?|districts?|barrio|zona)\b',local):
                matches=names[geo.norm(area_names[key])]
                if len(matches)==1:
                    ident=next(iter(matches))
                    return 'retain',ident,canonical[ident][0],'context identifies the previously reviewed area'
        if judgment['decision']=='approve':
            name=judgment['canonical_name']
            ident=judgment['canonical_entity_id']
            matches=names[geo.norm(name)]
            typed={item for item in matches if canonical[item][1]==judgment['feature_type']}
            exact=typed or matches
            if len(exact)==1:
                ident=next(iter(exact))
                name=canonical[ident][0]
            return 'retain',ident,name,judgment['review_reason']
        reason=judgment['review_reason']
        if judgment['decision']=='exclude_target' or (judgment['decision']=='reject' and
            (key in lookup or not reason.startswith('Generic/unnamed feature'))):
            return 'exclude','','',reason
        if judgment['decision']=='unresolved' or judgment['decision']=='uncertain' or (rule and rule['decision']=='uncertain'):
            return 'hold','','',reason
        alias_key=n.name_key(raw)
        alias_name=VENUE_ALIASES.get(alias_key) if alias_key in {'quiebra canto','andres dc','gold museum museo del oro'} else None
        known=(names[geo.norm(alias_name)] if alias_name else set()) or names[key] or observed[key]
        if len(known)==1:
            ident=next(iter(known))
            return 'retain',ident,canonical[ident][0],'unambiguous existing name'
        if len(known)>1:
            return 'hold','','','multiple previously reviewed referents'
        if not key or not any(c.isalpha() for c in key):
            return 'exclude','','','no explicit name'
        name=alias_name or raw
        return 'literal',geo.identity(name,'new_name'),name,'new explicit candidate, grouped by normalized spelling or clear alias'

    return review


def entity_reviewer(prior):
    known=defaultdict(set)
    registry={}
    for row in prior:
        identity=row['entity_id']
        registry[identity]=row['canonical_name']
        for field in ('raw_mention','canonical_name'):
            known[n.name_key(row[field]),row['category']].add(identity)
    aliases={n.name_key(raw):target for target,forms in entity_rules.ALIASES.items() for raw in forms}

    def review(row,text,start,end,geos):
        raw=row['raw_mention']
        key=n.name_key(raw)
        cat=row['category']
        excerpt=text[max(start-65,0):end+65]
        exceptions=((key=='colombiana' and re.search(r'soda|drink|gaseosa',excerpt,re.I)) or
                    (key=='american' and re.search(r'airline',excerpt,re.I)) or
                    (key=='german' and cat=='person' and re.search(r'named|owner',excerpt,re.I)))
        if key in entity_rules.GEOGRAPHIC or key in PLACES_ONLY:
            return 'exclude','','',cat,'existing geographic-scope exclusion'
        if key in entity_rules.GENERIC and not exceptions:
            return 'exclude','','',cat,'existing generic-term exclusion'
        nested=any(lo<=start and end<=hi and (start,end)!=(lo,hi) for lo,hi,_ in geos)
        exact=any((lo,hi)==(start,end) for lo,hi,_ in geos)
        if cat=='person' and nested:
            return 'exclude','','',cat,'person substring inside a place name'
        name=aliases.get(key,raw.strip('*_~` '))
        if cat=='institution_organization':
            name=VENUE_ALIASES.get(key,name)
        contextual=(cat=='institution_organization' or key in context.PHYSICAL or key in context.MARKETS or
                    key in {'el dorado','colombians','bogotano','bogotanos','arabic','islamic','islam','muysccubun','covid 19','hot chocolate with cheese'})
        if contextual:
            judged=context.decide({'start_char':start,'end_char':end,'canonical_name':name,
                                   'raw_mention':raw,'category':cat},text,geos)
            name,cat=judged['canonical_name'],judged['category']
            if judged['decision']=='exclude':
                return 'exclude','','',cat,judged['reason']
            service=key in NAMED_PROVIDERS and re.search(r'\b(?:food|meal|dine|eat|lunch|dinner|coffee|club|dance|salsa|menu|drink|restaurant|caf[eé])\b',excerpt,re.I)
            if judged['decision']=='uncertain' and (exact or key=='el dorado') and key!='muisca confederation' and not service:
                return 'hold','','',cat,'geographic overlap or an unresolved contextual referent'
        if cat=='food_drink':
            name=FOOD_ALIASES.get(n.name_key(name),name)
        if key=='muisca confederation':
            name,cat='Muisca Confederation','cultural_group'
        if key=='american' and exceptions:
            name='American Airlines'
        choices=known[n.name_key(name),cat] or known[key,cat]
        if len(choices)>1:
            return 'hold','','',cat,'multiple prior identities for name and category'
        if len(choices)==1:
            identity=next(iter(choices))
            return 'retain',identity,registry[identity],cat,'matches reviewed entity'
        return 'literal','NE_'+n.sha(n.name_key(name))[:16],name,cat,'new named entity or explicit alias'

    return review


def run():
    manifest=n.read(EMBED/'document_manifest.csv')
    spatial=n.read(SPATIAL/'documents.csv')
    human=[r for r in spatial if r['corpus']=='human']
    source_docs={r['doc_id']:r for r in spatial}
    texts=load(EMBED/'unique_plain_texts.json')
    old_places=n.read(SPATIAL/'spatial_mentions.csv')
    old_entities=n.read(REVIEW/'entity_mentions.csv')
    review_place=place_reviewer(old_places)
    review_entity=entity_reviewer(old_entities)
    sets={k:defaultdict(set) for k in ('places','entities')}
    names={k:{} for k in sets}
    for kind,rows,field in [('places',old_places,'canonical_entity_id'),('entities',old_entities,'entity_id')]:
        for row in rows:
            if row.get('spatial_status')=='excluded_nonspecific_detection':
                continue
            identity=row[field]
            assert identity and source_docs[row['doc_id']]['input_sha256']==row['analysis_text_sha256']
            sets[kind][row['doc_id']].add(identity)
            names[kind].setdefault(identity,row['canonical_name'])
    audit=[]
    geos=defaultdict(list)
    cached_original={}
    new_rows=n.read(SOURCE/'grounded_candidates.csv')
    for row in new_rows:
        if row['kind']=='places':
            geos[row['doc_id'],row['extraction_text_sha256']].append((int(row['start']),int(row['end']),row['raw_mention']))
    for row in old_places:
        geos[row['doc_id'],row['analysis_text_sha256']].append((int(row['start_char']),int(row['end_char']),row['raw_mention']))
    for row in new_rows:
        kind,doc,hash_=row['kind'],row['doc_id'],row['extraction_text_sha256']
        if hash_ not in texts and hash_ not in cached_original:
            cached_original[hash_]=(ROOT/source_docs[doc]['input_text_path']).read_text(encoding='utf8')
            assert n.sha(cached_original[hash_])==hash_
        text=texts.get(hash_,cached_original.get(hash_))
        start,end=int(row['start']),int(row['end'])
        raw=row['raw_mention']
        assert text[start:end]==raw
        category=row['category']
        if (start>0 and text[start-1].isalpha() and raw[0].isalpha()) or (end<len(text) and text[end].isalpha() and raw[-1].isalpha()):
            decision,identity,name,reason='exclude','','','substring inside a longer word'
        elif kind=='places':
            decision,identity,name,reason=review_place(row,text,start,end)
        else:
            decision,identity,name,category,reason=review_entity(row,text,start,end,geos[doc,hash_])
        if decision in {'retain','literal'}:
            sets[kind][doc].add(identity)
            names[kind].setdefault(identity,name)
        audit.append({**row,'review_decision':decision,'canonical_id':identity,
                      'canonical_name':name,'review_category':category,'review_reason':reason,
                      'source_context':' '.join(text[max(0,start-85):end+85].split())})
    docs=[{**r,'corpus':'llm'} for r in manifest]+human
    all_ids={r['doc_id'] for r in docs}
    assert len(docs)==len(all_ids)==1454
    status=n.read(SOURCE/'document_status.csv')
    assert all(r['complete']=='True' for r in status)
    assert Counter(r['kind'] for r in status)=={'places':880,'entities':901}
    groups=Counter((r['model_or_source'],r['temperature'],r['reasoning'],r['perspective']) for r in manifest)
    assert len(groups)==288 and set(groups.values())=={5}
    assert all((EMBED/'text-embedding-3-large'/(r['input_sha256']+'.npy')).is_file() for r in manifest)
    for kind in sets:
        assert set(sets[kind])<=all_ids
    place_plain_folder=ROOT/load(ROOT/'outputs/plain_text_preparation/latest_run.json')['folder']
    human_plain={r['doc_id']:r for r in n.read(place_plain_folder/'document_manifest.csv') if r['corpus']=='human'}
    assert set(human_plain)=={r['doc_id'] for r in human}
    human_names=['Reddit H001','Reddit H002','Wikipedia','Wikivoyage','Wikitravel','Britannica','Colombia Travel','Reuters','Wendy Perrin',*[f'Tripadvisor {i}' for i in range(1,6)]]
    human_inputs=[]
    for row,label in zip(sorted(human,key=lambda r:r['doc_id']),human_names):
        plain=human_plain[row['doc_id']]
        text=(ROOT/plain['plain_text_path']).read_text(encoding='utf8')
        assert plain['plain_text_sha256']==n.sha(text) and row['analysis_language']=='English'
        human_inputs.append({'doc_id':row['doc_id'],'label':label,'language':'English',
                             'source_or_thread':row['human_kde_group'] if row['model_or_source']=='Reddit' else row['doc_id'],
                             'text_path':plain['plain_text_path'],'text_sha256':plain['plain_text_sha256']})
    n.write(OUT/'human_embedding_inputs.csv',human_inputs,list(human_inputs[0]))
    n.write(OUT/'normalization_audit.csv',audit,list(audit[0]))
    n.write(OUT/'identity_review_queue.csv',[r for r in audit if r['review_decision']=='hold'],list(audit[0]))
    n.save(OUT/'document_sets.json',{k:{d:sorted(v[d]) for d in sorted(all_ids)} for k,v in sets.items()})
    n.save(OUT/'canonical_names.json',names)
    n.save(OUT/'summary.json',{'llm_documents':len(manifest),'human_documents':len(human),
        'configurations':18,'perspectives':16,'repetitions':5,
        'normalization':{kind:dict(Counter(r['review_decision'] for r in audit if r['kind']==kind)) for kind in sets},
        'policy':'Previously reviewed sets preserved. New unambiguous aliases and context rules applied. Unmatched explicit names are grouped by spelling. Unresolved referents are withheld in an audit queue.'})
    print((OUT/'summary.json').read_text(encoding='utf8'))


if __name__=='__main__':
    run()
