import fs from 'node:fs';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';

const finite=n=>typeof n==='number'&&Number.isFinite(n),array=(a,n)=>Array.isArray(a)&&a.length===n&&a.every(finite);
const norm=a=>{const l=Math.hypot(...a);if(!l)throw Error('Zero direction');return a.map(v=>v/l);};
const dot=(a,b)=>a.reduce((s,v,i)=>s+v*b[i],0),sub=(a,b)=>a.map((v,i)=>v-b[i]);
const center=o=>[o.pose.position[0],o.pose.position[2]];
const angle=(a,b,parallel=false)=>{let d=dot(norm(a),norm(b));if(parallel)d=Math.abs(d);return Math.acos(Math.max(-1,Math.min(1,d)))*180/Math.PI;};

export function overlapConvex(a,b,tolerance=0){
 for(const shape of [a,b])for(let i=0;i<shape.length;i++){
  const p=shape[i],q=shape[(i+1)%shape.length],raw=[q[1]-p[1],p[0]-q[0]];if(Math.hypot(...raw)<1e-10)continue;
  const axis=norm(raw),aa=a.map(p=>dot(p,axis)),bb=b.map(p=>dot(p,axis));
  if(Math.min(Math.max(...aa),Math.max(...bb))-Math.max(Math.min(...aa),Math.min(...bb))<=tolerance)return false;
 }
 return true;
}

export function classifyMove(node,proposal,limit=.20){
 if(node.locked||node.frozen)return {action:'blocked',reason:'explicitly_frozen',id:node.id};
 const b=node.baselinePose,p=proposal.position,w=node.bounds?.width,d=node.bounds?.depth;
 if(!array(b?.position,3)||!array(p,3)||!finite(b.yaw)||!finite(w)||!finite(d)||w<=0||d<=0)return {action:'blocked',reason:'baseline_or_dimensions_not_measured',id:node.id};
 const dx=p[0]-b.position[0],dz=p[2]-b.position[2],c=Math.cos(b.yaw),s=Math.sin(b.yaw);
 const du=dx*c-dz*s,dv=dx*s+dz*c,rho=Math.hypot(du/w,dv/d);
 const exceptional=proposal.changesDimensions||proposal.changesPurpose||proposal.crossesRoom||proposal.breaksHardConstraint||Math.abs(p[1]-b.position[1])>1e-6;
 return {id:node.id,action:exceptional||rho>limit+1e-9?'review':'auto',rho,limit,deltaMetres:[dx,p[1]-b.position[1],dz],localDelta:[du,dv],reason:exceptional?'scope_or_constraint_change':rho>limit+1e-9?'over_cumulative_20_percent':'within_authorized_cumulative_limit'};
}

export function deriveAnchorPlacement(objects,relation){
 const target=objects.find(o=>o.id===relation.targetId);if(!target)throw Error('Missing placement target '+relation.targetId);
 const p=target.anchors?.[relation.targetAnchor],moving=relation.movingLocalAnchor;
 if(!array(p,2)||!array(moving,2)||!array(relation.direction,2)||!finite(relation.gap)||!finite(relation.yaw))throw Error('Unmeasured placement anchor');
 const n=norm(relation.direction),c=Math.cos(relation.yaw),s=Math.sin(relation.yaw),offset=[moving[0]*c+moving[1]*s,-moving[0]*s+moving[1]*c];
 return {position:[p[0]+n[0]*relation.gap-offset[0],relation.y??0,p[1]+n[1]*relation.gap-offset[1]],yaw:relation.yaw,targetId:target.id,targetRevision:target.revision,targetAnchor:relation.targetAnchor};
}

export function validateGraph(doc,{verifyFiles=false}={}){
 const errors=[],unmeasured=[],checks=[],moves=[],objects=doc.objects||[],relations=doc.relations||[],assets=doc.assets||[],materials=doc.materials||[];
 const fail=(issue,data={})=>errors.push({issue,...data});
 if(doc.unit!=='m'||doc.axis!=='Y-up/XZ')fail('unit_or_axis_not_normalized');
 function index(list,kind){const map=new Map();for(const item of list){if(!item?.id||map.has(item.id))fail('missing_or_duplicate_id',{kind,id:item?.id});else map.set(item.id,item);}return map;}
 const nodes=index(objects,'object'),assetMap=index(assets,'asset'),materialMap=index(materials,'material');index(relations,'relation');
 const physical=o=>o.physical!==false&&!o.disabled&&!['shadowDecal','label','helper','renderBatch'].includes(o.role);
 for(const o of objects){
  if(!array(o.pose?.position,3)||!finite(o.pose?.yaw))fail('invalid_pose',{id:o.id});
  if(physical(o)&&(!Array.isArray(o.footprint)||o.footprint.length<3||o.footprint.some(p=>!array(p,2))||!array(o.yRange,2)||o.yRange[1]<o.yRange[0]))fail('unmeasured_physical_envelope',{id:o.id});
  if(o.footprint?.length>=3){const turns=[];for(let i=0;i<o.footprint.length;i++){const a=o.footprint[i],b=o.footprint[(i+1)%o.footprint.length],c=o.footprint[(i+2)%o.footprint.length];if(!array(a,2)||!array(b,2)||!array(c,2))continue;const k=(b[0]-a[0])*(c[1]-b[1])-(b[1]-a[1])*(c[0]-b[0]);if(Math.abs(k)>1e-10)turns.push(Math.sign(k));}if(!turns.length||turns.some(t=>t!==turns[0]))fail('invalid_or_nonconvex_footprint',{id:o.id});}
  if(o.envelopeRevision!==undefined&&o.envelopeRevision!==o.revision)fail('stale_envelope',{id:o.id});
  if(o.parentId&&!nodes.has(o.parentId))fail('missing_parent',{id:o.id,parentId:o.parentId});
  for(const [slot,id]of Object.entries(o.materialBindings||{}))if(!materialMap.has(id))fail('missing_material_binding',{id:o.id,slot,materialId:id});
  if(o.kind==='luminaire'){
   const target=nodes.get(o.targetId);if(!target)fail('missing_light_target',{id:o.id,targetId:o.targetId});
   if(o.evaluatedTargetRevision!==undefined&&target?.revision!==o.evaluatedTargetRevision)fail('stale_light_target',{id:o.id});
   for(const member of [...(o.bodyIds||[]),...(o.emitterIds||[]),...(o.lightIds||[])])if(!nodes.has(member)||nodes.get(member).parentId!==o.id)fail('split_or_missing_luminaire_member',{id:o.id,member});
   if(!o.bodyIds?.length||!o.emitterIds?.length||!o.lightIds?.length)fail('incomplete_luminaire',{id:o.id});
   if(finite(o.maxLights)&&(o.lightIds||[]).length>o.maxLights)fail('light_source_budget',{id:o.id});
   for(const id of o.lightIds||[]){const light=nodes.get(id);if(light?.lightType==='RectAreaLight'&&light.castShadow)fail('unsupported_rect_area_shadows',{id});}
  }
 }
 for(const m of materials)for(const map of m.maps||[]){
  if(!assetMap.has(map.assetId))fail('missing_map_asset',{materialId:m.id,assetId:map.assetId});
  if(['baseColor','emissive'].includes(map.semantic)&&!['sRGB','Linear-sRGB'].includes(map.colorSpace))fail('unconfirmed_color_map_encoding',{materialId:m.id,semantic:map.semantic});
  if(['normal','roughness','metalness','ao','height'].includes(map.semantic)&&map.colorSpace!=='data')fail('data_map_color_transform',{materialId:m.id,semantic:map.semantic});
 }
 for(const asset of assets){
  if(asset.kind==='hdr'||asset.kind==='exr'){
   if(asset.sourceKind==='synthetic')fail('synthetic_hdri',{assetId:asset.id});
   if(asset.sourceSha256&&asset.currentSha256&&asset.sourceSha256.toLowerCase()!==asset.currentSha256.toLowerCase())fail('modified_original_hdri',{assetId:asset.id});
   if(!asset.sourceVerification?.headerVerified||!asset.sourceVerification?.dynamicRangeVerified)unmeasured.push({assetId:asset.id,issue:'hdri_metadata_or_dynamic_range_unverified'});
  }
  if(verifyFiles){try{if(!asset.path)throw Error('Missing path');const data=fs.readFileSync(asset.path),actual=crypto.createHash('sha256').update(data).digest('hex');checks.push({assetId:asset.id,fileReadable:true,sha256:actual});const expected=asset.sourceSha256||asset.currentSha256;if(expected&&actual!==expected.toLowerCase())fail('asset_checksum_mismatch',{assetId:asset.id,actual});}catch(e){fail('asset_unreadable',{assetId:asset.id,message:e.message});}}
  else if(asset.path)unmeasured.push({assetId:asset.id,issue:'file_bytes_not_read_this_run'});
 }
 for(const slot of ['lightingAssetId','reflectionAssetId','backgroundAssetId'])if(doc.environment?.[slot]&&!assetMap.has(doc.environment[slot]))fail('missing_environment_asset',{slot,id:doc.environment[slot]});
 if(doc.pipeline){if(doc.pipeline.toneMappingPasses!==1||doc.pipeline.outputEncodingPasses!==1)fail('display_transform_count');if(doc.pipeline.lut?.enabled&&!doc.pipeline.lut.inputSpace)fail('unknown_lut_input_space');}
 // Directional dependency edges only; symmetric geometric constraints are not graph edges.
 const visited=new Set(),inPath=new Set();function visit(id){if(inPath.has(id)){fail('dependency_cycle',{id});return;}if(visited.has(id))return;inPath.add(id);for(const dep of nodes.get(id)?.dependsOn||[]){if(!nodes.has(dep))fail('missing_dependency',{id,dependency:dep});else visit(dep);}inPath.delete(id);visited.add(id);}for(const id of nodes.keys())visit(id);
 const get=id=>{if(!nodes.has(id))throw Error('Missing object '+id);return nodes.get(id);};
 const point=ref=>{const o=get(ref.id),p=o.anchors?.[ref.anchor];if(!array(p,2))throw Error('Missing measured anchor '+ref.id+'.'+ref.anchor);return p;};
 for(const r of relations){try{
  let actual,pass=true;
  if(r.type==='gap'){
   actual=dot(sub(point(r.to),point(r.from)),norm(r.axis));
   const hasMin=Object.hasOwn(r,'min'),hasMax=Object.hasOwn(r,'max');
   if((hasMin&&!finite(r.min))||(hasMax&&!finite(r.max))||(hasMin&&hasMax&&r.min>r.max)){
    checks.push({id:r.id,type:r.type,actual,pass:false});
    fail('invalid_gap_bounds',{id:r.id,type:r.type,actual,min:r.min,max:r.max,source:r.source});
    continue;
   }
   pass=(!hasMin||actual>=r.min-(r.tolerance??.003))&&(!hasMax||actual<=r.max+(r.tolerance??.003));
  }
  else if(r.type==='collision'){const a=get(r.from),b=get(r.to);actual=Math.min(a.yRange[1],b.yRange[1])-Math.max(a.yRange[0],b.yRange[0])>0&&overlapConvex(a.footprint,b.footprint,r.tolerance??.003);pass=!actual;}
  else if(r.type==='facing'){const a=get(r.from),b=get(r.to);actual=angle(a.front,sub(center(b),center(a)));pass=actual<=(r.maxDegrees??1);}
  else if(r.type==='parallel'){actual=angle(get(r.from).axis,get(r.to).axis,true);pass=actual<=(r.maxDegrees??1);}
  else if(r.type==='seatEntry'){
   const seat=get(r.from),front=norm(seat.front),side=[front[1],-front[0]],p=center(seat),depth=r.depth??.50,width=r.width??.60;
   const extent=Math.max(...seat.footprint.map(v=>dot(sub(v,p),front))),c=[p[0]+front[0]*(extent+depth/2),p[1]+front[1]*(extent+depth/2)];
   const rect=[[-1,-1],[1,-1],[1,1],[-1,1]].map(([u,v])=>[c[0]+side[0]*u*width/2+front[0]*v*depth/2,c[1]+side[1]*u*width/2+front[1]*v*depth/2]);
   const list=r.obstacleIds?r.obstacleIds.map(get):objects.filter(o=>o.id!==seat.id&&physical(o));
   const low=r.yMin??seat.yRange[0],high=r.yMax??low+1.2;
   actual=list.filter(o=>physical(o)&&o.id!==seat.id&&Math.min(high,o.yRange[1])-Math.max(low,o.yRange[0])>0&&overlapConvex(rect,o.footprint,r.tolerance??.003)).map(o=>o.id);pass=actual.length===0;
  }else{fail('unsupported_relation',{id:r.id,type:r.type});continue;}
  checks.push({id:r.id,type:r.type,actual,pass});if(!pass)fail('relation_failed',{id:r.id,type:r.type,actual,min:r.min,max:r.max,source:r.source});
 }catch(e){fail('unresolved_relation',{id:r.id,message:e.message});}}
 for(const proposal of doc.proposals||[]){const node=nodes.get(proposal.id);if(!node){fail('missing_proposed_object',{id:proposal.id});continue;}moves.push(classifyMove(node,proposal,doc.movePolicy?.limit??.20));}
 return {pass:errors.length===0,fullyMeasured:unmeasured.length===0,decisionRequired:moves.some(m=>m.action!=='auto'),errors,unmeasured,checks,moves,method:'Read-only normalized scene contract; convex SAT and measured edge anchors. Native host extraction and visual acceptance are separate.'};
}

// Node resolves the module URL through Windows junctions, but argv may keep the link.
const isMain = import.meta.main ?? (process.argv[1] && fs.existsSync(process.argv[1]) &&
  fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url)));
if (isMain) {
 const input=process.argv[2];if(!input){console.error('Usage: node validate-relations.mjs scene-relations.json [--files]');process.exitCode=2;}
 else{try{const report=validateGraph(JSON.parse(fs.readFileSync(input,'utf8')),{verifyFiles:process.argv.includes('--files')});console.log(JSON.stringify(report,null,2));if(!report.pass)process.exitCode=1;}catch(e){console.error(e.message);process.exitCode=2;}}
}
