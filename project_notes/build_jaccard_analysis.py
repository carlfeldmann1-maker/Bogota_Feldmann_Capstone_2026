"""Build the currently complete Jaccard comparisons from cached reviewed occurrences."""
import csv
import html
import json
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
FULL = True
OUT = ROOT / "outputs/semantic_signature_complete" / "jaccard" if FULL else ROOT / "outputs/jaccard_analysis"
OUT.mkdir(exist_ok=True)
def read(path):
    with (ROOT/path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))
def write(name, header, rows):
    with (OUT/name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
def score(a,b):
    return len(a & b)/len(a | b) if a or b else np.nan

base = Path("outputs/geocoding/best_fit_v1")
docs = {r["doc_id"]:r for r in read(base/"documents.csv")}
preliminary_ids=set(docs)
for r in read(Path("outputs/semantic_embeddings/document_manifest.csv")):
    if r["doc_id"] not in preliminary_ids:
        docs[r["doc_id"]]={**r,"corpus":"llm"}
full_sets=json.loads((OUT.parent/"document_sets.json").read_text(encoding="utf8"))
assert all(set(v)==set(docs) for v in full_sets.values())
sets={kind:{d:set(ids) for d,ids in v.items()} for kind,v in full_sets.items()}
done=set(docs)
configs=defaultdict(lambda:defaultdict(dict))
humans=defaultdict(list)
for d,r in docs.items():
    if r["corpus"]=="human":
        assert d in done
        group=r["human_kde_group"] if r["model_or_source"]=="Reddit" else d
        humans[group].append(d)
    else:
        cfg=(r["model_or_source"],r["temperature"],r["reasoning"])
        reps=configs[cfg][r["perspective"]]
        rep=int(r["repetition"])
        assert rep not in reps
        reps[rep]=d

source_labels=['Reddit H001','Reddit H002','Wikipedia','Wikivoyage','Wikitravel','Britannica','Colombia Travel','Reuters','Wendy Perrin',*[f'Tripadvisor {i}' for i in range(1,6)]]
groups=sorted(humans.values(),key=min)
assert [min(g) for g in groups]==[f'H{i:03}' for i in range(1,15)]
links=[]
def link(stem,label):
    links.append(f'<li>{html.escape(label)} &nbsp; <a href="{stem}.png">Figure</a> / <a href="{stem}.csv">Scores</a></li>')
for kind,collection in sets.items():
    ls=[set().union(*(collection[d] for d in g)) for g in groups]
    matrix=np.array([[score(a,b) for b in ls] for a in ls])
    assert np.allclose(matrix,matrix.T,equal_nan=True)
    stem='human_'+kind
    write(stem+'.csv',['source',*source_labels],([label,*row] for label,row in zip(source_labels,matrix)))
    fig,ax=plt.subplots(figsize=(11,9),layout='constrained')
    cmap=plt.get_cmap('Blues').copy();cmap.set_bad('#dddddd')
    im=ax.imshow(matrix,vmin=0,vmax=1,cmap=cmap)
    ax.set_xticks(range(14),source_labels,rotation=55,ha='right');ax.set_yticks(range(14),source_labels)
    for i,j in np.ndindex(matrix.shape):
        v=matrix[i,j];ax.text(j,i,'NA' if np.isnan(v) else f'{v:.2f}',ha='center',va='center',fontsize=7,color='white' if v>.55 else 'black')
    ax.set_title(f'Human sources: shared {kind}');fig.colorbar(im,ax=ax,label='Jaccard index')
    fig.savefig(OUT/(stem+'.png'),dpi=145);plt.close(fig);link(stem,'Human sources: '+kind)
audit=[];complete=[]
for cfg,perspectives in configs.items():
    assert len(perspectives)==16 and all(set(reps)==set(range(1,6)) for reps in perspectives.values())
    if any(d not in done for reps in perspectives.values() for d in reps.values()):continue
    complete.append(cfg);means=[]
    for perspective,reps in perspectives.items():
        vals=[]
        for kind,collection in sets.items():
            scores=[]
            for i,j in combinations(sorted(reps),2):
                a,b=collection[reps[i]],collection[reps[j]]
                v=score(a,b);scores.append(v)
                audit.append([*cfg,perspective,kind,i,j,reps[i],reps[j],len(a&b),len(a|b),v])
            valid=np.isfinite(scores)
            vals.extend([np.mean(np.array(scores)[valid]) if any(valid) else np.nan,sum(valid)])
        means.append([perspective,*vals])
    stem=f'llm_{len(complete):02}';title=f'{cfg[0]} (temperature {cfg[1]}, reasoning {cfg[2]})'
    write(stem+'.csv',['perspective','places_mean','places_defined_pairs','entities_mean','entities_defined_pairs'],means)
    fig,ax=plt.subplots(figsize=(12,8),layout='constrained')
    y=np.arange(16)
    for offset,idx,label in [(-.19,1,'Place names'),(.19,3,'Other named entities')]:
        vs=[r[idx] for r in means];ax.barh(y+offset,vs,.36,label=label)
        for pos,v in zip(y,vs):
            if np.isnan(v):ax.text(.01,pos+offset,'NA',va='center',fontsize=7)
    ax.set_yticks(y,[r[0] for r in means]);ax.invert_yaxis();ax.set_xlim(0,1.01);ax.set_xlabel('Mean Jaccard across iteration pairs');ax.set_title(title);ax.legend(loc='upper center',bbox_to_anchor=(.5,-.08),ncol=2)
    fig.savefig(OUT/(stem+'.png'),dpi=145);plt.close(fig);link(stem,title)
assert len(complete)==(18 if FULL else 6) and len(audit)==len(complete)*16*2*10
write('iteration_pairs.csv',['model','temperature','reasoning','perspective','kind','iteration_a','iteration_b','document_a','document_b','intersection','union','jaccard'],audit)
scope=(' Previously reviewed data and new rule-based normalization are combined. See the parent directory for the normalization audit and remaining ambiguous mentions.' if FULL else '')
(OUT/'index.html').write_text(f'<!doctype html><meta charset="utf-8"><title>Bogotá Jaccard analysis</title><style>body{{font:18px system-ui;max-width:850px;margin:45px auto}}li{{margin:12px 0}}</style><h1>Bogotá Jaccard analysis</h1><p>14 human sources and {len(complete)} complete LLM configurations. Each LLM bar compares five repetitions of one perspective. NA means both sets were empty. Means use defined pairs only. Each scores file gives the number of defined pairs.</p><ul>'+''.join(links)+'</ul><p><a href="iteration_pairs.csv">LLM pair counts and document IDs</a></p><p>Place sets use normalized place IDs before coordinate filtering, including broad regions and out-of-city places. The project register omits the target city and country. Nonspecific detections are excluded.{scope}</p>',encoding='utf8')
print('Complete:',complete,'Undefined LLM pairs:',sum(r[-2]==0 for r in audit))
