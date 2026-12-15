"""Build the AI-human Jaccard outputs and a local human-embedding request plan."""
import csv
import hashlib
import html
import json
import re
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SEMANTIC = ROOT / 'outputs/semantic_signature_complete'
OUT = ROOT / 'outputs/human_alignment'
VECTORS = ROOT / 'outputs/semantic_embeddings'
MODEL = 'text-embedding-3-large'


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as source:
        return list(csv.DictReader(source))


def write(path, header, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as target:
        writer = csv.writer(target)
        writer.writerow(header)
        writer.writerows(rows)


def sha(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def json_save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf8')


def prepare_embeddings(humans):
    """Split at paragraph/word boundaries, with a conservative UTF-8 byte limit."""
    texts = {}
    chunks = []
    for row in humans:
        text = (ROOT / row['text_path']).read_text(encoding='utf8')
        assert sha(text) == row['text_sha256']
        # The same OpenAI embedding model tokenizes byte sequences. A byte
        # ceiling bounds input tokens without downloading a tokenizer.
        pieces = re.findall(r'\S+|\s+', text)
        buffer = []
        size = 0
        parts = []
        for piece in pieces:
            # Preserve every character, including unusually long tokens.
            subpieces = [piece[i:i+1900] for i in range(0,len(piece),1900)]
            for subpiece in subpieces:
                length = len(subpiece.encode('utf8'))
                if size + length > 7800:
                    parts.append(''.join(buffer))
                    buffer, size = [], 0
                buffer.append(subpiece)
                size += length
        if buffer:
            parts.append(''.join(buffer))
        assert ''.join(parts)==text and all(part.strip() for part in parts)
        start=0
        for index,part in enumerate(parts):
            key = sha(part)
            texts[key] = part
            chunks.append({'doc_id':row['doc_id'],'label':row['label'],'chunk_index':index,
                           'start_char':start,'end_char':start+len(part),'text_sha256':key,
                           'utf8_bytes':len(part.encode('utf8')),'words':len(part.split())})
            start+=len(part)
    # No credential reading, tokenizer download, or network activity.
    cached={key for key in texts if (VECTORS/MODEL/(key+'.npy')).is_file()}
    json_save(OUT/'human_embedding_texts.json',texts)
    write(OUT/'human_embedding_chunks.csv',list(chunks[0]),(r.values() for r in chunks))
    return {'model':MODEL,'human_sources':len(humans),'chunks':len(chunks),
            'unique_chunks':len(texts),'cached_chunks':len(cached),'chunks_to_embed':len(texts)-len(cached),
            'long_sources':[r['label'] for r in humans if sum(c['doc_id']==r['doc_id'] for c in chunks)>1],
            'max_bytes_per_chunk':max(c['utf8_bytes'] for c in chunks),
            'utf8_bytes_to_embed':sum(len(texts[key].encode('utf8')) for key in texts.keys()-cached),
            'aggregation':'Average chunk vectors weighted by their word counts, then L2-normalize once.',
            'api_requests_made':0}


def main():
    OUT.mkdir(exist_ok=True)
    humans=read(SEMANTIC/'human_embedding_inputs.csv')
    llms=read(VECTORS/'document_manifest.csv')
    assert len({r['source_or_thread'] for r in humans})==len(humans)==14
    group=defaultdict(dict)
    configs=[]
    perspectives=[]
    for row in llms:
        cfg=(row['model_or_source'],row['temperature'],row['reasoning'])
        perspective=row['perspective']
        rep=int(row['repetition'])
        assert rep not in group[cfg,perspective]
        group[cfg,perspective][rep]=row['doc_id']
        if cfg not in configs:
            configs.append(cfg)
        if perspective not in perspectives:
            perspectives.append(perspective)
    assert len(llms)==len({r['doc_id'] for r in llms})==1440
    assert len(configs)==18 and len(perspectives)==16 and len(group)==288
    assert all(set(r)==set(range(1,6)) for r in group.values())
    data=json.loads((SEMANTIC/'document_sets.json').read_text(encoding='utf8'))
    names_of=json.loads((SEMANTIC/'canonical_names.json').read_text(encoding='utf8'))
    assert set(data)=={'places','entities'}
    ids={r['doc_id'] for r in llms+humans}
    config_labels=[f'{m} · T={t}, R={r}' for m,t,r in configs]
    human_labels=[row['label'] for row in humans]
    datasets={}
    for kind, by_doc in data.items():
        assert set(by_doc)==ids
        datasets[kind]={doc:set(values) for doc,values in by_doc.items()}
        assert all(values<=names_of[kind].keys() for values in datasets[kind].values())
    pair_rows=[]
    cells=[]
    figs=[]
    for p_index,perspective in enumerate(perspectives,1):
        for kind,by_doc in datasets.items():
            matrix=np.full((18,14),np.nan)
            for i,cfg in enumerate(configs):
                for j,human in enumerate(humans):
                    reference=by_doc[human['doc_id']]
                    scores=[]
                    shared_counts=defaultdict(int)
                    for rep,doc in sorted(group[cfg,perspective].items()):
                        candidate=by_doc[doc]
                        overlap=candidate&reference
                        union=candidate|reference
                        value=len(overlap)/len(union) if union else None
                        if value is not None:
                            scores.append(value)
                        for ident in overlap:
                            shared_counts[ident]+=1
                        pair_rows.append([kind,perspective,*cfg,human['doc_id'],human['label'],rep,doc,len(candidate),
                                          len(reference),len(overlap),len(union),value])
                    value=sum(scores)/len(scores) if scores else None
                    if value is not None:
                        matrix[i,j]=value
                    shared='; '.join(f'{names_of[kind][ident]} ({count}/5)'
                        for ident,count in sorted(shared_counts.items(),key=lambda x:(-x[1],names_of[kind][x[0]].casefold())))
                    cells.append([kind,perspective,*cfg,human['doc_id'],human['label'],value,len(scores),shared])
            figures=OUT/f'jaccard_{kind}'
            figures.mkdir(exist_ok=True)
            stem=figures/f'{p_index:02d}'
            write(stem.with_suffix('.csv'),['configuration',*human_labels],
                  ([label,*(None if np.isnan(v) else v for v in arr)] for label,arr in zip(config_labels,matrix)))
            fig,ax=plt.subplots(figsize=(13,9),layout='constrained')
            cmap=plt.get_cmap('Blues').copy()
            cmap.set_bad('#dddddd')
            image=ax.imshow(matrix,vmin=0,vmax=1,cmap=cmap,aspect='auto')
            ax.set_xticks(range(len(humans)),human_labels,rotation=55,ha='right',fontsize=8)
            ax.set_yticks(range(len(configs)),config_labels,fontsize=8)
            for i,j in np.ndindex(matrix.shape):
                value=matrix[i,j]
                ax.text(j,i,'NA' if np.isnan(value) else f'{value:.2f}',ha='center',va='center',
                        color='white' if value>.60 else '#172737',fontsize=6.7)
            ax.set_title(f'Bogotá AI–human Jaccard · {kind}\n{perspective}')
            fig.colorbar(image,ax=ax,label='Mean Jaccard',shrink=.8)
            fig.savefig(stem.with_suffix('.png'),dpi=140)
            plt.close(fig)
            figs.append((perspective,kind,stem.relative_to(OUT).as_posix()))
    assert len(pair_rows)==40320 and len(cells)==8064 and len(figs)==32
    write(OUT/'jaccard_pairs.csv',
          ['kind','perspective','model','temperature','reasoning','human_doc_id','human_source','repetition','llm_doc_id',
           'llm_set_size','human_set_size','intersection','union','jaccard'],pair_rows)
    fields=['kind','perspective','model','temperature','reasoning','human_doc_id','human_source','mean_jaccard','defined_pairs','shared_names']
    write(OUT/'jaccard_cells.csv',fields,cells)
    strongest=[]
    for kind in datasets:
        strongest.extend(sorted((r for r in cells if r[0]==kind and r[7] is not None),key=lambda r:-r[7])[:10])
    write(OUT/'highest_jaccard_cells.csv',fields,strongest)
    plan=json.loads((OUT/'human_embedding_plan.json').read_text(encoding='utf-8'))
    validation={'heatmaps':len(figs),'model_configurations':len(configs),'perspectives':len(perspectives),
                'human_sources':len(humans),'cells':len(cells),'repetition_comparisons':len(pair_rows),
                'undefined_pairs':sum(r[-1] is None for r in pair_rows),
                'undefined_cells':sum(r[7] is None for r in cells),'api_requests_made':0}
    json_save(OUT/'validation.json',validation)
    links=''.join(f'<li>{html.escape(p)} · {html.escape(k)} <a href="{s}.png">Heatmap</a> / <a href="{s}.csv">Scores</a></li>'
                 for p,k,s in figs)
    (OUT/'index.html').write_text(
        '<!doctype html><meta charset="utf-8"><title>Bogotá AI–human alignment</title>'
        '<style>body{font:18px system-ui;max-width:900px;margin:36px auto}li{margin:8px 0}</style>'
        '<h1>Bogotá AI–human Jaccard</h1><p>Each cell averages the five comparisons between a human source and '
        'the five LLM descriptions for one perspective and setting. A pair with two empty sets is undefined. '
        'NA marks cells with no defined comparisons. The scores use the prepared normalized name sets.</p>'
        '<p><a href="jaccard_cells.csv">Cell means and shared names</a> · '
        '<a href="jaccard_pairs.csv">All repetition pairs</a> · '
        '<a href="highest_jaccard_cells.csv">Highest-score examples</a></p><ul>'+links+'</ul>'
        '<p><a href="human_embedding_plan.json">Human embedding plan for approval</a></p>',encoding='utf8')
    print(json.dumps(validation,ensure_ascii=False))
    print(json.dumps(plan,ensure_ascii=False))
    for row in strongest[::10]:
        print(row[:9],row[9][:180])


if __name__=='__main__':
    main()
