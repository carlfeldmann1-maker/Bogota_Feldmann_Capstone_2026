import csv, hashlib, re, unicodedata

WINDOW_TOKENS=128

OVERLAP_TOKENS=32

CSS=':root{color-scheme:light}body{background:#fff;color:#172b3a;font:16px system-ui;max-width:1350px;margin:28px auto;padding:16px}pre{white-space:pre-wrap;line-height:1.6;background:#f0f5f8;padding:16px}table{border-collapse:collapse;width:100%;margin:18px 0}td,th{padding:9px;text-align:left;vertical-align:top;border-bottom:1px solid #cbd8e0;background:white;color:#172b3a}th{background:#e0ecf3}tr:nth-child(even) td{background:#f5f8fa}h2{margin-top:42px}'

def sha(text):return hashlib.sha256(text.encode('utf-8')).hexdigest()

def read_csv(path):
    with path.open(encoding='utf-8-sig',newline='') as stream:return list(csv.DictReader(stream))

def write_csv(path,rows,fields):
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)

def city_country(text):
    plain=''.join(c for c in unicodedata.normalize('NFKD',text.casefold()) if not unicodedata.combining(c))
    plain=re.sub(r'^(?:the|a|an)\s+','',plain)
    return re.sub(r'[^a-z]','',plain) in {'bogota','bogotadc','bogotacolombia','colombia','republicofcolombia'}

def windows(model,tokenizer,text,labels,window_tokens=WINDOW_TOKENS,overlap_tokens=OVERLAP_TOKENS):
    prepared=model.prepare_batch(text,labels)
    if not prepared['tokens']:return
    tokens=prepared['tokens'][0];starts=prepared['start_token_map'][0];ends=prepared['end_token_map'][0]
    first=0;max_words=min(window_tokens,int(model.config.max_len))
    tokenizer_limit=tokenizer.model_max_length
    finite_limit=min(512,int(tokenizer_limit)) if isinstance(tokenizer_limit,int) and tokenizer_limit<1_000_000 else 512
    covered=[False]*len(text)
    while first<len(tokens):
        last=min(first+max_words,len(tokens))
        # Conservative prompt+subtoken headroom in addition to the documented splitter-token limit.
        while True:
            start,end=starts[first],ends[last-1]
            chunk=text[start:end]
            estimate=len(tokenizer(' '.join(labels)+' '+chunk,add_special_tokens=True,truncation=False)['input_ids'])+2*len(labels)+16
            if estimate<=finite_limit:break
            last-=1
            if last<=first:raise ValueError('A token plus the label prompt exceeds the encoder headroom.')
        check=model.prepare_batch(chunk,labels)
        count=len(check['tokens'][0])
        if count>model.config.max_len:raise ValueError('GLiNER window would be truncated.')
        for i in range(start,end):covered[i]=True
        yield {'start':start,'end':end,'text':chunk,'splitter_tokens':count,'estimated_subtokens_with_prompt':estimate}
        if last==len(tokens):break
        first=max(first+1,last-min(overlap_tokens,max(0,last-first-1)))
    if any(not covered[i] and not c.isspace() for i,c in enumerate(text)):
        raise ValueError('Some non-whitespace input characters were not covered by a window.')

def reconcile(predictions):
    # Preserve repeats at different offsets; only overlap duplicates share a key.
    unique={}
    for row in predictions:
        key=(row['doc_id'],row['start_char'],row['end_char'],row['label'])
        if key not in unique or row['score']>unique[key]['score']:unique[key]=row
    accepted=[];conflicts=[]
    for row in sorted(unique.values(),key=lambda r:(-r['score'],-(r['end_char']-r['start_char']),r['start_char'],r['label'])):
        if any(row['doc_id']==r['doc_id'] and row['start_char']<r['end_char'] and row['end_char']>r['start_char'] for r in accepted):
            conflicts.append(row)
        else:accepted.append(row)
    return sorted(accepted,key=lambda r:(r['doc_id'],r['start_char'],r['end_char'])),conflicts
