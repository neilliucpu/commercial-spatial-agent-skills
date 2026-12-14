"""Compile measured file ratios and manually reviewed camera categories.

No geometric camera calibration or population-level inference is performed.
"""
from pathlib import Path
from collections import Counter
import argparse
import json
from statistics import mean
from datetime import date

RATIOS={'1:1':1,'3:2':1.5,'2:3':2/3,'4:3':4/3,'3:4':.75,'16:9':16/9,'9:16':9/16,'4:5':.8,'5:4':1.25,'2:1':2}

def ratio_bucket(width,height):
    ratio=width/height
    label,value=min(RATIOS.items(),key=lambda item:abs(ratio/item[1]-1))
    return label if abs(ratio/value-1)<=.01 else 'custom'

def summarize(study, sector):
    index=json.loads((study/'suite-index.json').read_text(encoding='utf-8-sig'))
    notes=json.loads((study/'annotations.json').read_text(encoding='utf-8-sig'))
    if notes.get('suiteId') != index.get('suiteId') or Path(notes.get('sourceDirectory','')).resolve()!=Path(index['sourceDirectory']).resolve(): raise ValueError(f'Annotations belong to a different suite: {study}')
    labels={item['relativePath']:item for item in notes['records']}
    if len(labels)!=len(notes['records']): raise ValueError(f'Duplicate annotation path in {study}')
    if set(labels)!={item['relativePath'] for item in index['images']}: raise ValueError(f'Incomplete or foreign annotations in {study}')
    rows=[]
    for image in index['images']:
        label=labels[image['relativePath']]
        for key,allowed in [('kind',{'interior','exterior','detail','plan','moodboard','collage','other'}),('angle',{'frontal','oblique','axial','detail','unknown'}),('scale',{'wide','medium','close','unknown'})]:
            if label.get(key) not in allowed: raise ValueError(f'Invalid {key} label in {study}: {image["relativePath"]}')
        if 'profileEligible' in label and not isinstance(label['profileEligible'],bool): raise ValueError('profileEligible must be boolean')
        w,h=image['size']; ratio=w/h
        rows.append({**image,**label,'widthHeightRatio':ratio,'orientation':'square' if abs(ratio-1)<=.01 else 'landscape' if ratio>1 else 'portrait','ratioBucketWithinOnePercent':ratio_bucket(w,h)})
    space=[row for row in rows if row['kind']=='interior']
    indoor=[row for row in rows if row['kind'] in ('interior','detail')]
    eligible=[row for row in indoor if row.get('profileEligible',True)]
    eligible_space=[row for row in space if row.get('profileEligible',True)]
    counts=lambda seq,key:dict(Counter(row[key] for row in seq))
    summary={'suiteId':index['suiteId'],'sector':sector,'sourceDirectory':index['sourceDirectory'],'indexedFiles':len(rows),'kindCounts':counts(rows,'kind'),'indoorSingleImageCount':len(indoor),'interiorSpaceViewCount':len(space),'orientationIndoor':counts(indoor,'orientation'),'aspectRatioIndoor':counts(indoor,'ratioBucketWithinOnePercent'),'angleSpaceViews':counts(space,'angle'),'scaleIndoor':counts(indoor,'scale'),'profileEligibleCount':len(eligible),'excludedFromProfile':[{'relativePath':row['relativePath'],'reason':row.get('profileExclusionReason','explicit_review_exclusion')} for row in indoor if not row.get('profileEligible',True)],'orientationProfile':counts(eligible,'orientation'),'aspectRatioProfile':counts(eligible,'ratioBucketWithinOnePercent'),'angleProfileSpaceViews':counts(eligible_space,'angle'),'scaleProfile':counts(eligible,'scale'),'imageRecords':rows,'interpretation':'Ratios measured from EXIF-oriented file raster; angle and scale are manually reviewed visual categories. No focal length or camera height calibration.'}
    return summary

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--study',action='append',required=True,help='sector=path to indexed and annotated project')
    parser.add_argument('--output',required=True)
    parser.add_argument('--review-date',default=date.today().isoformat())
    args=parser.parse_args()
    suites=[summarize(Path(item.split('=',1)[1]).resolve(),item.split('=',1)[0]) for item in args.study]
    pooled={}
    for field in ('kindCounts','orientationIndoor','aspectRatioIndoor','angleSpaceViews','scaleIndoor','orientationProfile','aspectRatioProfile','angleProfileSpaceViews','scaleProfile'):
        counter=Counter()
        for suite in suites: counter.update(suite[field])
        pooled[field]=dict(counter)
    balanced={}
    for field in ('orientationProfile','aspectRatioProfile','angleProfileSpaceViews','scaleProfile'):
        keys=set().union(*(suite[field].keys() for suite in suites))
        usable=[suite for suite in suites if sum(suite[field].values())]
        balanced[field]={key:mean(suite[field].get(key,0)/sum(suite[field].values()) for suite in usable) for key in sorted(keys)} if usable else {}
    date.fromisoformat(args.review_date)
    document={'schemaVersion':1,'reviewDate':args.review_date,'suiteCount':len(suites),'indexedFiles':sum(s['indexedFiles'] for s in suites),'pooled':pooled,'equalSuiteMeanProportions':balanced,'suites':suites,'limitations':['Purposive reference sample, not the entire local reference library or industry trend statistics.','One project per sector cannot establish sector-wide camera norms.','Pooled image counts overweight projects with more images; equal-suite proportions are also supplied.','Photographic appearance and directory labels do not prove render method, award, year or original focal length.','File aspect ratio may include editorial crop; diagrams, moodboards and collages are excluded from indoor camera counts.','No exact camera height, focal length, FOV, sensor or scene dimensions are inferred from uncalibrated pictures.']}
    output=Path(args.output); output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('x',encoding='utf-8') as stream: json.dump(document,stream,ensure_ascii=False,indent=2)
    print(json.dumps({key:document[key] for key in ('suiteCount','indexedFiles','pooled')},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
