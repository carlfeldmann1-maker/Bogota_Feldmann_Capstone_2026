"""Apply auditable assistant place review, without inference or geocoding."""
import csv
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import html
import json
from pathlib import Path
import re
import shutil
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'outputs/required_place_extraction/run_1c2104c601763763'
PLAN = ROOT / 'project_notes/place_review_plan.json'
OUT = ROOT / 'outputs/place_normalization/review_v1'

def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def write(path, rows, fields=None):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields or list(rows[0]), extrasaction='ignore')
        w.writeheader(); w.writerows(rows)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def norm(s):
    s = ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))
    s = re.sub(r'\$|[“”"*]', '', s.casefold())
    s = re.sub(r'^the\s+', '', s.strip())
    return re.sub(r'\s+', ' ', s).strip()

def identity(name, kind):
    return 'G_' + digest((norm(name) + '|' + kind).encode())[:18]

def result(decision, name='', kind='', reason=''):
    return dict(decision=decision, canonical_entity_id=identity(name, kind) if name else '',
                canonical_name=name, feature_type=kind, review_reason=reason)

def accept(name, kind, reason):
    return result('approve', name, kind, reason)

def unresolved(reason):
    return result('uncertain', reason=reason)

def target(reason):
    return result('exclude_target', 'Bogotá / Colombia target', 'selected_city_or_country', reason)

def station_context(before, after):
    """Use local syntax, not the extractor's noisy entity label."""
    if re.match(r'^\s*(?:transmilenio\s+)?(?:station|stop|estacion)\b', after):
        return True
    fragment = re.split(r'[.!?;\n]', before)[-1]
    matches = list(re.finditer(r'\b(?:stations|station|stops|estaciones|estacion)\b', fragment))
    if not matches:
        return False
    tail = fragment[matches[-1].end():]
    if re.search(r'\b(?:along|corridors?|avenues?|roads?|streets?|situated|located|on|under|beneath)\b', tail):
        return False
    return len(tail) < 180

def kind_for(row, name):
    n = norm(name)
    countries={'india','spain','espana','venezuela','mexico','peru','argentina','france','united states','united kingdom','panama','ecuador','canada','china','brazil','brasil','lebanon','belgium','germany','chile','paraguay','suriname','new zealand','nueva zelanda','indonesia','syria','palestine','africa','el salvador','japan','austria','estados unidos','romania','russia','italy','cuba','trinidad-tobago','reino unido','poland','egypt','switzerland','australia','united arab emirates','bolivia','japon','england','south korea','algeria','maruecos','italia','denmark','netherlands','los paises bajos'}
    if n in countries:return 'continent' if n=='africa' else 'country_or_territory'
    if re.match(r'^(?:calle|carrera|avenida|autopista|transversal|diagonal|cra\.?|cl\.?|ak\.?)\b', n):
        return 'address' if re.search(r'(?:#|\bno\.?|\bn[º°]|\d\s*-\s*\d)', n) else 'road'
    if re.match(r'^(?:museo|museum)\b', n): return 'museum'
    if re.match(r'^(?:iglesia|basilica|catedral|santuario|parroquia)\b', n): return 'church'
    if re.match(r'^(?:biblioteca|library)\b', n): return 'library'
    if re.match(r'^(?:parque|park)\b', n): return 'park'
    if re.match(r'^(?:teatro|theater|theatre)\b', n): return 'theatre'
    if re.match(r'^(?:hotel|hostal|hostel)\b', n): return 'lodging'
    if re.match(r'^(?:universidad|university)\b', n): return 'university_site'
    if re.match(r'^(?:edificio|torre)\b', n): return 'building'
    if re.match(r'^(?:plaza|plazoleta)\b', n): return 'square'
    if re.match(r'^portal\b', n): return 'transport_station'
    # Avoid repeating incorrect model labels such as India=city or university=museum.
    return 'named_geographic_feature_type_pending'

def prepare():
    OUT.mkdir(parents=True, exist_ok=True)
    capture_user_edits()
    backup = OUT / 'original_review_files'
    backup.mkdir(exist_ok=True)
    for filename in ['place_register.csv', 'occurrence_overrides.csv', 'place_register.html']:
        if not (backup / filename).exists(): shutil.copy2(SOURCE / filename, backup / filename)
    rows = read(backup / 'place_register.csv')
    plan = json.loads(PLAN.read_text(encoding='utf-8'))
    assert len(rows) == plan['reviewed_inventory_rows'] == 2742
    expected = plan.get('input_register_sha256')
    actual = digest((backup / 'place_register.csv').read_bytes())
    if expected and expected != actual: raise ValueError('Curated row indices no longer match the reviewed register.')
    if not expected:
        plan['input_register_sha256'] = actual
        PLAN.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    aliases = {}
    for group in plan['alias_groups']:
        for i in group['indices']:
            key = norm(rows[i]['name_for_review'])
            val = (group['canonical_name'], group['feature_type'])
            if key in aliases and aliases[key] != val: raise ValueError(('Conflicting alias', key))
            aliases[key] = val
    return rows, plan, aliases

def capture_user_edits():
    for source,last,key,outfile in [('place_register.csv','reviewed_name_register.csv','name_key','user_name_overrides.csv'),('occurrence_overrides.csv','applied_occurrence_decisions.csv','mention_id','user_occurrence_overrides.csv')]:
        if not (OUT/last).exists():continue
        previous={r[key]:r for r in read(OUT/last)}
        saved={r[key]:r for r in read(OUT/outfile)} if (OUT/outfile).exists() else {}
        fields=['review_decision','canonical_entity_id','canonical_name','review_notes']+(['feature_type'] if key=='name_key' else [])
        for row in read(SOURCE/source):
            if row[key] not in previous or any(row.get(f,'')!=previous[row[key]].get(f,'') for f in fields):
                saved[row[key]]={key:row[key],**{f:row.get(f,'') for f in fields}}
        if saved:write(OUT/outfile,list(saved.values()))

def classify(row, i, text, start, end, plan, aliases):
    name = row['name_for_review']; n = norm(name)
    before = norm(text[max(0, start-230):start]); after = norm(text[end:end+170])
    local = before[-110:] + ' [' + n + '] ' + after[:100]
    station = station_context(before, after)
    def place(canonical, kind, reason): return accept(canonical, kind, reason)
    def has(pattern): return bool(re.search(pattern, local))
    if n in {'madrid','madird'}:
        # Source audit: CATAM relocation is the nearby Colombian municipality;
        # European flight routes and the Prado Museum identify the Spanish city.
        if re.search(r'cundinamarca|nearby town',after):
            return place('Madrid, Cundinamarca, Colombia','city','Explicit nearby municipality/Cundinamarca context distinguishes Madrid from Spain.')
        if has(r'prado|air europa|iberia|europe:|barcelona.*london|spain|espana'):
            return place('Madrid, Spain','city','European airline, Spain or Prado Museum context; includes source typo Madird.')
        return unresolved('Madrid requires Spain versus Cundinamarca identity review before geocoding.')
    if n in {'bogota','bogota dc','bogota d.c.','bogotas','colombia','colombias','santa fe de bogota'}:
        label = 'Colombia' if n.startswith('colombia') else 'Bogotá'
        return result('exclude_target', label, 'country' if label=='Colombia' else 'city', 'Selected study city/country; retained in audit, excluded from spatial targets.')
    if n in {'la nevera', 'fridge', 'athens of america', 'athens of south america', 'world book capital'}:
        return result('reject', reason='City epithet or awarded title; not a distinct named physical place.')
    if n in {'transmilenio','transmillenio','trasmilenio','sitp','sitp urbano','sitp transmilenio','transmicable','integrated public transport system','regiotram'}:
        return result('reject', reason='Transport network/service, not a uniquely located station; retain for separate semantic entity analysis.')
    if n=='gran colombia':return place('Gran Colombia','historical_state','Historical state, not modern Colombia.')
    if n=='new kingdom of granada':return place('New Kingdom of Granada','historical_territory','Colonial kingdom; distinct from viceroyalty and republic.')
    if n=='andres carne de res':
        if has(r'\bchia\b'):return place('Andrés Carne de Res Chía','restaurant','Explicit Chía locality distinguishes this venue from other Andrés outlets.')
        return unresolved('Andrés restaurant outlet/locality is not explicit; do not assume the Chía venue.')
    address=re.fullmatch(r'(?:av(?:enida)?\.?\s+)?(calle|carrera|cra\.?|cl\.?|cll\.?|cr\.?|ak\.?|transversal|diagonal)\s*(\d+[a-z]?)(?:\s+(sur))?\s*(?:#|no\.?|n[º°o]?\.?)?\s+(\d+\s*[a-z]?)\s*[- ]\s*(\d+[a-z]?)(.*)',n)
    if address:
        if '/' in address[6]:return unresolved('Address range or multiple street numbers; do not collapse entrances or sites without verification.')
        prefix='Carrera' if address[1] in {'carrera','cra','cra.','cr.','ak.'} else 'Calle' if address[1] in {'calle','cl','cl.','cll.'} else address[1].title()
        canonical=prefix+' '+address[2].upper()+(' Sur' if address[3] else '')+' # '+address[4].replace(' ','').upper()+'-'+address[5].upper()
        return place(canonical,'address','Normalized full address components; raw units, locality clues and source wording remain in the audit. Municipality/coordinates still require verification.')
    if n in {'city center','city centre','centro','capital district','downtown core','norte','financial district','zona financiera','calle 72 financial district','white church','bank of the republic','banco de la republica','terminal','tullave plus','boris','nacional','international','pacific','our lady of monserrate'}:
        return result('reject',reason='Generic/underspecified location, institution, person, card, adjective or devotional name; no distinct named physical feature in this span.')
    if n in {'cathedral','catedral','la catedral'}:
        if has(r'salt|sal|zipaquira|salt mine'):return place('Catedral de Sal de Zipaquirá','church','Cathedral shorthand resolved by explicit salt-mine/Zipaquirá context.')
        if has(r'bolivar|primada|candelaria|capitolio|narino|plaza mayor'):return place('Catedral Primada de Colombia','church','Cathedral shorthand anchored by the central Bogotá cathedral/square context.')
        return unresolved('Cathedral shorthand lacks enough context to choose Primada, Salt Cathedral or another church.')
    if n in {'alcaldia','alcaldia mayor'}:
        if has(r'bolivar|palace|palacio|buildings|surrounded|around it|symbolic|plaza'):
            return place('Palacio Liévano','government_building','Physical headquarters in the Plaza de Bolívar context; institution-only references excluded.')
        return result('reject',reason='Mayor administration as an institution, without an identified physical site.')
    if n=='terminal 1':
        if has(r'airport|international flights|terminals|el dorado'):return place('Terminal 1 Aeropuerto El Dorado','airport_terminal','Explicit airport terminal designation.')
        return unresolved('Terminal 1 requires airport/site identification.')
    if n=='our lady of hope':
        if has(r'settlement|city|name|1540|santafe'):return result('exclude_target','Bogotá','city','Historical whole-city name in the source.')
        return unresolved('Devotional name versus historical city name not explicit.')
    if n=='mayor shopping mall':return place('Centro Mayor','shopping_centre','English clipped name with explicit mall context.')
    if n in {'lola'}:return place('Lola nightclub, Bogotá','nightclub','Human-source nightclub listing and associated street-address context.')
    if n=='andean mountains':return place('Cordillera de los Andes','mountain_range','Explicit mountain-range noun; not the adjective in food or cultural descriptions.')
    if n=='ciudad de cali':
        if has(r'avenida|avenues|roads|corridor|transmilenio|along'):return place('Avenida Ciudad de Cali','road','Road/corridor context; not the city of Cali.')
        return unresolved('City-name component versus Bogotá road needs clearer context.')
    if n=='jimenez':
        if station:return place('Estación Avenida Jiménez (TransMilenio)','transport_station','Station syntax for shortened station name.')
        if has(r'avenida|avenue|roads|streets|corridor|along'):return place('Avenida Jiménez de Quesada','road','Avenue context for shortened name.')
        return unresolved('Jiménez person versus shortened avenue/station not resolved.')
    if n in {'santa fe','santafe'}:
        if has(r'football|soccer|clubs?|teams?|supporters?|millonarios|millionarios|professional league'):
            return result('reject', reason='Independiente Santa Fe football club, not a geographic site.')
        if has(r'shopping|malls?|unicentro|palatino|iserra|hacienda santa barbara'):
            return place('Centro Comercial Santafé', 'shopping_centre', 'Shopping-centre list/context distinguishes the mall from city and locality.')
        if has(r'neighborhood|barrio'):
            return place('Barrio Santa Fe', 'neighborhood', 'Explicit neighborhood context; distinct from Santa Fe locality.')
        if has(r'localities|localidad|district|la macarena|skyscrapers|museums|santafe:|santa fe etc'):
            return place('Localidad Santa Fe', 'administrative_area', 'Locality/district context; not the historical whole-city name.')
        if has(r'city|capital|named|called|name of|renam|1540|1550|1575|colonial|1810|1819|audiencia|viceroy|kingdom|1794|junta'):
            return result('exclude_target', 'Bogotá', 'city', 'Historical name of Bogotá in this occurrence.')
        return unresolved('Santa Fe can name the historical city, locality, neighborhood, mall or football club; insufficient local evidence.')
    if n == 'el dorado':
        if has(r'myth|legend|legendary|collections|golden city'):
            return result('reject', reason='Myth/legend, not the airport or an actual geographic site.')
        if re.search(r'(?:avenida|avenue|calle 26)\s*$', before) or re.match(r'\s*avenue', after):
            return place('Avenida El Dorado (Calle 26)', 'road', 'Explicit road context.')
        if station or has(r'portal'):
            if has(r'portal'): return place('Portal El Dorado (TransMilenio)','transport_station','Explicit portal context.')
            return unresolved('El Dorado station versus Portal El Dorado is not resolved; do not merge station and portal.')
        if has(r'airport|runways|aviation|flights|cargo|passengers|expand el dorado'):
            return place('Aeropuerto Internacional El Dorado','airport','Airport/aviation context.')
        return unresolved('El Dorado referent not determined by source context.')
    if n in {'caracas','la caracas'}:
        if has(r'venezuela|avior|port of spain|washington dc|south america:|airlines|flights'):
            return place('Caracas, Venezuela', 'city', 'Foreign city/destination context.')
        return place('Avenida Caracas','road','Bogotá road/commuting context; distinct from the Venezuelan city.')
    if n in {'museo nacional','national museum','museo nacional de colombia','colombian national museum','national museum of colombia'}:
        if station:
            return place('Estación Museo Nacional (TransMilenio)','transport_station','Station list or explicit station modifier; distinct from museum building.')
        return place('Museo Nacional de Colombia','museum','Museum name/context; no station-name syntax.')
    if n in {'monserrate','cerro monserrate','cerro de monserrate','monserrate mountain','montserrate - montserrate','montseratte','monserate mounting'}:
        if re.search(r'(?:sanctuary|basilica|church|santuario|iglesia)(?:\s+(?:of|de|del|the|el|our lady of))*\s*$', before):
            return place('Basílica Santuario del Señor Caído de Monserrate','church','Church/sanctuary head directly modifies the extracted name.')
        if re.search(r'(?:teleferico|funicular|cable car)(?:\s+(?:of|de|to|del))*\s*$', before):
            return unresolved('Monserrate transport facility needs station/line identity; not automatically the hill or basilica.')
        return place('Cerro de Monserrate','hill','Hill/visitor destination; explicit basilica names are kept separate.')
    if n in {'guadalupe','guadalupe hill','guadalupe hills'}:
        if re.search(r'(?:church|sanctuary|santuario|iglesia)(?:\s+(?:of|de|the))*\s*$', before):
            return place('Santuario de Guadalupe, Bogotá','church','Explicit sanctuary/church head; distinct from the hill.')
        return place('Cerro de Guadalupe','hill','Bogotá hill/landmark context.')
    if n in {'andes','los andes','andes mountains','cordillera de los andes'}:
        if re.search(r'(?:universidad(?: de)?|university(?: of)?)(?:\s+los)?\s*$', before) or has(r'los andes university'):
            return place('Universidad de los Andes campus Bogotá','university_campus','University name, not the mountain range.')
        return place('Cordillera de los Andes','mountain_range','Mountain-range name; university uses are handled separately.')
    # Numbered roads are not stations merely because the model labelled them as such.
    numbered = re.fullmatch(r'(?:la )?(?:calle|calles|cl\.?|cll\.?)\s*(\d+[a-z]?)(?:\s+(sur|south))?', n)
    if numbered:
        number, south = numbered.groups()
        road = 'Calle ' + number.upper() + (' Sur' if south else '')
        if station:
            if has(r'metro') and not has(r'transmilenio'):
                return unresolved('Possible Metro versus TransMilenio station; system identity not specified.')
            if number in {'26','45','57','63','72','76','85','100','127','146','161','187'}:
                return place('Estación '+road+' (TransMilenio)','transport_station','Station-list syntax explicitly identifies a station rather than a road.')
            return unresolved('Station-like use of numbered road needs identity verification; not assumed to be an actual station.')
        return place('Avenida El Dorado (Calle 26)' if number=='26' and not south else road,'road','Numbered road with no station-name syntax.')
    if n in {'las aguas','ricaurte','heroes','virrey','el virrey','avenida jimenez','avenida chile','flores'}:
        if n=='ricaurte' and re.search(r'antonio\s*$', before):
            return result('reject',reason='Person Antonio Ricaurte, not the station or neighborhood.')
        if station: return place('Estación '+{'heroes':'Héroes','virrey':'Virrey','el virrey':'Virrey','avenida jimenez':'Avenida Jiménez','avenida chile':'Avenida Chile','las aguas':'Las Aguas','ricaurte':'Ricaurte','flores':'Flores'}[n]+' (TransMilenio)','transport_station','Explicit station-name syntax.')
        if n=='heroes':
            if has(r'monument|monumento'): return place('Monumento a Los Héroes','monument','Explicit monument context, distinct from station.')
            return unresolved('Héroes station, former monument or surrounding sector cannot be separated from this context.')
        if n=='las aguas':
            if re.search(r'(?:iglesia|church)(?: de| of)?\s*$',before): return place('Iglesia de Las Aguas','church','Explicit church head.')
            if has(r'neighborhood|barrio|area|sector'): return place('Barrio Las Aguas','neighborhood','Explicit neighborhood/area context.')
            return unresolved('Las Aguas station, church or neighborhood lacks a clear contextual head.')
        if n=='ricaurte':
            if has(r'neighborhood|barrio|area|sector'): return place('Barrio Ricaurte','neighborhood','Neighborhood/area context.')
            return unresolved('Ricaurte station versus neighborhood unresolved.')
        if n in {'virrey','el virrey'}:
            if has(r'park|parque|green|walking|walks|run|jog'): return place('Parque El Virrey','park','Park/recreation context.')
            return unresolved('Virrey park, station or sector needs a clearer referent.')
        if n in {'avenida jimenez','avenida chile'}:
            canonical = 'Avenida Jiménez de Quesada' if n=='avenida jimenez' else 'Avenida Chile'
            return place(canonical,'road','Explicit avenue name without station-name syntax.')
        return unresolved('Flores can name a station or neighborhood; insufficient contextual evidence.')
    if n=='lourdes':
        if re.search(r'(?:basilica|church|iglesia)(?:\s+(?:of|de|the|our lady))*\s*$',before):
            return place('Basílica de Nuestra Señora de Lourdes','church','Church/basilica directly modifies the name.')
        if re.search(r'(?:plaza|square|plazoleta)(?:\s+(?:of|de))*\s*$',before):
            return place('Plaza de Lourdes','square','Explicit square head.')
        return unresolved('Lourdes used for the church/plaza/surrounding sector together; cannot assign a single feature from wording.')
    if n in {'paloquemao','el retiro','galerias','santa ana','santa barbara','tunal','el tunal','salitre','sabana','el salitre'}:
        if n=='paloquemao':
            if has(r'market|mercado|produce|fruit|food shopping'): return place('Mercado de Paloquemao','market','Explicit market/produce context.')
            if has(r'neighborhood|barrio|industrial|sector'): return place('Barrio Paloquemao','neighborhood','Explicit neighborhood context.')
            return unresolved('Paloquemao market versus neighborhood not specified.')
        if n=='sabana':
            if has(r'station|estacion'): return place('Estación de La Sabana','railway_station','Explicit station context.')
            if has(r'plateau|savanna|bogota|plain'): return place('Sabana de Bogotá','plateau','Bogotá savanna/plateau context.')
            return unresolved('Sabana reference too broad to assign a single feature.')
        if n in {'tunal','el tunal'}:
            if has(r'portal|station'): return place('Portal Tunal (TransMilenio)','transport_station','Portal/station context.')
            if has(r'librar|biblioteca|biblored|suely vargas'): return place('Biblioteca El Tunal','library','Library/architectural context.')
            if has(r'park|parque|green'): return place('Parque El Tunal','park','Park context.')
            return unresolved('Tunal park, library, portal or neighborhood needs explicit identity.')
        if n in {'salitre','el salitre'}:
            if has(r'terminal'): return place('Terminal Salitre','bus_terminal','Explicit bus-terminal context.')
            if has(r'wetland|humedal'): return place('Humedal El Salitre','wetland','Explicit wetland context.')
            if n=='el salitre' and not has(r'sports|deport|magico|mall|plaza'): return place('El Salitre','neighborhood_area','Named Salitre neighborhood/area.')
            return unresolved('Salitre covers several neighborhoods, sports sites, terminal and wetland; no forced equivalence.')
        if has(r'malls?|shopping|centro comercial|unicentro|palatino|iserra'):
            canonical={'el retiro':'Centro Comercial El Retiro','galerias':'Centro Comercial Galerías','santa ana':'Centro Comercial Santa Ana','santa barbara':'Centro Comercial Hacienda Santa Bárbara'}[n]
            return place(canonical,'shopping_centre','Explicit shopping-centre context distinguishes mall from neighborhood.')
        return place({'el retiro':'El Retiro','galerias':'Galerías','santa ana':'Santa Ana','santa barbara':'Santa Bárbara'}[n],'neighborhood_area','Residential/neighborhood name; mall uses separated by context.')
    if n in {'simon bolivar','bolivar','boyaca','santander','botero','bacata','chibcha bacata','muyquyta','taj mahal','guatavita','granada','new granada','nueva granada'}:
        if n=='taj mahal':
            if has(r'reproduction|replica|jaime duque'): return place('Réplica del Taj Mahal, Parque Jaime Duque','replica_landmark','Explicit replica inside the park, not the Indian monument or restaurant.')
            return unresolved('Taj Mahal restaurant claim needs local identity verification; not merged with monument/replica.')
        if n=='botero':
            if has(r'museum|museo') and re.search(r'(?:museo|museum)(?:\s+(?:of|de))*\s*$',before): return place('Museo Botero','museum','Museum name/head.')
            return result('reject',reason='Artist name rather than a named physical museum/site in this span.')
        if n in {'bolivar','simon bolivar'}:
            if re.search(r'plaza(?:\s+de)?\s*$',before): return place('Plaza de Bolívar','square','Extracted component of the square name.')
            if re.search(r'(?:parks?(?: like| such as| including)?|parque)\s*[^.;]*$',before[-100:]) or has(r'exercis|picnic|parks like|visiting parks'):
                return place('Parque Simón Bolívar','park','Explicit park-list/recreation context; person uses kept separate.')
            if has(r'highway|autopista'): return place('Autopista Simón Bolívar','road','Explicit highway context from reviewed narrative.')
            return result('reject',reason='Person/statue subject rather than identified geographic feature; no park/square/road head.')
        if n in {'bacata','chibcha bacata','muyquyta'}:
            if has(r'name of the muisca cacique|cacique who governed'): return result('reject',reason='Source presents this occurrence as a person name, not a settlement.')
            return place('Bacatá / Muyquytá (historical settlement)','historical_settlement','Historical settlement reference; not automatically merged with modern Bogotá.')
        if n=='guatavita':
            if re.search(r'(?:lake|lagoon|laguna)(?:\s+(?:de|of|del))*\s*$',before): return place('Laguna de Guatavita','lake','Lake head, distinct from municipality.')
            return place('Guatavita','municipality','Town/destination name; explicit lake heads handled separately.')
        if n=='boyaca':
            if re.search(r'battle of\s*$',before): return result('reject',reason='Component of historical battle name, not a separately identified place mention.')
            if has(r'avenue|avenida|corridor|roads like|along'): return place('Avenida Boyacá','road','Road context.')
            return place('Departamento de Boyacá','administrative_area','Regional department context.')
        if n=='santander':
            if re.search(r'(?:park|parque)\s*$',before): return place('Parque Santander','park','Park name component.')
            if re.search(r'(?:francisco|general|de paula)\s*$',before): return result('reject',reason='Person name.')
            return place('Departamento de Santander','administrative_area','Department context, not person or park.')
        if n=='granada':return place('Granada, Spain','city','Spanish birthplace/history context; distinct from colonial New Granada.')
        if re.search(r'viceroyalty(?: of)?\s*$',before):return place('Viceroyalty of New Granada','historical_territory','Explicit colonial viceroyalty head.')
        if re.search(r'(?:new )?kingdom(?: of)?\s*$',before):return place('New Kingdom of Granada','historical_territory','Explicit kingdom head, distinct from republic/viceroyalty.')
        if has(r'republic|1830|1831'):return place('Republic of New Granada','historical_territory','Post-independence republic context.')
        return unresolved('New Granada kingdom, viceroyalty or republic not distinguished by wording.')
    if i in plan['branch_ambiguous_indices']:
        return unresolved('Named chain or multi-outlet venue: branch/address is required before a unique spatial identity can be assigned.')
    if i in plan['reject_non_geographic_indices']:
        return result('reject',reason='Reviewed as an organization, person, work, activity, generic descriptor or incomplete non-place fragment; source retained for semantic work.')
    if n in aliases:
        canonical, kind = aliases[n]
        return place(canonical,kind,'Explicit curated spelling/translation alias; related but distinct sites are not merged.')
    if i in plan['approved_indices']:
        road = re.fullmatch(r'(?:la )?(calle|calles|carrera|carreras|cra\.?|cr\.?|cl\.?|cll\.?|avenida|av\.?|ave\.?|transversal|diagonal)\s*(\d+\s*[a-z]?)(?:\s+(sur|south))?',n)
        if road:
            prefix={'calles':'Calle','calle':'Calle','cl':'Calle','cl.':'Calle','cll.':'Calle','carreras':'Carrera','carrera':'Carrera','cra':'Carrera','cra.':'Carrera','cr.':'Carrera','avenida':'Avenida','av.':'Avenida','ave.':'Avenida','transversal':'Transversal','diagonal':'Diagonal'}[road[1]]
            return place(prefix+' '+road[2].replace(' ','').upper()+(' Sur' if road[3] else ''),'road','Normalized an explicit numbered road; suffix letters and Sur are preserved.')
        eng=re.fullmatch(r'(\d+)(?:st|nd|rd|th)\s+(street|st|rd|road)(?:\s+(south))?',n)
        if eng:
            return place(('Calle ' if eng[2] in {'street','st'} else 'Carrera ')+eng[1]+(' Sur' if eng[3] else ''),'road','English street/grid-road translation from source nomenclature; distinct from avenues.')
        words={'carrera novena':'Carrera 9','av. carrera novena':'Carrera 9','avenida carrera 9':'Carrera 9','carrera once':'Carrera 11','carrera decima':'Carrera 10','carrera eight':'Carrera 8'}
        if n in words:return place(words[n],'road','Explicit Spanish/English numeral alias in source street nomenclature.')
        return place(name,kind_for(row,name),'Named geographic site/address identified in the narrative inventory; coordinates and existence/date verification remain separate.')
    if i in plan['uncertain_indices']:
        return unresolved('Identity, multi-site institution, compound span or geographic referent needs verification; no guessed canonical assignment.')
    return result('reject',reason='Generic/unnamed feature, food, direction, contact detail, address fragment, demonym or other non-place detection in the reviewed inventory.')

def _run():
    rows,plan,aliases=prepare()
    by_key={r['name_key']:(i,r) for i,r in enumerate(rows)}
    docs=read(SOURCE/'documents.csv');texts={}
    for d in docs:
        text=(ROOT/d['input_text_path']).read_text(encoding='utf-8')
        assert digest(text.encode())==d['input_sha256'];texts[d['doc_id']]=text
    original=read(SOURCE/'place_mentions.csv'); reviewed=[]
    for m in original:
        i,row=by_key[m['name_key']];start,end=int(m['start_char']),int(m['end_char'])
        assert texts[m['doc_id']][start:end]==m['raw_mention']
        judgment=classify(row,i,texts[m['doc_id']],start,end,plan,aliases)
        reviewed.append({**m,**judgment,'review_basis':'assistant_inventory_and_context_rules',
                         'origin':'model','parent_mention_id':'','replacement_mention_ids':''})
    split_compound_spans(reviewed,by_key,texts)
    # Carry forward the confident pilot annotations, without losing uncertain cases.
    ref=read(SOURCE/'pilot_reference_crosswalk.csv'); additions=[]
    for r in ref:
        if r['corrected_kind']!='place_candidate' or r['exclude_city_country']=='True': continue
        text=texts[r['doc_id']];start,end=int(r['start_char']),int(r['end_char'])
        assert digest(text.encode())==r['analysis_text_sha256'] and text[start:end]==r['raw_mention']
        if r['uncertain']=='True':
            for m in reviewed:
                if m['doc_id']==r['doc_id'] and int(m['start_char'])<end and int(m['end_char'])>start:
                    m.update(unresolved('Earlier assistant pilot review explicitly marked this referent uncertain.'),review_basis='pilot_uncertainty')
            continue
        matching=[m for m in reviewed if m['mention_id']==r['model_mention_id']]
        canonical=reference_identity(r['canonical_name'],aliases)
        kind=canonical[1] or kind_for({},canonical[0])
        # Resolve the reference's canonical name through the same curated vocabulary.
        decision=accept(canonical[0],canonical[1] or kind,'Confident exact-source pilot reference annotation carried forward.')
        if matching:
            matching[0].update(decision,review_basis='assistant_pilot_reference')
        else:
            identifier='A_'+digest((r['doc_id']+'|'+str(start)+'|'+str(end)).encode())[:24]
            overlaps=[m for m in reviewed if m['doc_id']==r['doc_id'] and int(m['start_char'])<end and int(m['end_char'])>start]
            for m in overlaps:
                m.update(result('replace',reason='Superseded by the longer reviewed pilot span.'),replacement_mention_ids=identifier)
            context_start=max(0,start-140)
            additions.append({'mention_id':identifier,'doc_id':r['doc_id'],'analysis_text_sha256':r['analysis_text_sha256'],
                'raw_mention':r['raw_mention'],'name_key':'','name_for_review':r['raw_mention'],'label':r['corrected_label'],'score':'',
                'start_char':start,'end_char':end,'exclude_city_country':False,'source_context':text[context_start:end+140],
                'context_start_char':context_start,'input_text_path':next(d['input_text_path'] for d in docs if d['doc_id']==r['doc_id']),
                **decision,'review_basis':'assistant_pilot_reference','origin':'pilot_addition',
                'parent_mention_id':';'.join(m['mention_id'] for m in overlaps),'replacement_mention_ids':''})
    reviewed.extend(additions)
    apply_existing_decisions(reviewed,rows)
    preferred={identity(name,kind):name for name,kind in aliases.values()}
    variants=defaultdict(Counter)
    manual_names=defaultdict(set)
    for m in reviewed:
        if m['decision']=='approve':
            variants[m['canonical_entity_id']][m['canonical_name']]+=1
            if m['review_basis'].startswith('preserved_'):manual_names[m['canonical_entity_id']].add(m['canonical_name'])
    for key,names in manual_names.items():
        if len(names)!=1:raise ValueError('Conflicting manual canonical names for '+key)
        preferred[key]=next(iter(names))
    for m in reviewed:
        if m['decision']=='approve':m['canonical_name']=preferred.get(m['canonical_entity_id'],variants[m['canonical_entity_id']].most_common(1)[0][0])
    export(reviewed,rows,docs,plan)
    return reviewed

def split_compound_spans(reviewed,by_key,texts):
    specs={
      1194:[('Gran Estación','Centro Comercial Gran Estación','shopping_centre'),('Portal de la 80','Portal 80 (TransMilenio)','transport_station'),('Titán Plaza','Centro Comercial Titán Plaza','shopping_centre'),('Calima','Centro Comercial Calima','shopping_centre')],
      1230:[('National Museum of Natural History','',''),('Kid Museum','Museo de los Niños','museum')],
      1297:[('International Gold Museum of Colombia','Museo del Oro','museum'),('National Military Museum','Museo Militar','museum')],
      1402:[('Centro Mayor','Centro Mayor','shopping_centre'),('Santafé','Centro Comercial Santafé','shopping_centre')],
      1461:[('Teusaquillo','Teusaquillo','named_geographic_feature_type_pending'),('Ciudad Salitre','Ciudad Salitre','named_geographic_feature_type_pending')],
      1478:[('Teusaquillo','Teusaquillo','named_geographic_feature_type_pending'),('Salitre','','')],
      1480:[('Bogota','Bogotá','city'),('Teusaquillo','Teusaquillo','named_geographic_feature_type_pending')],
      1628:[('Normandía','Normandía','neighborhood_area'),('Quiroga','Barrio Quiroga','neighborhood')],
      1640:[('T','Zona T','neighborhood_area'),('G','Zona G','neighborhood_area')],
      1726:[('Atlantis Plaza','Centro Comercial Atlantis Plaza','shopping_centre'),('Unicentro','Unicentro','named_geographic_feature_type_pending'),('Hayuelos','Hayuelos','named_geographic_feature_type_pending')],
      1866:[('14th Rd','Avenida Caracas','road'),('Avenida Circunvalar','Avenida Circunvalar','road'),('1st Rd','Avenida Circunvalar','road')],
      1986:[('San Diego','',''),('Cerro de Monserrate','Cerro de Monserrate','hill')],
      2100:[('Catedral Primada','Catedral Primada de Colombia','church'),('Museum of Colonial Art','Museo Colonial','museum')],
      2340:[('norte','Autopista Norte','road'),('sur','Autopista Sur','road')],
      2398:[('Gold','Museo del Oro','museum'),('Emerald','Museo de la Esmeralda','museum')],
      2399:[('Chapinero','Chapinero','neighborhood_area'),('Zona T','Zona T','neighborhood_area')],
      2733:[('Autopista Norte','Autopista Norte','road'),('Avenida Caracas','Avenida Caracas','road')]
    }
    children=[]
    for parent in reviewed:
        i=by_key[parent['name_key']][0]
        if i not in specs:continue
        ids=[]
        for literal,name,kind in specs[i]:
            matches=list(re.finditer(re.escape(literal),parent['raw_mention'],re.I))
            assert len(matches)==1,(i,literal,parent['raw_mention'])
            match=matches[0];start=int(parent['start_char'])+match.start();end=int(parent['start_char'])+match.end()
            identifier='S_'+digest((parent['mention_id']+'|'+str(start)+'|'+str(end)).encode())[:24];ids.append(identifier)
            decision=accept(name,kind,'Separated an explicit named component of a fused multi-place model span.') if name else unresolved('Compound span separated, but this component still needs a precise site identity.')
            if i==1480 and literal=='Bogota':decision=result('exclude_target','Bogotá','city','Selected city component of compound span.')
            children.append({**parent,**decision,'mention_id':identifier,'raw_mention':texts[parent['doc_id']][start:end],
                'name_for_review':literal,'name_key':'','start_char':start,'end_char':end,'origin':'split_component',
                'parent_mention_id':parent['mention_id'],'replacement_mention_ids':'','review_basis':'assistant_compound_span_review'})
        parent.update(result('replace',reason='Fused extraction contains several different named places; replaced by individual exact-source components.'),replacement_mention_ids=';'.join(ids))
    reviewed.extend(children)

def reference_identity(name,aliases):
    # The reference's referent takes priority over surface spelling: otherwise
    # Museo Nacional station and museum, or Calle 72 street/station, collapse.
    mapping={
      'Calle 72 (street)':('Calle 72','road'),
      'Calle 80 (street)':('Calle 80','road'),
      'Calle 72 (transit station)':('Estación Calle 72 (TransMilenio)','transport_station'),
      'Museo Nacional (transit station)':('Estación Museo Nacional (TransMilenio)','transport_station'),
      'Héroes (transit station)':('Estación Héroes (TransMilenio)','transport_station'),
      'Las Aguas (transit station)':('Estación Las Aguas (TransMilenio)','transport_station'),
      'Portal Norte (transit station)':('Portal Norte (TransMilenio)','transport_station'),
      'Carrera Séptima / Carrera 7':('Carrera Séptima','road'),
      'Chicó (source spelling Chico)':('Chicó','neighborhood_area'),
      'Monserrate hill':('Cerro de Monserrate','hill'),
      'Guadalupe hill':('Cerro de Guadalupe','hill'),
      'National Museum (Bogotá)':('Museo Nacional de Colombia','museum'),
      'Gold Museum / Museo del Oro':('Museo del Oro','museum'),
      'Metropolitan Cathedral Basilica of Bogotá':('Catedral Primada de Colombia','church'),
      'Sanctuary of the Fallen Lord of Monserrate':('Basílica Santuario del Señor Caído de Monserrate','church'),
      'Estadio Nemesio Camacho El Campín':('Estadio El Campín','stadium'),
      'Simón Bolívar highway':('Autopista Simón Bolívar','road'),
      'Bogotá savanna':('Sabana de Bogotá','plateau'),
      'Northern Andes Mountains':('Northern Andes Mountains','mountain_range'),
      'Bacatá (historical place)':('Bacatá / Muyquytá (historical settlement)','historical_settlement'),
      'Gran Colombia (historical state)':('Gran Colombia','historical_state'),
      'New Granada (post-1830 republic)':('Republic of New Granada','historical_territory'),
      'Viceroyalty of New Granada (historical territory)':('Viceroyalty of New Granada','historical_territory'),
      'Santa Fé (Spanish birthplace reference)':('Santa Fe, Granada, Spain','city'),
      'Santa Fé de Bacatá (historical city name)':('Bogotá','city')
    }
    return mapping.get(name,aliases.get(norm(name),(name,'')))

def apply_existing_decisions(reviewed, rows):
    # Preserve actual user edits from the pre-review backup and explicit overrides.
    previous={r['name_key']:r for r in rows}
    overrides={r['mention_id']:r for r in read(OUT/'original_review_files/occurrence_overrides.csv') if r.get('review_decision')}
    user_names={r['name_key']:r for r in read(OUT/'user_name_overrides.csv')} if (OUT/'user_name_overrides.csv').exists() else {}
    user_mentions={r['mention_id']:r for r in read(OUT/'user_occurrence_overrides.csv')} if (OUT/'user_occurrence_overrides.csv').exists() else {}
    resolutions={r['mention_id']:r for r in read(OUT/'manual_resolutions.csv') if r.get('review_decision','').strip()} if (OUT/'manual_resolutions.csv').exists() else {}
    valid_ids={m['mention_id'] for m in reviewed}
    unknown=(set(resolutions)|set(user_mentions)|set(overrides))-valid_ids
    if unknown:raise ValueError('Manual decisions reference unknown mention IDs: '+','.join(sorted(unknown)))
    for m in reviewed:
        old=previous.get(m['name_key'],{})
        if old.get('review_decision') in {'approve','reject','uncertain'}:
            if old['review_decision'] in {'approve','reject','uncertain'}:
                m.update(decision=old['review_decision'],canonical_entity_id=old.get('canonical_entity_id',''),
                    canonical_name=old.get('canonical_name',''),feature_type=old.get('feature_type',''),
                    review_reason=old.get('review_notes',''),review_basis='preserved_existing_register_decision')
        if m['mention_id'] in overrides:
            old=overrides[m['mention_id']]
            m.update(decision=old['review_decision'],canonical_entity_id=old.get('canonical_entity_id',''),
                canonical_name=old.get('canonical_name',''),review_reason=old.get('review_notes',''),review_basis='preserved_existing_occurrence_override')
        user=resolutions.get(m['mention_id'],user_mentions.get(m['mention_id'],user_names.get(m['name_key'])))
        if user:
            decision=user['review_decision']
            if decision in {'needs_context_split','pending',''}:decision='uncertain'
            if decision not in {'approve','reject','uncertain','exclude_target'}:raise ValueError('Unknown manual review decision: '+decision)
            m.update(decision=decision,canonical_entity_id=user.get('canonical_entity_id',''),canonical_name=user.get('canonical_name',''),
                feature_type=user.get('feature_type',m['feature_type']),review_reason=user.get('review_notes',''),review_basis='preserved_user_edit_after_assistant_review')
    known=defaultdict(dict)
    for m in reviewed:
        if m['decision']=='approve' and m['canonical_entity_id']:known[norm(m['canonical_name'])][m['canonical_entity_id']]=m['feature_type']
    for m in reviewed:
        if m['decision']=='approve' and not m['canonical_entity_id']:
            if not m['canonical_name']:raise ValueError('Manual approve needs a canonical_name: '+m['mention_id'])
            options=known.get(norm(m['canonical_name']),{})
            if len(options)==1:
                identifier=next(iter(options));m.update(canonical_entity_id=identifier,feature_type=options[identifier])
            else:
                m['feature_type']=m['feature_type'] or 'geographic_feature'
                m['canonical_entity_id']=identity(m['canonical_name'],m['feature_type'])

def export(reviewed,rows,docs,plan):
    write(OUT/'reviewed_mentions.csv',reviewed)
    accepted=[m for m in reviewed if m['decision']=='approve']; pending=[m for m in reviewed if m['decision']=='uncertain']
    write(OUT/'unresolved_mentions.csv',pending,list(reviewed[0]))
    resolution_path=OUT/'manual_resolutions.csv'
    resolutions=read(resolution_path) if resolution_path.exists() else []
    existing_ids={r['mention_id'] for r in resolutions}
    for m in pending:
        if m['mention_id'] not in existing_ids:
            resolutions.append({'mention_id':m['mention_id'],'doc_id':m['doc_id'],'raw_mention':m['raw_mention'],
                'source_context':m['source_context'],'unresolved_reason':m['review_reason'],
                'review_decision':'','canonical_entity_id':'','canonical_name':'','feature_type':'','review_notes':''})
    if resolutions:write(resolution_path,resolutions)
    groups=defaultdict(list)
    for m in accepted: groups[m['canonical_entity_id']].append(m)
    corpus={d['doc_id']:d['corpus'] for d in docs}
    canonical=[]
    for key,ms in sorted(groups.items(),key=lambda x:(-len(x[1]),x[0])):
        names={m['canonical_name'] for m in ms};assert len(names)==1
        canonical.append({'canonical_entity_id':key,'canonical_name':ms[0]['canonical_name'],'feature_type':ms[0]['feature_type'],
            'mentions':len(ms),'documents':len({m['doc_id'] for m in ms}),
            'human_mentions':sum(corpus[m['doc_id']]=='human' for m in ms),'llm_mentions':sum(corpus[m['doc_id']]=='llm' for m in ms),
            'spellings':json.dumps(dict(Counter(m['raw_mention'] for m in ms)),ensure_ascii=False),
            'geocoding_status':'not_geocoded_boundary_unchecked',
            'example_contexts':json.dumps([m['source_context'] for m in ms[:3]],ensure_ascii=False)})
    write(OUT/'canonical_places.csv',canonical)
    per_doc=Counter((m['doc_id'],m['canonical_entity_id'],m['canonical_name']) for m in accepted)
    write(OUT/'canonical_counts_per_document.csv',[dict(doc_id=d,canonical_entity_id=k,canonical_name=n,mention_count=v) for (d,k,n),v in sorted(per_doc.items())])
    coverage=read(SOURCE/'kde_group_coverage.csv');membership={i:g['group_id'] for g in coverage for i in g['doc_ids'].split(';')}
    weights=Counter((membership[m['doc_id']],m['canonical_entity_id'],m['canonical_name']) for m in accepted)
    write(OUT/'canonical_counts_per_kde_group.csv',[dict(group_id=g,canonical_entity_id=k,canonical_name=n,mention_count=v,status='named_place_counts_not_final_kde_weights') for (g,k,n),v in sorted(weights.items())])
    by_name=defaultdict(list)
    for m in reviewed:
        if m['name_key']:by_name[m['name_key']].append(m)
    updated=[]
    for r in rows:
        ms=by_name[r['name_key']];decisions=Counter(m['decision'] for m in ms)
        identities={m['canonical_entity_id']:(m['canonical_name'],m['feature_type']) for m in ms if m['decision']=='approve'}
        all_targets=decisions.get('exclude_target',0)==len(ms)
        if all_targets:status='exclude_target'
        elif len(identities)>1 or len(decisions)>1:status='needs_context_split'
        else:status=next(iter(decisions))
        single=next(iter(identities)) if len(identities)==1 and len(decisions)==1 else ''
        notes='; '.join(dict.fromkeys(m['review_reason'] for m in ms))
        updated.append({**r,'review_decision':status,'canonical_entity_id':single,
            'canonical_name':identities[single][0] if single else '', 'feature_type':identities[single][1] if single else '',
            'review_notes':notes,'needs_context_split':status=='needs_context_split'})
    write(OUT/'reviewed_name_register.csv',updated)
    split_keys={r['name_key'] for r in updated if r['review_decision']=='needs_context_split'}
    split_rows=[m for m in reviewed if m['name_key'] in split_keys]
    write(OUT/'ambiguous_name_decisions.csv',split_rows,list(reviewed[0]))
    # The source's editable review columns now reflect the completed assistant pass.
    write(SOURCE/'place_register.csv',updated)
    overrides=[dict(mention_id=m['mention_id'],canonical_entity_id=m['canonical_entity_id'],canonical_name=m['canonical_name'],
                    review_decision=m['decision'],review_notes=m['review_reason']) for m in reviewed if m['origin']=='model']
    write(OUT/'applied_occurrence_decisions.csv',overrides)
    write(SOURCE/'occurrence_overrides.csv',overrides)
    summary={'reviewed_at':datetime.now().astimezone().isoformat(),'status':'assistant_review_complete_with_explicit_unresolved_cases',
        'input_model_mentions':21182,'input_spelling_rows':len(rows),'reviewed_occurrences':len(reviewed),
        'decisions':dict(Counter(m['decision'] for m in reviewed)),'canonical_places':len(canonical),
        'pilot_additions':sum(m['origin']=='pilot_addition' for m in reviewed),'split_components':sum(m['origin']=='split_component' for m in reviewed),'unresolved_spellings':len({m['name_key'] or m['raw_mention'] for m in pending}),
        'merged_canonical_groups':sum(len(json.loads(c['spellings']))>1 for c in canonical),
        'name_register_decisions':dict(Counter(r['review_decision'] for r in updated)),
        'api_requests':0,'geocoding_performed':False,'coordinates_or_city_boundary_validated':False,
        'review_method':'Assistant-curated full spelling inventory plus explicit context rules and carried-forward pilot annotations; not an independent manual reading of every occurrence.',
        'code_sha256':digest(Path(__file__).read_bytes()),
        'plan_sha256':digest(PLAN.read_bytes()),'raw_mentions_sha256':digest((SOURCE/'place_mentions.csv').read_bytes()),
        'limitations':['Assistant inventory/context review is not an independent held-out accuracy evaluation.',
            'Unresolved chains, vague areas and unverified named venues have no guessed physical identity.',
            'Foreign and historical named places remain in geographic counts until later coordinate/boundary filtering.',
            'Only known pilot omissions are repaired; missed-mention completeness is not established.']}
    (OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    make_report(canonical,pending,updated,summary,split_rows)
    (SOURCE/'place_register.html').write_text('<!doctype html><html lang="en"><meta charset="utf-8"><title>Place review completed</title><style>body{font:18px system-ui;background:white;color:#172b3a;padding:32px;line-height:1.6}</style><h1>Place review completed</h1><p>The reviewed register now combines aliases, rejects false detections and distinguishes contextual referents.</p><p><a href="../../place_normalization/review_v1/reviewed_places.html">Open the reviewed place register</a></p><p>The original model counts are preserved separately. Coordinate and boundary validation remain pending.</p></html>',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))

def make_report(canonical,pending,register,summary,split_rows):
    esc=lambda x:html.escape(str(x),quote=True)
    css=':root{color-scheme:light}body{background:white;color:#172b3a;font:16px system-ui;margin:24px}table{border-collapse:collapse;width:100%;table-layout:fixed}th,td{padding:10px;border:1px solid #ccd8e0;text-align:left;vertical-align:top;overflow-wrap:anywhere;line-height:1.45}th{background:#e1edf4}tr:nth-child(even){background:#f5f8fa}input,select{font:inherit;padding:8px;margin:8px}th:first-child{width:24%}'
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><title>Reviewed place names</title><style>'+css+'</style><h1>Reviewed place names</h1>',
        '<p>'+esc(summary['decisions'].get('approve',0))+' accepted geographic mentions; '+esc(summary['canonical_places'])+' canonical entries; '+esc(len(pending))+' unresolved occurrences. These are named-place counts. Coordinates and city boundaries have not been checked.</p>',
        '<p>Known aliases are combined. Streets, stations and other different referents are separate. Unresolved cases are excluded from the accepted counts.</p>',
        '<p><a href="manual_resolutions.csv">Editable unresolved-case decisions</a> | <a href="unresolved_mentions.csv">Current unresolved occurrences</a> | <a href="canonical_places.csv">Canonical places</a> | <a href="reviewed_mentions.csv">All occurrence decisions</a></p>',
        '<input id="search" placeholder="Search names, spellings or contexts" style="width:65%"><select id="mode"><option value="all">All sections</option><option value="accepted">Accepted places</option><option value="split">Context-dependent names</option><option value="uncertain">Unresolved occurrences</option><option value="rejected">Rejected spellings</option></select><p id="total"></p>',
        '<table><thead><tr><th>Name / decision</th><th>Counts or reason</th><th>Spellings / source context</th></tr></thead><tbody>']
    def row(kind,a,b,c):
        parts.append('<tr data-kind="'+kind+'" data-search="'+esc(' '.join([a,b,c]).casefold())+'"><td>'+esc(a)+'</td><td>'+esc(b)+'</td><td style="white-space:pre-wrap">'+esc(c)+'</td></tr>')
    for c in canonical:
        row('accepted',c['canonical_name']+' ('+c['feature_type']+')',str(c['mentions'])+' mentions in '+str(c['documents'])+' documents',c['spellings']+'\n\n'+'\n\n'.join(json.loads(c['example_contexts'])))
    for m in pending:row('uncertain',m['raw_mention']+' | '+m['doc_id'],m['review_reason'],m['mention_id']+'\n'+m['source_context'])
    splits=defaultdict(list)
    for m in split_rows:splits[m['name_key']].append(m)
    for ms in splits.values():
        counts=Counter((m['decision'],m['canonical_name']) for m in ms)
        examples={}
        for m in ms:examples.setdefault((m['decision'],m['canonical_name']),m['doc_id']+': '+m['source_context'])
        row('split',ms[0]['name_for_review'],'\n'.join(str(v)+' '+d+': '+(n or 'no assigned place') for (d,n),v in counts.items()),'\n\n'.join(examples.values()))
    for r in register:
        if r['review_decision']=='reject':row('rejected',r['name_for_review'],r['mentions_total']+' rejected mentions. '+r['review_notes'],'\n\n'.join(json.loads(r['example_contexts'])[:1]))
    parts.append('</tbody></table><script>const rows=[...document.querySelectorAll("tbody tr")];function filter(){const q=document.getElementById("search").value.toLowerCase(),mode=document.getElementById("mode").value;let n=0;for(const r of rows){r.hidden=!((mode==="all"||r.dataset.kind===mode)&&r.dataset.search.includes(q));if(!r.hidden)n++;}document.getElementById("total").textContent=n+" rows shown";}document.getElementById("search").addEventListener("input",filter);document.getElementById("mode").addEventListener("change",filter);filter();</script></html>')
    (OUT/'reviewed_places.html').write_text(''.join(parts),encoding='utf-8')

def run():
    from filelock import FileLock, Timeout
    OUT.mkdir(parents=True,exist_ok=True)
    try:
        with FileLock(str(OUT/'.review.lock'),timeout=0):return _run()
    except Timeout as error:raise RuntimeError('Another place normalization run is active; wait before rerunning.') from error

if __name__=='__main__':run()
