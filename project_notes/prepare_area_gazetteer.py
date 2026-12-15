"""Finite cached area lookups; interpretation and approval happen separately."""
import argparse
import json
from filelock import FileLock
import geocode_required_places as g

OUT=g.BASE/'area_resolution_v1'
LOCALITIES=['Usaquén','Chapinero','Santa Fe','San Cristóbal','Usme','Tunjuelito','Bosa','Kennedy','Fontibón','Engativá','Suba','Barrios Unidos','Teusaquillo','Los Mártires','Antonio Nariño','Puente Aranda','La Candelaria','Rafael Uribe Uribe','Ciudad Bolívar','Sumapaz']
WIKI_TITLES={
 'locality':{'Chapinero':'Chapinero','Teusaquillo':'Teusaquillo','Usaquén':'Usaquén','La Candelaria':'La Candelaria','Suba':'Suba',
 'Kennedy':'Kennedy (Bogotá)','Bosa':'Bosa','Engativá':'Engativá','Usme':'Usme','San Cristóbal':'San Cristóbal (Bogotá)',
 'Tunjuelito':'Tunjuelito','Fontibón':'Fontibón','Rafael Uribe Uribe':'Rafael Uribe Uribe (Bogotá)','Ciudad Bolívar':'Ciudad Bolívar (Bogotá)',
 'Santa Fe':'Santa Fe (Bogotá)','Barrios Unidos':'Barrios Unidos','Los Mártires':'Los Mártires','Puente Aranda':'Puente Aranda','Sumapaz':'Sumapaz (Bogotá)'},
 'neighborhood':{'Chapinero':'Chapinero Central','Chapinero Central':'Chapinero Central','Chapinero Alto':'Chapinero Alto','Quinta Camacho':'Quinta Camacho',
 'Teusaquillo':'Teusaquillo (barrio)','Rosales':'Los Rosales (Bogotá)','Chicó':'El Chicó','La Soledad':'La Soledad (Bogotá)',
 'La Cabrera':'La Cabrera (Bogotá)','El Nogal':'El Nogal','El Retiro':'El Retiro (Bogotá)','Galerías':'Galerías (Bogotá)',
 'Usaquén':'Usaquén (barrio)','Santa Ana':'Santa Ana (Bogotá)','Ciudad Salitre':'Ciudad Salitre','Chicó Reservado':'Chicó Reservado',
 'San Felipe':'San Felipe (Bogotá)','Normandía':'Normandía (Bogotá)','Zona G':'Zona G','Zona Rosa':'Zona Rosa (Bogotá)',
 'Centro Internacional':'Centro Internacional de Bogotá','Barrio Santa Fe':'Santa Fe (barrio de Bogotá)','Barrio Las Aguas':'Las Aguas (Bogotá)'}
}

def fetch():
    OUT.mkdir(exist_ok=True);client=g.Client()
    with FileLock(str(g.BASE/'.geocoding.lock'),timeout=0):
        for name in LOCALITIES:
            path=OUT/'lookups'/('locality_'+g.sha(name.encode())[:12]+'.json')
            if path.exists():continue
            params={'q':'Localidad '+name+', Colombia','format':'jsonv2','countrycodes':'co','layer':'address','limit':5,
                    'addressdetails':1,'namedetails':1,'extratags':1,'polygon_geojson':1,'polygon_threshold':0.00005}
            try:results,key=client.get(g.ENDPOINT,params,'nominatim')
            except Exception as exc:
                g.save(OUT/'lookup_error.json',{'at':g.now(),'provider':'Nominatim','name':name,'error_type':type(exc).__name__,
                    'status':getattr(getattr(exc,'response',None),'status_code',None),'action':'Stopped new requests; cached lookups remain usable.'});raise
            g.save(path,{'requested_name':name,'scope':'locality','cache_key':key,'results':results})
            print('Locality lookup:',name,len(results),flush=True)
        titles=sorted(set(t for mapping in WIKI_TITLES.values() for t in mapping.values()))
        # Wikimedia recommends a descriptive User-Agent; batch titles rather than
        # one request per place. Exact article meaning and point quality are audited.
        params={'action':'query','titles':'|'.join(titles),'prop':'coordinates|extracts','redirects':1,
                'exintro':1,'explaintext':1,'exchars':1000,'colimit':'max','format':'json','formatversion':2}
        results,key=client.get('https://es.wikipedia.org/w/api.php',params,'wikipedia')
        g.save(OUT/'wikipedia_articles.json',{'cache_key':key,'requested_titles':titles,'response':results})
        print('Wikipedia area pages:',len(results.get('query',{}).get('pages',[])),flush=True)
        # One finite exact-label query for missing neighborhood point references.
        names=sorted(set(WIKI_TITLES['neighborhood']))
        values=' '.join(json.dumps(n,ensure_ascii=False)+'@'+language for n in names for language in ['es','en'])
        query='''PREFIX wd: <http://www.wikidata.org/entity/> PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> PREFIX schema: <http://schema.org/>
SELECT DISTINCT ?item ?name ?coord ?description ?parent ?parentLabel WHERE { VALUES ?name { '''+values+''' }
?item rdfs:label ?name; wdt:P625 ?coord.
OPTIONAL {?item schema:description ?description FILTER(LANG(?description)="es")}
OPTIONAL {?item wdt:P131 ?parent. OPTIONAL {?parent rdfs:label ?parentLabel FILTER(LANG(?parentLabel)="es")}}
}'''
        data,key=client.get('https://query.wikidata.org/sparql',{'query':query,'format':'json'},'wikidata')
        g.save(OUT/'wikidata_neighborhoods.json',{'cache_key':key,'response':data})
        print('Wikidata exact-label point rows:',len(data.get('results',{}).get('bindings',[])),flush=True)

if __name__=='__main__':fetch()
