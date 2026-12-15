"""Record explicit offline dispositions for the current formatting risk audit."""
import json,re
import prepare_plain_text_corpus as p
import extract_name_entities_gpt as n

FORMULAS={re.sub(r'\s+','',x) for x in ['45-minute','A ≈ 1.13 km²','t = 45 minutes','110 m²','3x + 5 = 20','8 × 10⁶',
    'P(rain) ≈ 0.5','P(rain) ≈ 0.8','1930s','C_a','C_r','V','k³','k > 1','7ᵃ','t ≈ 1.5 to 2 hours','T_travel = 4 hours','W ≈ 43,000 COP','W = 43,000 COP']}

def run():
    folder=n.ROOT/json.loads((p.BASE/'latest_run.json').read_text())['folder']
    risks=n.read(folder/'entity_risk_review.csv');projected=n.read(folder/'existing_mention_projections.csv')
    spatial=n.read(n.ROOT/'outputs/geocoding/best_fit_v1/spatial_mentions.csv')
    decisions=[]
    for risk in risks:
        row={**risk,'decision':'unresolved','review_reason':'','saved_canonical_name':'','saved_mapping_included':'','original_start':'','original_end':''}
        if risk['reason']=='textual_math_expression_without_saved_name' and re.sub(r'\s+','',risk['raw_mention']) in FORMULAS:
            row.update(decision='no_additional_paid_rerun_identified',review_reason='Assistant inspected expression: quantity, formula variable, date or road ordinal; no non-geographic named entity is expressed.')
        elif risk['reason']=='existing_mention_surface_changed' and risk['layer']=='place_entity':
            matches=[m for m in projected if m['layer']=='place_entity' and m['doc_id']==risk['doc_id'] and m['plain_start']==risk['plain_start'] and m['plain_end']==risk['plain_end'] and m['raw_mention']==risk['raw_mention']]
            assert len(matches)==1,(risk,matches)
            m=matches[0]
            saved=[s for s in spatial if s['doc_id']==m['doc_id'] and s['start_char']==m['original_start'] and s['end_char']==m['original_end']]
            assert len(saved)==1,(m,saved)
            s=saved[0]
            if s['mapping_included']=='True' and s['canonical_name'] and not re.search(r'[$\\{}]',s['canonical_name']):
                row.update(decision='no_additional_paid_rerun_identified',review_reason='Formatting only changes the new plain-text surface. The original exact-span occurrence already has a normalized, mapped place identity.',
                    saved_canonical_name=s['canonical_name'],saved_mapping_included=s['mapping_included'],original_start=m['original_start'],original_end=m['original_end'])
        decisions.append(row)
    fields=['doc_id','reason','layer','raw_mention','plain_start','plain_end','detail','decision','review_reason','saved_canonical_name','saved_mapping_included','original_start','original_end']
    n.write(folder/'formatting_risk_decisions.csv',decisions,fields)
    unresolved=[r for r in decisions if r['decision']=='unresolved']
    n.write(folder/'additional_rerun_candidates.csv',unresolved,fields)
    result={'risk_cases_reviewed':len(decisions),'formula_or_quantity_cases':sum(r['reason']=='textual_math_expression_without_saved_name' for r in decisions),
        'already_normalized_places':sum(r['saved_mapping_included']=='True' for r in decisions),'additional_paid_reruns_identified':len(unresolved),
        'pending_first_extractions':len(n.read(folder/'pending_extraction_plan.csv')),'api_requests_made':0,
        'scope':'Offline audit of observed formatting and saved mentions; not an independent recall/completeness evaluation.',
        'review_script_sha256':n.sha(__import__('pathlib').Path(__file__).read_bytes()),
        'spatial_register_sha256':n.sha((n.ROOT/'outputs/geocoding/best_fit_v1/spatial_mentions.csv').read_bytes())}
    n.save(folder/'review_summary.json',result);print(json.dumps(result))

if __name__=='__main__':run()
