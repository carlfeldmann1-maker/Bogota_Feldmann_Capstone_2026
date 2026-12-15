"""Offline source preservation, rendering and offset-provenance checks."""
import json,re
from collections import Counter,defaultdict
from pathlib import Path
import prepare_plain_text_corpus as p
import extract_name_entities_gpt as n

def run():
    folder=n.ROOT/json.loads((p.BASE/'latest_run.json').read_text())['folder']
    summary=json.loads((folder/'summary.json').read_text());manifest=n.read(folder/'document_manifest.csv')
    assert len(manifest)==574 and Counter(r['corpus'] for r in manifest)=={'llm':560,'human':14}
    assert summary['script_sha256']==n.sha(Path(p.__file__).read_bytes())
    for name,digest in summary['source_files'].items():assert n.sha((n.ROOT/name).read_bytes())==digest,name
    original={};plain={};maps={}
    for d in manifest:
        doc=d['doc_id'];a=(n.ROOT/d['original_text_path']).read_text(encoding='utf-8');b=(n.ROOT/d['plain_text_path']).read_text(encoding='utf-8')
        assert n.sha(a)==d['original_sha256'] and n.sha(b)==d['plain_text_sha256']
        assert (a!=b)==(d['changed']=='True')
        m=json.loads((n.ROOT/d['offset_map_path']).read_text());assert m['original_sha256']==d['original_sha256'] and m['plain_text_sha256']==d['plain_text_sha256']
        edge=0;previous_original=0
        for s in m['segments']:
            assert s['plain_start']==edge and s['plain_end']>s['plain_start'];edge=s['plain_end']
            assert 0<=s['original_start']<=s['original_end']<=len(a)
            assert s['original_start']>=previous_original;previous_original=s['original_start']
            if s['kind']=='literal':assert b[s['plain_start']:s['plain_end']]==a[s['original_start']:s['original_end']]
        assert edge==len(b)
        original[doc]=a;plain[doc]=b;maps[doc]=m['segments']
        assert not re.search(r'\\(?:text|circ|approx|times|frac|Delta|theta|le|%)\b',b),doc
        if d['corpus']=='human':assert a==b,'Human currency or prose was changed: '+doc
    projections=n.read(folder/'existing_mention_projections.csv');changed=[]
    for m in projections:
        doc=m['doc_id'];start=int(m['original_start']);end=int(m['original_end']);assert original[doc][start:end]==m['raw_mention']
        a,b,mode=p.project_original_span(maps[doc],start,end)
        assert str(a)==m['plain_start'] and str(b)==m['plain_end'] and mode==m['projection_mode']
        same=a is not None and plain[doc][a:b]==m['raw_mention'];assert same==(m['surface_preserved']=='True')
        if not same:changed.append(m)
    names=[m for m in projections if m['layer']=='name_entity'];places=[m for m in projections if m['layer']=='place_entity']
    assert len(names)==4539 and all(m['surface_preserved']=='True' for m in names)
    assert len(places)==14999 and len(changed)==9 and all(m['layer']=='place_entity' for m in changed)
    # Cases cover the actual observed syntax and the currency ambiguity.
    examples=[(r'$14^\circ\text{C}$','14°C'),(r'$2{,}640\text{ meters}$','2,640 meters'),
              (r'$\$18,000\text{ to }\$22,000\text{ COP}$','$18,000 to $22,000 COP'),
              (r'$\frac{5,900}{43,000}$','(5,900)/(43,000)'),(r'$7^{\text{a}}$','7ᵃ'),
              (r'$km^{2}$','km²'),("$Jumu’ah$",'Jumu’ah'),
              ('COP$3,600 for buses and COP$5,000 for another ticket','COP$3,600 for buses and COP$5,000 for another ticket'),
              ('$45 - $200','$45 - $200'),('USD $12 / Double room USD $35','USD $12 / Double room USD $35')]
    for source,expected in examples:
        result,segments,_,unknown,_=p.clean(source);assert result==expected,(source,result,expected);assert not unknown
        for s in segments:
            if s['kind']=='literal':assert result[s['plain_start']:s['plain_end']]==source[s['original_start']:s['original_end']]
    # Idempotence for this corpus: no repeated destructive processing.
    assert all(p.clean(text)[0]==text for text in plain.values())
    protected=json.loads((n.ROOT/'project_notes/storage_cleanup/cleanup.json').read_text())['protected_sha256']
    for path,digest in protected.items():
        if path=='outputs/kde_maps/map_index.csv':continue
        assert n.sha((n.ROOT/path).read_bytes())==digest,path
    assert summary['unknown_commands']==0 and summary['api_requests_made']==0
    result={'status':'passed','checked_at':n.now(),'documents':574,'changed_documents':summary['changed_documents'],
        'existing_name_mentions_unchanged':len(names),'place_mentions_projected':len(places),'formatted_place_surfaces_changed_in_new_copies_only':len(changed),
        'checks':['all source/copy hashes','complete monotonic offset maps and literal character provenance','all 4539 saved non-geographic mentions preserved',
                  'all 14999 original place mention offsets retained and projected','all human texts and currency untouched','observed command rendering and fraction/degree/superscript examples',
                  'cleaning idempotence','no unsupported commands','canonical workbooks and spatial inputs unchanged'],
        'limits':'These checks establish preservation and consistency, not recall/completeness of the original extraction.'}
    n.save(folder/'validation.json',result);print(json.dumps(result))

if __name__=='__main__':run()
