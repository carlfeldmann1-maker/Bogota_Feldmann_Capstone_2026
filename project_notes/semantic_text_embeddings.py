"""Prepare Bogotá semantic inputs, collect missing vectors once, or plot saved vectors."""
import ast
import csv
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import requests
from filelock import FileLock
import prepare_plain_text_corpus as latex

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs/semantic_embeddings'
MODEL = 'text-embedding-3-large'
CACHE = OUT / MODEL
JOB = OUT / 'pending_batch.json'


def sha(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def prepare():
    base = ROOT / 'outputs/analysis_preparation'
    latex.SYMBOLS.update({'alpha':'\u03b1','beta':'\u03b2','gamma':'\u03b3','cdot':'\u00b7',
                          'in':'\u2208','_':'_','#':'#','quad':' '})
    rows = []
    texts = {}
    with (base/'analysis_documents.csv').open(encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            if r['corpus'] != 'llm':
                continue
            original = (base/r['analysis_text_path']).read_text(encoding='utf8')
            assert sha(original) == r['analysis_text_sha256']
            source = original.replace(r'\bar{T}', 'T\u0304')
            plain, unknown = source, []
            if any(c in source for c in ('$', '\\')):
                plain, _, _, unknown, _ = latex.clean(source)
            assert not unknown, (r['doc_id'], unknown)
            assert plain.strip() and not re.search(r'\\[A-Za-z]+', plain)
            key = sha(plain)
            texts[key] = plain
            rows.append({**{k:r[k] for k in ('doc_id','model_or_source','temperature','reasoning','perspective','repetition','analysis_text_sha256')},
                         'input_sha256':key,'latex_changed':plain!=original})
    groups = defaultdict(list)
    for r in rows:
        groups[tuple(r[k] for k in ('model_or_source','temperature','reasoning','perspective'))].append(int(r['repetition']))
    assert len(rows)==len({r['doc_id'] for r in rows})==1440 and len(groups)==288
    assert all(sorted(g)==[1,2,3,4,5] for g in groups.values())
    previous = next((ROOT/'outputs/plain_text_preparation').glob('run_*/document_manifest.csv'))
    prior = {r['doc_id']:r for r in csv.DictReader(previous.open(encoding='utf-8-sig'))}
    assert all(r['input_sha256']==prior[r['doc_id']]['plain_text_sha256'] for r in rows if r['doc_id'] in prior)
    OUT.mkdir(exist_ok=True)
    CACHE.mkdir(exist_ok=True)
    (OUT/'unique_plain_texts.json').write_text(json.dumps(texts,ensure_ascii=False),encoding='utf8')
    with (OUT/'document_manifest.csv').open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    print(len(rows),'rows;',len(texts),'unique inputs;',sum(r['latex_changed'] for r in rows),'changed by formatting conversion')


def read_inputs():
    texts=json.loads((OUT/'unique_plain_texts.json').read_text(encoding='utf8'))
    assert all(sha(t)==k for k,t in texts.items())
    return texts


def credential():
    import os
    return os.environ['OPENAI_API_KEY']


def collect(texts=None, *, output=OUT, cache=CACHE, batch_size=32):
    texts=read_inputs() if texts is None else texts
    job=output/'pending_batch.json'
    if job.exists():
        raise RuntimeError('Unconfirmed previous batch. Check its outcome before resubmission.')
    missing=[]
    for k in texts:
        p=cache/(k+'.npy')
        if p.exists():
            a=np.load(p,allow_pickle=False)
            assert a.shape==(3072,) and np.isfinite(a).all() and np.linalg.norm(a)>0
        else:
            missing.append(k)
    if not missing:return
    headers={'Authorization':'Bearer '+credential()}
    for start in range(0,len(missing),batch_size):
        keys=missing[start:start+batch_size]
        job.write_text(json.dumps(keys))
        try:
            resp=requests.post('https://api.openai.com/v1/embeddings',json={'model':MODEL,'input':[texts[k] for k in keys]},headers=headers,timeout=(15,150),allow_redirects=False)
        except requests.ConnectionError as exc:
            if 'getaddrinfo failed' in str(exc) or 'Failed to establish a new connection' in str(exc) or 'NameResolutionError' in str(exc):job.unlink()
            raise RuntimeError('Connection failed; no automatic retry.') from None
        if resp.status_code!=200:
            if 400<=resp.status_code<500:job.unlink()
            raise RuntimeError(f'Embeddings endpoint returned HTTP {resp.status_code}; stopped.')
        result=resp.json()
        assert result['model']==MODEL
        data=sorted(result['data'],key=lambda v:v['index'])
        assert [v['index'] for v in data]==list(range(len(keys)))
        for key,item in zip(keys,data):
            vec=np.asarray(item['embedding'],dtype=np.float32)
            assert vec.shape==(3072,) and np.isfinite(vec).all() and np.linalg.norm(vec)>0
            tmp=cache/(key+'.tmp.npy');np.save(tmp,vec);tmp.replace(cache/(key+'.npy'))
        with (output/'usage.jsonl').open('a') as f:
            f.write(json.dumps({'request_id':resp.headers.get('x-request-id'),'inputs':len(keys),'usage':result.get('usage')})+'\n')
        job.unlink()
        print('Saved',start+len(keys),'of',len(missing),'missing vectors',flush=True)


def analyse():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    rows=list(csv.DictReader((OUT/'document_manifest.csv').open(encoding='utf-8-sig', newline='')))
    groups=defaultdict(list);pers=[];configs=[]
    for r in rows:
        cfg=f"{r['model_or_source']} T={r['temperature']} R={r['reasoning']}"
        p=r['perspective']
        if p not in pers:pers.append(p)
        if cfg not in configs:configs.append(cfg)
        a=np.load(CACHE/(r['input_sha256']+'.npy')).astype(float)
        groups[cfg,p].append(a/np.linalg.norm(a))
    assert len(pers)==16 and len(configs)==18
    import html
    index = ['<!doctype html><meta charset="utf-8"><title>Bogotá semantic similarity</title>',
             '<style>body{font:18px system-ui;max-width:900px;margin:40px auto}li{margin:7px 0}</style>',
             '<h1>Bogotá semantic similarity</h1><p>Each heatmap compares five descriptions per group. Diagonal cells average the ten distinct within-group pairs. Other cells average all 25 pairs between groups.</p>']
    for mode,outer,labels in [('perspective',configs,pers),('configuration',pers,configs)]:
        folder=OUT/('cross_'+mode);folder.mkdir(exist_ok=True)
        index.append(f'<h2>Cross-{mode} comparisons</h2><ul>')
        for idx,fixed in enumerate(outer,1):
            sets=[np.stack(groups[(fixed,k) if mode=='perspective' else (k,fixed)]) for k in labels]
            matrix=np.empty((len(labels),len(labels)))
            for i,a in enumerate(sets):
                assert len(a)==5
                for j,b in enumerate(sets):
                    pairs=a@b.T
                    matrix[i,j]=pairs[np.triu_indices(5,1)].mean() if i==j else pairs.mean()
            assert np.allclose(matrix,matrix.T) and np.isfinite(matrix).all()
            stem=folder/f'{idx:02d}'
            with stem.with_suffix('.csv').open('w',newline='',encoding='utf-8-sig') as f:
                w=csv.writer(f);w.writerow([fixed,*labels]);w.writerows([k,*v] for k,v in zip(labels,matrix))
            fig,ax=plt.subplots(figsize=(12,10),layout='constrained')
            im=ax.imshow(matrix,vmin=0,vmax=1,cmap='viridis')
            ax.set_xticks(range(len(labels)),labels,rotation=65,ha='right',fontsize=8)
            ax.set_yticks(range(len(labels)),labels,fontsize=8)
            ax.set_title('Bogotá descriptions · '+fixed)
            fig.colorbar(im,ax=ax,label='Mean cosine similarity')
            fig.savefig(stem.with_suffix('.png'),dpi=140);plt.close(fig)
            ref=stem.relative_to(OUT).as_posix()
            index.append(f'<li>{html.escape(fixed)} &nbsp; <a href="{ref}.png">Heatmap</a> / <a href="{ref}.csv">Scores</a></li>')
        index.append('</ul>')
    (OUT/'index.html').write_text('\n'.join(index),encoding='utf8')


if __name__=='__main__':
    import sys
    action=sys.argv[1]
    if action=='prepare':prepare()
    elif action=='collect':
        with FileLock(str(OUT/'collection.lock'),timeout=0):collect()
    elif action=='analyse':analyse()
