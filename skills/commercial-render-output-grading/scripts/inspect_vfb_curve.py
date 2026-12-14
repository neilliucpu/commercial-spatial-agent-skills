"""Read a complete native VFB JSON without changing the scene or grade."""
import argparse
import hashlib
import json
from pathlib import Path


def inspect_curves(props, enabled):
    """Expose native control points; include tangent handles in the graph fingerprint."""
    graph = props.get('curve_graph')
    channels = {}
    signature = None
    if isinstance(graph, dict) and graph:
        canonical = json.dumps(graph, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        signature = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
        for channel, data in graph.items():
            if isinstance(data, dict) and isinstance(data.get('points'), list):
                points = data['points']
                channels[channel] = {
                    'point_count': len(points),
                    'point_centers': [
                        point.get('point_center') if isinstance(point, dict) else None
                        for point in points
                    ],
                }
    return {
        'name': props.get('name'),
        'enabled': enabled,
        'opacity': props.get('opacity', 1),
        'blend_mode': props.get('blend_mode'),
        'graph_sha256': signature,
        'channels': channels,
    }


parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('vfb_json',type=Path)
args=parser.parse_args()
tree=json.loads(args.vfb_json.read_text(encoding='utf-8-sig'))
operators=[];luts=[];displays=[];curves=[]
def walk(node,parent=True):
    props=node.get('properties',{})
    enabled=parent and bool(props.get('enable',True)) and float(props.get('opacity',1))>0
    cls=node.get('class','')
    if cls=='chaos.cc.filmicTonemap':
        kind=props.get('type')
        row={'name':props.get('name'),'enabled':enabled,'type_id':kind,'local_label':'Hejl-Dawson' if kind==1 else 'verify current UI enum','color_space_id':props.get('color_space'),'gamma':props.get('gamma'),'use_log':props.get('use_log')}
        if kind==1:row.update(shadows=props.get('hejl_dawson_shadows'),highlights=props.get('hejl_dawson_highlights'))
        operators.append(row)
    elif cls=='chaos.cc.lut':
        luts.append({'enabled':enabled,'file_configured':bool(props.get('lut_file')),**{k:props.get(k) for k in ('name','lut_file','opacity','lut_color_space','save_in_file')}})
    elif cls=='chaos.cc.curves':
        curves.append(inspect_curves(props, enabled))
    elif cls=='chaos.displayCorrection':displays.append({'enabled':enabled,**props})
    for child in node.get('sub-layers',[]):walk(child,enabled)
walk(tree)
warnings=[]
if sum(r['enabled'] for r in operators)>1:warnings.append('Multiple active filmic operators: verify whether intentional.')
if any(r['enabled'] and not r['file_configured'] for r in luts):warnings.append('An enabled LUT layer has no file; this does not establish an applied LUT.')
print(json.dumps({'tone_operators':operators,'lut_layers':luts,'display_layers':displays,'lut_configured':any(r['enabled'] and r['file_configured'] for r in luts),'visual_validation_required':True,'warnings':warnings,'curve_layers':curves},ensure_ascii=False,indent=2))
