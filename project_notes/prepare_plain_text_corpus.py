"""Offline LaTeX rendering with character provenance; frozen sources stay intact."""
import csv,json,re,html
from collections import Counter,defaultdict
from pathlib import Path
import extract_name_entities_gpt as n

BASE=n.ROOT/'outputs/plain_text_preparation'
POLICY='conservative-latex-plaintext-with-offset-map-v1'
SYMBOLS={'approx':'≈','circ':'°','times':'×','le':'≤','leq':'≤','ge':'≥','geq':'≥','Delta':'Δ','theta':'θ','%':'%','$':'$',',':' ',';':' ',':':' ','!':'',' ':' '}
TEXT_COMMANDS={'text','textbf','textit','textrm','mathrm','mathbf','emph','operatorname'}
SUPERSCRIPTS=str.maketrans('0123456789+-=()','⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾')
SUPERSCRIPTS.update(str.maketrans({'a':'ᵃ','n':'ⁿ','x':'ˣ'}))

def escaped(text,index):
    count=0;index-=1
    while index>=0 and text[index]=='\\':count+=1;index-=1
    return count%2==1

def math_ranges(text):
    ranges=[];i=0
    while i<len(text):
        if text[i]!='$' or escaped(text,i):i+=1;continue
        delimiter='$$' if text.startswith('$$',i) else '$';width=len(delimiter)
        # Currency prefixes do not introduce mathematics.
        if re.search(r'(?:COP|USD|US|CAD|AUD|EUR)$',text[max(0,i-4):i]):i+=width;continue
        j=i+width;close=None
        while j<len(text) and j-i<1800:
            if text.startswith(delimiter,j) and not escaped(text,j):close=j;break
            j+=1
        if close is None:i+=width;continue
        body=text[i+width:close]
        follows_digit=close+width<len(text) and text[close+width].isdigit()
        has_command=bool(re.search(r'\\(?:[A-Za-z]+|[$%,])',body))
        compact=body==body.strip() and bool(re.fullmatch(r"[\w’'.,:+−=<>/^(){}\-]+",body,re.UNICODE))
        numeric=re.fullmatch(r'[\d.,:+−=<>/^(){}\- ]+',body) and body==body.strip() and bool(re.search(r'\d',body))
        variable_equation=bool(re.fullmatch(r'[A-Za-z0-9.,:+−=<>/^(){}\- ]+',body)) and any(op in body for op in ['=','^','<','>'])
        valid=bool(body.strip()) and not follows_digit and (has_command or compact or numeric or variable_equation)
        if width==2:valid=bool(body.strip()) and not follows_digit and (has_command or numeric or variable_equation)
        if valid:
            ranges.append((i,close+width,width));i=close+width
        else:i+=width
    return ranges

def group_end(text,start,end):
    if start>=end or text[start]!='{':return None
    depth=1;i=start+1
    while i<end:
        if not escaped(text,i):
            if text[i]=='{':depth+=1
            elif text[i]=='}':
                depth-=1
                if depth==0:return i
        i+=1
    return None

def clean(text):
    output=[];origins=[];edits=[];unknown=[]
    def emit(value,start,end,kind='replacement'):
        output.extend(value)
        if kind=='literal':origins.extend((start+i,start+i+1,'literal') for i in range(len(value)))
        else:origins.extend((start,end,kind) for _ in value)
    def render(start,end,math=False):
        i=start
        while i<end:
            if text[i]=='\\':
                match=re.match(r'\\([A-Za-z]+|.)',text[i:end],re.S)
                if not match:emit(text[i],i,i+1,'literal');i+=1;continue
                command=match.group(1);j=i+len(match.group())
                if command in TEXT_COMMANDS and j<end and text[j]=='{':
                    close=group_end(text,j,end)
                    if close is not None:
                        before=len(output);render(j+1,close,math)
                        edits.append({'kind':'text_command','original_start':i,'original_end':close+1,'plain_start':before,'plain_end':len(output),'command':command})
                        i=close+1;continue
                if command=='frac':
                    a=group_end(text,j,end)
                    b=group_end(text,a+1,end) if a is not None else None
                    if a is not None and b is not None:
                        before=len(output);emit('(',i,j);render(j+1,a,True);emit(')/(',a,a+2);render(a+2,b,True);emit(')',b,b+1)
                        edits.append({'kind':'fraction','original_start':i,'original_end':b+1,'plain_start':before,'plain_end':len(output),'command':command})
                        i=b+1;continue
                if command in SYMBOLS:
                    before=len(output);emit(SYMBOLS[command],i,j)
                    edits.append({'kind':'symbol','original_start':i,'original_end':j,'plain_start':before,'plain_end':len(output),'command':command});i=j;continue
                unknown.append({'original_start':i,'original_end':j,'command':command})
                emit(text[i:j],i,j,'literal');i=j;continue
            if math and text[i]=='{':
                close=group_end(text,i,end)
                if close is not None:
                    before=len(output);render(i+1,close,True)
                    edits.append({'kind':'group_braces','original_start':i,'original_end':close+1,'plain_start':before,'plain_end':len(output),'command':''});i=close+1;continue
            if math and text[i]=='^':
                if text.startswith('\\circ',i+1):
                    edits.append({'kind':'degree_caret','original_start':i,'original_end':i+1,'plain_start':len(output),'plain_end':len(output),'command':''});i+=1;continue
                close=group_end(text,i+1,end)
                if close is not None:
                    before=len(output);render(i+2,close,True)
                    rendered=''.join(output[before:]);converted=rendered.translate(SUPERSCRIPTS)
                    if converted!=rendered:
                        output[before:]=list(converted)
                        for offset,(old,new) in enumerate(zip(rendered,converted)):
                            if old!=new:
                                a,b,_=origins[before+offset];origins[before+offset]=(a,b,'replacement')
                    edits.append({'kind':'superscript_group','original_start':i,'original_end':close+1,'plain_start':before,'plain_end':len(output),'command':''});i=close+1;continue
                m=re.match(r'\^([0-9]+)',text[i:end])
                if m:
                    j=i+len(m.group());before=len(output);emit(m.group(1).translate(SUPERSCRIPTS),i,j)
                    edits.append({'kind':'superscript','original_start':i,'original_end':j,'plain_start':before,'plain_end':len(output),'command':''});i=j;continue
            emit(text[i],i,i+1,'literal');i+=1
    ranges=math_ranges(text);cursor=0;math_records=[]
    for start,end,width in ranges:
        render(cursor,start);plain_start=len(output);render(start+width,end-width,True);plain_end=len(output)
        record={'kind':'math_delimiters','original_start':start,'original_end':end,'plain_start':plain_start,'plain_end':plain_end,'command':''}
        edits.append(record);math_records.append(record);cursor=end
    render(cursor,len(text))
    plain=''.join(output);assert len(plain)==len(origins)
    # Compact piecewise mappings rather than one large JSON array per character.
    segments=[]
    for p,(a,b,kind) in enumerate(origins):
        if segments and segments[-1]['kind']==kind and ((kind=='literal' and segments[-1]['original_end']==a) or (kind!='literal' and segments[-1]['original_start']==a and segments[-1]['original_end']==b)):
            segments[-1]['plain_end']=p+1
            if kind=='literal':segments[-1]['original_end']=b
        else:segments.append({'plain_start':p,'plain_end':p+1,'original_start':a,'original_end':b,'kind':kind})
    return plain,segments,edits,unknown,math_records

def project_original_span(segments,start,end):
    parts=[];nonliteral=False
    for s in segments:
        a=max(start,s['original_start']);b=min(end,s['original_end'])
        if a>=b:continue
        if s['kind']=='literal':parts.append((s['plain_start']+a-s['original_start'],s['plain_start']+b-s['original_start']))
        else:parts.append((s['plain_start'],s['plain_end']));nonliteral=True
    if not parts:return None,None,'removed'
    parts.sort();contiguous=all(a[1]>=b[0] for a,b in zip(parts,parts[1:]))
    return parts[0][0],max(p[1] for p in parts),'replacement_overlap' if nonliteral else 'literal_projection' if contiguous else 'discontinuous'

def build():
    source=n.ROOT/'outputs/geocoding/best_fit_v1/documents.csv';docs=n.read(source)
    name_folder=n.ROOT/json.loads((n.BASE/'latest_run.json').read_text())['folder']
    statuses={d['doc_id']:d['complete']=='True' for d in n.read(name_folder/'document_status.csv')}
    mentions=n.read(name_folder/'entity_mentions.csv')
    place_file=n.ROOT/'outputs/gpt_required_place_extraction/run_14ab26a26baf4cbf/mentions.csv'
    place_mentions=n.read(place_file)
    fingerprint=n.sha(json.dumps({'policy':POLICY,'inputs':[(d['doc_id'],d['input_sha256']) for d in docs]},sort_keys=True))
    folder=BASE/('run_'+fingerprint[:16]);(folder/'texts').mkdir(parents=True,exist_ok=True);(folder/'offset_maps').mkdir(exist_ok=True)
    bydoc=defaultdict(list)
    for row in mentions:bydoc[row['doc_id']].append(('name_entity',row))
    for row in place_mentions:bydoc[row['doc_id']].append(('place_entity',row))
    manifest=[];events=[];unknowns=[];projected=[];risk=[];mathaudit=[];preview=[];all_plain={};all_original={};all_segments={}
    vocabulary=sorted({r['raw_mention'] for r in mentions if len(r['raw_mention'])>=3},key=lambda s:-len(s))
    vocab_patterns=[(s,re.compile(r'(?<!\w)'+re.escape(s)+r'(?!\w)',re.I)) for s in vocabulary]
    for d in docs:
        doc=d['doc_id'];original=(n.ROOT/d['input_text_path']).read_text(encoding='utf-8');assert n.sha(original)==d['input_sha256']
        plain,segments,edits,unknown,math_records=clean(original)
        all_plain[doc]=plain;all_original[doc]=original;all_segments[doc]=segments
        digest=n.sha(plain);dest=folder/'texts'/(doc+'_'+digest[:12]+'.txt');dest.write_text(plain,encoding='utf-8')
        map_path=folder/'offset_maps'/(doc+'.json')
        n.save(map_path,{'doc_id':doc,'original_text_path':d['input_text_path'],'original_sha256':d['input_sha256'],'plain_text_sha256':digest,'segments':segments})
        changed=plain!=original
        manifest.append({'doc_id':doc,'corpus':d['corpus'],'model_or_source':d['model_or_source'],'perspective':d['perspective'],'temperature':d['temperature'],'reasoning':d['reasoning'],'repetition':d['repetition'],
            'original_text_path':d['input_text_path'],'original_sha256':d['input_sha256'],'plain_text_path':str(dest.relative_to(n.ROOT)),'plain_text_sha256':digest,
            'offset_map_path':str(map_path.relative_to(n.ROOT)),'original_characters':len(original),'plain_characters':len(plain),'changed':changed,
            'name_extraction_complete':statuses[doc],'edit_operations':len(edits),'unknown_commands':len(unknown),'math_expressions':len(math_records)})
        events.extend({'doc_id':doc,**e} for e in edits);unknowns.extend({'doc_id':doc,**u} for u in unknown)
        for e in math_records:
            raw=original[e['original_start']:e['original_end']];rendered=plain[e['plain_start']:e['plain_end']]
            existing=[m for kind,m in bydoc[doc] if kind=='name_entity' and int(m['start_char'])<e['original_end'] and int(m['end_char'])>e['original_start']]
            mathaudit.append({'doc_id':doc,'original_start':e['original_start'],'original_end':e['original_end'],'original_expression':raw,'plain_expression':rendered,
                              'existing_name_mentions':';'.join(m['mention_id'] for m in existing),'name_extraction_complete':statuses[doc]})
        if changed and len(preview)<15:
            for e in math_records[:2]:preview.append({'doc_id':doc,'before':original[e['original_start']:e['original_end']],'after':plain[e['plain_start']:e['plain_end']]})
        for kind,m in bydoc[doc]:
            start,end=int(m['start_char']),int(m['end_char']);a,b,mode=project_original_span(segments,start,end)
            preserved=a is not None and plain[a:b]==m['raw_mention']
            projected.append({'layer':kind,'mention_id':m['mention_id'],'doc_id':doc,'original_start':start,'original_end':end,'plain_start':a if a is not None else '',
                'plain_end':b if b is not None else '','raw_mention':m['raw_mention'],'surface_preserved':preserved,'projection_mode':mode,'original_sha256':d['input_sha256'],'plain_sha256':digest})
            if not preserved:risk.append({'doc_id':doc,'reason':'existing_mention_surface_changed','layer':kind,'raw_mention':m['raw_mention'],'plain_start':a,'plain_end':b,'detail':mode})
        if changed:
            existing_name_spans={(int(m['start_char']),int(m['end_char'])) for kind,m in bydoc[doc] if kind=='name_entity'}
            # Find names made contiguous by removing internal markup. This is a
            # finite vocabulary audit, not a new extractor or a recall guarantee.
            for word,pattern in vocab_patterns:
                for match in pattern.finditer(plain):
                    origin_parts=[s for s in segments if s['plain_start']<match.end() and s['plain_end']>match.start()]
                    if not origin_parts:continue
                    ostart=min(s['original_start']+max(0,match.start()-s['plain_start']) if s['kind']=='literal' else s['original_start'] for s in origin_parts)
                    oend=max(min(s['original_end'],s['original_start']+match.end()-s['plain_start']) if s['kind']=='literal' else s['original_end'] for s in origin_parts)
                    if original[ostart:oend].casefold()!=match.group().casefold():
                        risk.append({'doc_id':doc,'reason':'known_name_recombined_by_formatting_cleanup','layer':'name_entity','raw_mention':match.group(),'plain_start':match.start(),'plain_end':match.end(),'detail':original[ostart:oend]})
            for e in math_records:
                body=plain[e['plain_start']:e['plain_end']]
                # Non-numeric textual math beyond units/formula labels needs a
                # human scope check, including names unknown to our vocabulary.
                without_units=re.sub(r'\b(?:meters?|metres?|kilometers?|kilometres?|km|m|feet|ft|C|F|COP|USD|AM|PM|million|billion|to|h|T|A|P|s|x|y|d|Monthly|Cost|Transport|Share)\b',' ',body,flags=re.I)
                letters=re.findall(r'[^\W\d_]+',without_units,re.UNICODE)
                letters=[s for s in letters if s not in {'Δ','θ'}]
                if letters:
                    matching=[m for kind,m in bydoc[doc] if kind=='name_entity' and int(m['start_char'])>=e['original_start'] and int(m['end_char'])<=e['original_end']]
                    if not matching and statuses[doc]:risk.append({'doc_id':doc,'reason':'textual_math_expression_without_saved_name','layer':'name_entity','raw_mention':body,'plain_start':e['plain_start'],'plain_end':e['plain_end'],'detail':'Check whether this is a named reference or merely a formula label/unit.'})
    n.write(folder/'document_manifest.csv',manifest,list(manifest[0]))
    n.write(folder/'formatting_edits.csv',events,['doc_id','kind','original_start','original_end','plain_start','plain_end','command'])
    n.write(folder/'unknown_commands.csv',unknowns,['doc_id','original_start','original_end','command'])
    n.write(folder/'existing_mention_projections.csv',projected,['layer','mention_id','doc_id','original_start','original_end','plain_start','plain_end','raw_mention','surface_preserved','projection_mode','original_sha256','plain_sha256'])
    n.write(folder/'math_expression_audit.csv',mathaudit,['doc_id','original_start','original_end','original_expression','plain_expression','existing_name_mentions','name_extraction_complete'])
    n.write(folder/'entity_risk_review.csv',risk,['doc_id','reason','layer','raw_mention','plain_start','plain_end','detail'])
    # Requests are a plan only. No API dispatch is implemented in this script.
    pending=[{'doc_id':r['doc_id'],'reason':'original_name_extraction_pending_cost_limit','plain_text_path':r['plain_text_path'],'plain_text_sha256':r['plain_text_sha256'],
              'original_text_path':r['original_text_path'],'original_sha256':r['original_sha256'],'request_status':'pending_user_restored_credits'} for r in manifest if not r['name_extraction_complete']]
    n.write(folder/'pending_extraction_plan.csv',pending,['doc_id','reason','plain_text_path','plain_text_sha256','original_text_path','original_sha256','request_status'])
    summary={'policy':POLICY,'generated_at':n.now(),'documents':len(docs),'changed_documents':sum(r['changed'] for r in manifest),
        'changed_by_model':dict(Counter(r['model_or_source'] for r in manifest if r['changed'])),'math_expressions':len(mathaudit),'edit_operations':len(events),
        'unknown_commands':len(unknowns),'existing_name_mentions_checked':sum(r['layer']=='name_entity' for r in projected),
        'existing_place_mentions_checked':sum(r['layer']=='place_entity' for r in projected),'unchanged_existing_mention_surfaces':sum(r['surface_preserved'] for r in projected),
        'entity_risk_candidates':len(risk),'entity_risk_documents':len({r['doc_id'] for r in risk}),'pending_name_documents':len(pending),
        'api_requests_made':0,'existing_extractions_replaced':False,'existing_offsets_rewritten':False,
        'script_sha256':n.sha(Path(__file__).read_bytes()),'source_files':{str(source.relative_to(n.ROOT)):n.sha(source.read_bytes()),
            str((name_folder/'entity_mentions.csv').relative_to(n.ROOT)):n.sha((name_folder/'entity_mentions.csv').read_bytes()),str(place_file.relative_to(n.ROOT)):n.sha(place_file.read_bytes())},
        'preview':preview[:12],'limitations':['Finite known-name and textual-math checks do not establish extraction completeness.',
        'Plain text is a separate view with separate hashes/offsets. Original spatial and semantic registers remain authoritative for saved extraction spans.',
        'Do not run the earlier resume command as a cleaned-text request: it is intentionally tied to original-source cache hashes. A later cleaned-input collection must use separate cache keys and project offsets back.',
        'No claim is made that all LaTeX-bearing descriptions require another paid request.']}
    n.save(folder/'summary.json',summary);n.save(BASE/'latest_run.json',{'folder':str(folder.relative_to(n.ROOT)),'fingerprint':fingerprint})
    # Small review page keeps before/after context visible, without image exports.
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><title>Plain text cleanup audit</title><style>body{font:16px Arial;background:#fff;color:#243847;max-width:1300px;margin:30px auto}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccd5dd;padding:10px;text-align:left;white-space:pre-wrap}th{background:#e9f0f5}</style><h1>LaTeX plain text audit</h1><p>Separate analysis copies; originals and existing offsets are preserved. No API requests.</p><table><tr><th>Document</th><th>Original expression</th><th>Plain expression</th></tr>']
    for row in mathaudit:parts.append('<tr><td>'+html.escape(row['doc_id'])+'</td><td>'+html.escape(row['original_expression'])+'</td><td>'+html.escape(row['plain_expression'])+'</td></tr>')
    (folder/'review.html').write_text(''.join(parts)+'</table></html>',encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k not in {'source_files','preview','limitations'}},ensure_ascii=True))
    return folder

if __name__=='__main__':build()
