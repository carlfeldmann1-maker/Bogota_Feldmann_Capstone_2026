"""Offline contextual review overlay; preserve the frozen GPT extraction."""
import json,re,html
from pathlib import Path
from collections import Counter,defaultdict
import extract_name_entities_gpt as n

OUT=n.ROOT/'outputs/name_entity_review/review_v1'
ALIASES={
 'Universidad de los Andes':['Universidad de los Andes','University of the Andes, Colombia','Los Andes','Andes','Uniandes'],
 'Pontificia Universidad Javeriana':['Pontificia Universidad Javeriana','Javeriana','La Javeriana','Universidad Javeriana','Pontifical Xavierian University','Xavier Pontifical University'],
 'Universidad Externado de Colombia':['Universidad Externado','Universidad Externado de Colombia','Externado'],
 'Universidad Nacional de Colombia':['Universidad Nacional de Colombia','Universidad Nacional','National University of Colombia','National University','Nacional'],
 'Universidad del Rosario':['Universidad del Rosario','Our Lady of the Rosary University'],
 'Universidad Santo Tomás':['Universidad Santo Tomas','University of Santo Tomás','Saint Thomas Aquinas University'],
 'Universidad de La Salle':['La Salle University','La Salle University, Colombia','Universidad de la Salle','La Salle'],
 'Universidad de La Sabana':['University of La Sabana','Universidad de la Sabana'],
 'Universidad de América':['University of America','Universidad de America'],
 'Universidad Piloto de Colombia':['Pilot University of Colombia','Universidad Piloto de Colombia'],
 'Universidad Distrital':['District University of Bogotá','Distrital'],
 'Biblioteca Luis Ángel Arango':['Biblioteca Luis Ángel Arango','BLAA'],
 'Biblioteca Virgilio Barco':['Biblioteca Virgilio Barco','Virgilio Barco Library','Virgilio Barco'],
 'Biblioteca Nacional de Colombia':['National Library','National Library of Colombia'],
 'Museo Nacional de Colombia':['Museo Nacional de Colombia','Colombian National Museum'],
 'Museo Botero':['Museo Botero','Banco de la Republica Art Collection'],
 'Museo del Oro':['Museo del Oro','El Museo del Oro'],
 'Museo de Arte Moderno de Bogotá':['Museo de Arte Moderno de Bogotá (MAMBO)','Bogotá Museum of Modern Art','Bogota Museum of Modern Art (MAMBO)','Museum of Modern Art of Bogota','Bogota Museum of Modern Art','Museum of Modern Art (MAMBO)','Museum of Modern Art','Modern Art Museum','MamBo'],
 'Maloka':['Maloka','Maloka Science Center','Maloka Science and Technology Museum','Maloka Interactive sciences museums','Maloka Interactice Sciences Museum'],
 'Museo Colonial':['Museum of Colonial Art','Colonial Art Museum','Colonial Museum','Colonial Museum of Bogota'],
 'Museo del Chicó':['Museo del Chicó','Chicó Museum','Chicó Museum','Parque & Museo El Chico'],
 'Museo de la Independencia':['Museum of Independence','Museo de la Independencia','National Independence Museum'],
 'Teatro Colón':['Colon Theater','Teatro Colon','Columbus Theater'],
 'Centro Cultural Gabriel García Márquez':['Gabriel García Márquez Cultural Center','Centro Cultural Garcia Marquez','Cultural Center Gabriel García Marquez'],
 'Café Cultor':['Café Cultor','Cultor'],
 'Café Devoción':['Devoción','Café Devoción'],
 'Librería Wilborada 1047':['Wilborada 1047','Librería Wilborada 1047'],
 'Theatron':['Theatron','Theatron de Pelicula'],
 'Andrés Carne de Res':['Andrés Carne de Res','Andrés Carne de Res restaurant','Restaurant Andres Carne de Res'],
 'Platypus Hostel':['Platypus','Platypus Hostel'],
 'Bogotá Salsa Tour':['Bogota Salsa Tour'],
 'Bogotá Beer Company':['Bogota Beer Company'],
 'Bogotanos':['Bogotanos','Bogotano'],
}
ALIAS={n.name_key(x):target for target,forms in ALIASES.items() for x in forms}
PHYSICAL={n.name_key(x) for x in [
 'Republic of Colombia','United Provinces of New Granada','Our Lady of Hope','Nuestra Señora de la Esperanza',
 'El Dorado Airport','CATAM','Capitolio','National Capitol','National Capitol of Colombia','Palace of Justice',
 'Alcaldía','Paralelo 108','Santa Barbara Buisiness park','World Trade Center','Plaza de Toros de Santamaria','PPlaza de Toros de Santamaría',
 'León de Greiff Auditorium','Open Air Theater "La Media Torta"','Botanical Garden','Bogotá Botanical Garden','Jardín Botánico','Jardín Botánico José Celestino Mutis',
 'Jaime Duque Park','Salitre Magico','Mundo Aventura','Catedral de Sal','Quinta Simon Bolivar','Quinta de Bolivar Museum','Furnished Flat in Bogota','Second Hand Market']}
MARKETS={n.name_key(x) for x in ['Paloquemao Market','Usaquén Flea Market','Mercado de las Pulgas de Usaquén','Mercado La Perseverancia','Corabastos','Andino','El Retiro','Unicentro','Centro Comercial Santafé','Hacienda Santa Bárbara','Hacienda Santa Barbara shopping mall']}
COMMERCIAL={n.name_key(x) for x in [
 'Platypus','Fatima','Anandamayi Hostel','Casa Locombia','The Cranky Croc','Casa Bellavista','Abadia Colonial','Arlington Place','Tivoli Suites','B.O.G. Hotel','Bog Hotel','Cabrera Imperial','Casa Real 93','Bogotá Royal','Andino Royal','Hacienda Royal','Casa Dann Carlton','Meliá Santa Fe','Radisson','La Boheme Royal','Pavilion','Bogotá Plaza','A Bogotá on Holidays',"Lloyd's Apartasuites",
 'Prudencia','Nazca','Lola','Pravda','Salto del Angel','La Villa','Criterion','Leo','Harry Sasson','Mini-Mal','Nueve','El Chato','Salvo Patria','El Mediterráneo','Andres D.C. (De Corazon)','Andrés Carne de Res','La Juguetería',
 'Theatron','Theatron de Pelicula','Video Club','Quiebracanto','Cine Tonalá','Statua Gigante','Tejo La Embajada','Varietale','Amor Perfecto','Devoción','Café Devoción','Café Cultor','Cultor','Masa','Colo Coffee','Libertario Coffee Roasters','La Puerta Falsa','Pastelería Florida','Wilborada 1047','Librería Wilborada 1047','Casa Tomada','Éxito','Carulla','D1',
 'Bogota Bike Tours','Bogotravel tours','Bogota Salsa Tour','Salsa Classes Bogotá','Bogota Beer Company','DIBS by Culture Shock Colombia','Dibs','Galeria AMEB']}
INSTITUTION_RE=re.compile(r'muse(?:o|um)|library|biblioteca|theat(?:er|re)|teatro|cultural cent(?:er|re)|centro cultural|planetari|observatory|observatorio|conservatory|conservatorio|archiv|institute|instituto|university|universidad|javeriana|uniandes|\bexternado\b|\bmaloka\b',re.I)
RELIGIOUS_RE=re.compile(r'church|iglesia|cathedral|catedral|basilic|basílic|sanctuary|santuario|mosque|mezquita|chapel|temple|al.qurtubi|\bLa Tercera\b|\bLa Veracruz\b|\bSan Francisco\b|\bLa Catedral\b',re.I)
ROLE_RE=re.compile(r'collection|exhib|artwork|paintings|pieces of|works (?:of|by)|pre.hispanic|pre.columbian|craftsmanship|introduction to.*history|history.*(?:learn|museum)|reading|\bbooks\b|research|concert|workshop|courses|lessons|lectures|classes|enroll|study|studies|studying|students|classmates|academic|educat|cultural institutions|institutions (?:like|include)|libraries network|library network|administers|services|\bworship\b|\bpray\b|prayer|Jumu|congregation|parish|gathering|learning|films|movies|performances|experiments|interactive|scientific museums|science feels|science museum|practicing|pilgrimage',re.I)
EXTRA_ROLE_RE=re.compile(r'\bfilm\b|\bmovie\b|\bsculptures\b|Boterismo|exaggerated figures|institutions that teach languages|\bexams\b|\bMass\b|communion|mother church|\bstudent\b|\bclass\b|university life|universities including',re.I)
BUSINESS_RE=re.compile(r'hotel|hostal|hostel|\bsuites\b|\broyal\b|marriott|marriot|habitel|charleston|embassy suites|casa medina|sofitel|cabrera imperial|lugano imperial|crepes|restaurant|restaurante|\bcaf[eé]\b|coffee roasters|pasteler[ií]a|bookstore|librer[ií]a|nightclub|brewery|beer company|bike tours|salsa tour',re.I)

def view(text,start,end):
    left=max(text.rfind('\n\n',0,start)+2,0);right=text.find('\n\n',end)
    if right<0:right=len(text)
    # Sentence containing the mention plus a limited following sentence for
    # explicit institutional services; never the whole long travel guide.
    def cuts(fragment):
        result=[]
        for match in re.finditer(r'[.!?]\s+',fragment):
            prefix=fragment[:match.start()+1]
            word=re.search(r'([A-Za-z]+)\.$',prefix)
            if word and word.group(1).casefold() in {'no','st','cl','cra','av','dr','mr','mrs','ms','prof','col','tel','vs'}:continue
            result.append(match)
        return result
    boundaries=[m.end() for m in cuts(text[left:start])]
    s=left+(boundaries[-1] if boundaries else 0)
    following=next(iter(cuts(text[end:right])),None)
    e=end+following.end() if following else right
    next_sentence=text[e:min(right,e+240)]
    if re.match(r'\s*(?:This|The (?:museum|library|university|institution|church|hostel|hotel)|It |There )',next_sentence,re.I):e=min(right,e+240)
    if right-left<=1600 and start-left<120:
        # A short travel-guide entry contains its own hours and service/collection
        # description; address abbreviations and link line breaks are not prose ends.
        s=left;e=right
    s=max(s,start-650);e=min(max(e,end),end+650)
    before=text[s:start];after=text[end:e]
    return s,e,before,after,re.sub(r'\s+',' ',before+' [ENTITY] '+after)

def decide(m,text,geos):
    start,end=int(m['start_char']),int(m['end_char']);key=n.name_key(m['canonical_name']);rawkey=n.name_key(m['raw_mention'])
    s,e,before,after,evidence=view(text,start,end)
    canonical=m['canonical_name'];category=m['category']
    if category=='institution_organization':canonical=ALIAS.get(key,canonical)
    result={'decision':'uncertain','canonical_name':canonical,'category':category,'rule_id':'needs_context_review','reason':'Context has not yet supplied a decisive semantic role.','evidence':evidence,'evidence_start':s,'evidence_end':e,'confidence':'unresolved'}
    def set_(decision,rule,reason,category_=None,canonical_=None):
        result.update(decision=decision,rule_id=rule,reason=reason,confidence='context_supported')
        if category_:result['category']=category_
        if canonical_:result['canonical_name']=canonical_
        return result
    if key in PHYSICAL:
        return set_('exclude','physical_or_geopolitical_referent','The named referent is a physical facility, landscape, historical settlement/state or generic accommodation/market label, rather than an independent non-geographic institution in this occurrence.')
    if key=='central university' and re.search(r'first State school|precursor',evidence,re.I):return set_('retain','historical_institution_not_modern_alias','Keep the historical predecessor institution separate from the modern Central University and from its successor.','institution_organization','Central University (historical predecessor)')
    if key=='public library' and re.search(r'now the National Library',after,re.I):return set_('retain','explicit_historical_name_alias','The source explicitly identifies this older name as the institution now called the National Library.','institution_organization','Biblioteca Nacional de Colombia')
    if key=='congress of colombia':return set_('retain','named_legislative_body','The text identifies the legislative branch/body, not the Capitol building.','institution_organization')
    if key=='national symphony orchestra of colombia':return set_('retain','named_performing_ensemble','The source identifies a named performing ensemble, not a concert hall.','institution_organization')
    if key=='general santander police cadet school':return set_('retain','named_education_provider','The explicit named police training institution is the affected institution in this event, rather than an unnamed building.','institution_organization')
    if key=='el dorado':
        if any(a<=start and b>=end and (a,b)!=(start,end) for a,b,_ in geos):return set_('exclude','airport_name_substring','This El Dorado occurrence is embedded in a longer airport name; a nearby mention of the legend must not change its referent.')
        if re.search(r'myth|legend|golden',before[-75:]+after[:75],re.I):return set_('retain','named_cultural_legend','The context explicitly invokes the El Dorado legend rather than the airport.','cultural_reference')
        return result
    if key=='muisca confederation':return result
    if key in {'muysccubun','arabic'}:
        if key=='muysccubun' or re.search(r'phrases|speaking|language',before[-100:]+after[:100],re.I):return set_('retain','named_language','The words explicitly identify a language, not a people group.','language')
        return set_('exclude','adjectival_cuisine_fragment','Arabic modifies generic restaurants here; no separate people group, language use or named restaurant is expressed.')
    if key in {'el tiempo','el espectador','new york times','radio santa fe','bogota brilliance'}:return set_('retain','named_media_outlet','The source names a newspaper/media outlet; standardize the publisher/publication subtype under media_outlet.','media_outlet')
    if key in {'satena','easyfly','avianca'}:return set_('retain','named_airline','The source explicitly names an airline/company, rather than an airport or terminal.','institution_organization')
    if key=='easy taxi':return set_('retain','named_transport_service','The source names the taxi app/service, not a geographic feature.','transport_service')
    if key=='covid 19':return set_('retain','named_pandemic','The source explicitly names the COVID-19 pandemic; it is neither a product nor a geographic place.','named_disease_or_pandemic')
    if key=='islam':return set_('retain','named_religion','The source refers to Islam as a faith/religion, not an event or a people group.','religion')
    if key=='islamic':
        if re.search(r'\b(?:faith|religion)\b',after[:35],re.I):return set_('retain','explicit_religious_affiliation','Islamic explicitly qualifies faith/religion; normalize the religion reference.','religion','Islam')
        return set_('exclude','adjectival_unnamed_space','Islamic only modifies unnamed community spaces/centers here; it does not name a separate group or institution.')
    if key=='hot chocolate with cheese':return set_('retain','distinctive_named_food_preparation','Retain the explicitly described culturally distinctive food preparation under the course expanded food/culture scope; do not merge it automatically with chocolate completo.','food_drink')
    if key in {'colombian american','colombian french','colombian spanish'}:return set_('exclude','descriptive_center_adjective','This fragment describes a cultural center rather than naming a bicultural people group. The incomplete adjective is not promoted into an invented institution name.')
    if key=='colombians':return set_('retain','named_national_group','The plural noun explicitly refers to a national people group; it is not the country/place or a bare nationality adjective.','cultural_group')
    if key in {'bogotano','bogotanos'}:
        if rawkey=='bogotano' and re.search(r'(?:partly|comforting|a distinctly)\s*$',before,re.I):return set_('exclude','city_adjective_without_group','Bogotano modifies a rhythm/tradition rather than identifying a separate people-group mention.')
        if rawkey=='bogotano' and re.match(r'\s+(?:tradition|rhythm|cuisine|way|life|culture)',after,re.I):return set_('exclude','city_adjective_without_group','This is an adjective describing a practice, not an explicit named group.')
        return set_('retain','named_city_resident_group','The occurrence names the city resident identity/group, distinct from the geographic city. Singular/plural forms share one group identity.','cultural_group','Bogotanos')
    if key=='senor caido':return set_('retain','named_devotional_figure','The shrine is geographic, but the referenced devotional figure/title is a non-geographic cultural-religious reference.','religious_figure')
    if key in MARKETS:return set_('exclude','market_or_mall_facility','The occurrence refers to the named market/shopping facility as a destination or site. No distinct named operating organization is identified; its geographic reference remains in the place layer.')
    if INSTITUTION_RE.search(canonical) and not RELIGIOUS_RE.search(canonical) and re.search(r'\bfounded\b|new volumes|a dependence of|are the two largest public libraries|institutions that teach languages',evidence,re.I):
        return set_('retain','institution_foundation_structure_or_service','The text describes institutional establishment, collection provision, organizational affiliation or language teaching.','institution_organization')
    # An explicit report/organization or education-provider list establishes an
    # institutional role even when the place extractor also found the name.
    if re.search(r'report by|accredit|universities include|universities, most|top universities|known universities|excellent universities|educational institutions|cultural institutions|institutions like|libraries network|library network|administers|language schools|spanish schools|courses|language school|participate in|archdiocese|consecration|commercial airline',evidence,re.I):
        return set_('retain','explicit_institutional_role','The source explicitly identifies an education/cultural provider, governing/religious body, report author or service organization.','institution_organization')
    if key=='central university' and re.search(r'first State school|precursor',evidence,re.I):return set_('retain','historical_institution_not_modern_alias','Keep the historical predecessor institution separate from the modern Central University and from its successor.','institution_organization','Central University (historical predecessor)')
    if re.search(r'institutions that teach languages',evidence,re.I):return set_('retain','explicit_language_education_provider','The source explicitly lists this named institution as a language-teaching provider.','institution_organization')
    if key in {n.name_key(x) for x in ['Spanish World Institute','Whee Institute']}:
        return set_('retain','named_language_school','Read together with its Spanish-school heading and course description, this is a named education provider.','institution_organization')
    commercial=bool(BUSINESS_RE.search(canonical) or BUSINESS_RE.search(m['canonical_name']) or key in COMMERCIAL or n.name_key(canonical) in COMMERCIAL)
    if commercial:
        if re.search(r'near\s*$|in front of\s*$|outside\s*$|past\s*$',before,re.I) and not re.search(r'book|stay|room|order|coffee|beer|danc|shop|eat|dine|serv|meals|work\s+at',evidence,re.I):
            return set_('exclude','commercial_name_as_landmark_only','This occurrence uses the business only as a nearby physical landmark/security location, without referring to its service.')
        return set_('retain','named_commercial_provider','The named business is an accommodation, retail, food/drink, entertainment or tour provider in its source context, not an unnamed building.','institution_organization')
    if ROLE_RE.search(evidence) or EXTRA_ROLE_RE.search(evidence):return set_('retain','explicit_institutional_activity','The anchored sentence names an educational, cultural, research or religious institution through its activity, collection, services or community.','institution_organization')
    if INSTITUTION_RE.search(canonical) or RELIGIOUS_RE.search(canonical):
        if re.search(r'near|nearby|outside|past|surrounded|around|opposite|next to|located|architecture|architect|fa[cç]ade|building|headquarters|venue|sight|landmark|parks|places|visit|tour|on Calle|on Carrera|in Chapinero|in the Niza',evidence,re.I):
            return set_('exclude','physical_site_or_landmark_context','The available anchored wording uses the name as a physical site, landmark, architecture or venue list, without explicit institutional activity.')
        return set_('exclude','bare_venue_scope_policy','No institutional actor, collection, educational, religious or service role is expressed in this occurrence. Under the declared scope, a bare physical venue reference stays in the geographic layer.','institution_organization')
    return result

def run():
    source=n.ROOT/json.loads((n.BASE/'latest_run.json').read_text())['folder'];OUT.mkdir(parents=True,exist_ok=True)
    queue=n.read(source/'semantic_review_queue.csv');mentions=n.read(source/'reviewed_entity_mentions.csv');docs=n.read(source/'documents.csv')
    lookup={m['mention_id']:m for m in mentions};texts={d['doc_id']:(n.ROOT/d['input_text_path']).read_text(encoding='utf-8') for d in docs}
    for d in docs:assert n.sha(texts[d['doc_id']])==d['input_sha256']
    override_file=n.ROOT/'project_notes/name_entity_flag_overrides.json'
    overrides=json.loads(override_file.read_text(encoding='utf-8'))
    assert set(overrides)<={r['mention_id'] for r in queue},'An override does not match the frozen flagged mentions.'
    user_file=OUT/'user_review_decisions.csv'
    user_rows=n.read(user_file) if user_file.exists() else []
    user_decisions={x['mention_id']:x for x in user_rows if x.get('user_decision','').strip()}
    assert set(user_decisions)<={row['mention_id'] for row in queue},'A user decision has an unknown flagged mention ID.'
    geo=defaultdict(list)
    for m in n.read(n.ROOT/'outputs/gpt_required_place_extraction/run_14ab26a26baf4cbf/mentions.csv'):geo[m['doc_id']].append((int(m['start_char']),int(m['end_char']),m['raw_mention']))
    hashes={str((source/name).relative_to(n.ROOT)):n.sha((source/name).read_bytes()) for name in ['semantic_review_queue.csv','reviewed_entity_mentions.csv','documents.csv','summary.json','review_summary.json','entity_mentions.csv','scope_decisions.csv','document_status.csv','pending_documents.csv']}
    if (OUT/'source_snapshot.json').exists():
        previous=json.loads((OUT/'source_snapshot.json').read_text())
        assert all(hashes.get(path)==digest for path,digest in previous['source_hashes'].items()),'Frozen inputs changed; create a new review revision instead of overwriting this one.'
    n.save(OUT/'source_snapshot.json',{'source_folder':str(source.relative_to(n.ROOT)),'source_hashes':hashes,'input_text_hashes':{d['doc_id']:d['input_sha256'] for d in docs}})
    decisions=[]
    for row in queue:
        m=lookup[row['mention_id']];assert texts[m['doc_id']][int(m['start_char']):int(m['end_char'])]==m['raw_mention']
        result=decide(m,texts[m['doc_id']],geo[m['doc_id']])
        override=overrides.get(m['mention_id']);manual_evidence=''
        if override:
            a=int(m['start_char']);b=int(m['end_char']);window=texts[m['doc_id']][max(0,a-1500):min(len(texts[m['doc_id']]),b+1500)]
            assert override['evidence_quote'].casefold() in window.casefold(),(m['mention_id'],override['evidence_quote'])
            result.update({k:override[k] for k in ['decision','category','canonical_name','reason'] if k in override})
            result.update(rule_id='assistant_expanded_context_review',confidence='context_supported' if result['decision']!='uncertain' else 'unresolved')
            manual_evidence=override['evidence_quote']
        if m['mention_id'] in user_decisions:
            u=user_decisions[m['mention_id']];value=u['user_decision'].strip().casefold();assert value in {'retain','exclude','uncertain'},'Use retain, exclude or uncertain.'
            result.update(decision=value,rule_id='user_review_override',reason=u.get('review_notes','').strip() or 'Explicit user review decision.',confidence='user_supplied')
            if u.get('user_canonical_name','').strip():result['canonical_name']=u['user_canonical_name'].strip()
            if u.get('user_category','').strip():result['category']=u['user_category'].strip()
        decisions.append({'mention_id':m['mention_id'],'doc_id':m['doc_id'],'raw_mention':m['raw_mention'],'previous_canonical_name':m['canonical_name'],'previous_category':m['category'],'previous_flags':row['reason'],**result,'expanded_evidence_quote':manual_evidence})
    fields=list(decisions[0]);n.write(OUT/'context_decisions.csv',decisions,fields)
    n.write(OUT/'unresolved_mentions.csv',[r for r in decisions if r['decision']=='uncertain'],fields)
    n.save(OUT/'decision_progress.json',{'total_flagged':len(decisions),'decisions':dict(Counter(r['decision'] for r in decisions)),'unresolved_names':len({r['canonical_name'] for r in decisions if r['decision']=='uncertain'})})
    print(json.dumps(json.loads((OUT/'decision_progress.json').read_text())))

if __name__=='__main__':run()
