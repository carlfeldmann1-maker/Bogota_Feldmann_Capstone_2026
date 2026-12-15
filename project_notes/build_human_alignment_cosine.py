"""Compute human alignment cosine outputs from saved vectors, without network access."""
import json
from collections import defaultdict

import numpy as np
from build_human_alignment_jaccard import OUT, SEMANTIC, VECTORS, MODEL, read, write, json_save, plt


def unit(vector):
    assert vector.shape==(3072,) and np.isfinite(vector).all()
    norm=np.linalg.norm(vector)
    assert norm>0
    return vector/norm


def load(path):
    return unit(np.load(path,allow_pickle=False).astype(np.float64))


def draw(matrix, labels_x, labels_y, title, path):
    figure,axis=plt.subplots(figsize=(13,9),layout='constrained')
    bottom=min(0,float(matrix.min()))
    image=axis.imshow(matrix,vmin=bottom,vmax=1,cmap='viridis',aspect='auto')
    axis.set_xticks(range(len(labels_x)),labels_x,rotation=55,ha='right',fontsize=8)
    axis.set_yticks(range(len(labels_y)),labels_y,fontsize=8)
    for i,j in np.ndindex(matrix.shape):
        score=matrix[i,j]
        axis.text(j,i,f'{score:.2f}',ha='center',va='center',fontsize=7,
                  color='black' if score>.65 else 'white')
    axis.set_title(title)
    figure.colorbar(image,ax=axis,label='Cosine similarity',shrink=.8)
    figure.savefig(path,dpi=140)
    plt.close(figure)


def main():
    humans=read(SEMANTIC/'human_embedding_inputs.csv')
    chunks=read(OUT/'human_embedding_chunks.csv')
    manifest=read(VECTORS/'document_manifest.csv')
    chunks_by_doc=defaultdict(list)
    for r in chunks:
        chunks_by_doc[r['doc_id']].append(r)
    human_matrix=np.stack([unit(np.average(
        np.stack([load(OUT/'human_embedding_chunks'/(r['text_sha256']+'.npy')) for r in chunks_by_doc[d['doc_id']]]),
        axis=0,weights=[int(r['words']) for r in chunks_by_doc[d['doc_id']]])) for d in humans])
    assert human_matrix.shape==(14,3072)
    np.save(OUT/'human_embeddings.npy',human_matrix)
    labels=[r['label'] for r in humans]
    hh=np.clip(human_matrix@human_matrix.T,-1,1)
    np.fill_diagonal(hh,1.0)
    assert np.allclose(hh,hh.T)
    write(OUT/'human_cosine.csv',['source',*labels],([label,*values] for label,values in zip(labels,hh)))
    draw(hh,labels,labels,'Bogotá human–human full-text cosine similarity',OUT/'human_cosine.png')
    cache={}
    groups=defaultdict(list)
    configs=[]
    perspectives=[]
    for row in manifest:
        cfg=(row['model_or_source'],row['temperature'],row['reasoning'])
        perspective=row['perspective']
        if cfg not in configs:configs.append(cfg)
        if perspective not in perspectives:perspectives.append(perspective)
        key=row['input_sha256']
        if key not in cache:cache[key]=load(VECTORS/MODEL/(key+'.npy'))
        groups[cfg,perspective].append((int(row['repetition']),row['doc_id'],cache[key]))
    assert len(configs)==18 and len(perspectives)==16
    folder=OUT/'ai_human_cosine'
    folder.mkdir(exist_ok=True)
    config_labels=[f'{m} · T={t}, R={r}' for m,t,r in configs]
    cells=[]
    pairs=[]
    links=[]
    jaccard={}
    for row in read(OUT/'jaccard_cells.csv'):
        key=(row['perspective'],row['model'],row['temperature'],row['reasoning'],row['human_doc_id'])
        jaccard.setdefault(key,{})[row['kind']]=float(row['mean_jaccard']) if row['mean_jaccard'] else None
    for p_index,perspective in enumerate(perspectives,1):
        heatmap=np.empty((18,14))
        for i,cfg in enumerate(configs):
            group=sorted(groups[cfg,perspective],key=lambda item:item[0])
            assert [r[0] for r in group]==list(range(1,6))
            scores=np.clip(np.stack([vector for _,_,vector in group])@human_matrix.T,-1,1)
            heatmap[i]=scores.mean(axis=0)
            for j,human in enumerate(humans):
                h=human['doc_id']
                key=(perspective,*cfg,h)
                js=jaccard[key]
                cells.append([*key,human['label'],heatmap[i,j],js['places'],js['entities']])
                for k,(rep,doc,_) in enumerate(group):
                    pairs.append([*key,human['label'],rep,doc,scores[k,j]])
        stem=folder/f'{p_index:02d}'
        write(stem.with_suffix('.csv'),['configuration',*labels],
              ([label,*values] for label,values in zip(config_labels,heatmap)))
        draw(heatmap,labels,config_labels,'Bogotá AI–human full-text cosine similarity\n'+perspective,stem.with_suffix('.png'))
        uri=stem.relative_to(OUT).as_posix()
        import html
        links.append(f'<li>{html.escape(perspective)} · <a href="{uri}.png">Heatmap</a> / <a href="{uri}.csv">Scores</a></li>')
    assert len(cells)==4032 and len(pairs)==20160
    fields=['perspective','model','temperature','reasoning','human_doc_id','human_source']
    write(OUT/'alignment_cells_combined.csv',fields+['mean_cosine','place_jaccard','named_entity_jaccard'],cells)
    write(OUT/'cosine_pairs.csv',fields+['repetition','llm_doc_id','cosine'],pairs)
    plan=json.loads((OUT/'human_embedding_plan.json').read_text(encoding='utf8'))
    token_total=plan['embedding_input_tokens']
    best=max(cells,key=lambda r:r[6])
    hp=max((hh[i,j],labels[i],labels[j]) for i in range(len(humans)) for j in range(i+1,len(humans)))
    json_save(OUT/'cosine_validation.json',{'embedding_model':MODEL,'requests':plan['api_requests_made'],'chunks':len(chunks),
                    'embedding_input_tokens':token_total,'human_vectors':14,'llm_vectors_used':1440,
                    'ai_human_heatmaps':16,'human_human_heatmaps':1,'ai_human_cells':len(cells),
                    'ai_human_pairs':len(pairs),'best_ai_human_cell':dict(zip(fields+['mean_cosine','place_jaccard','named_entity_jaccard'],best)),
                    'best_human_pair':list(hp)})
    index=OUT/'index.html'
    earlier=index.read_text(encoding='utf8')
    earlier=earlier.split('<h2>Full-text cosine similarity</h2>')[0]
    index.write_text(earlier+'<h2>Full-text cosine similarity</h2>'
        '<p><a href="human_cosine.png">Human–human heatmap</a> / <a href="human_cosine.csv">Scores</a></p>'
        '<p><a href="alignment_cells_combined.csv">All AI–human cells with both Jaccard scores</a> · '
        '<a href="cosine_pairs.csv">All cosine repetition pairs</a></p><ul>'+''.join(links)+'</ul>',encoding='utf8')
    print((OUT/'cosine_validation.json').read_text(encoding='utf8'))


if __name__=='__main__':
    main()
