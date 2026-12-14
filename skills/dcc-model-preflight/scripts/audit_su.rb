# encoding: UTF-8
# Load in SketchUp's Ruby console and run DCCModelPreflightSU.export(Sketchup.active_model, output_folder).
require 'json'
require 'digest'
require 'fileutils'

module DCCModelPreflightSU
  module_function
  def sha(path)
    Digest::SHA256.file(path).hexdigest
  end
  def point_mm(point)
    point.to_a.map { |n| n.to_mm.round(5) }
  end
  def matrix(transform)
    original=transform.to_a
    (0...16).map do |i|
      value=original[(i%4)*4+i/4]
      normalized=([3,7,11].include?(i) ? value*25.4 : value).round(9)
      normalized.zero? ? 0.0 : normalized
    end
  end
  def visible_layer?(layer)
    item=layer
    while item
      return false unless item.visible?
      item=item.respond_to?(:folder) ? item.folder : nil
    end
    true
  end
  def organization_raw_tags(entities,default_tag)
    entities.each_with_object([]) do |entity,violations|
      kind=case entity
           when Sketchup::Edge then 'edge'
           when Sketchup::Face then 'face'
           else next
           end
      next if entity.layer==default_tag
      violations << {entity:entity.persistent_id.to_s,kind:kind,tag:entity.layer.name}
    end
  end
  def organization_page_tags(model,page)
    # Page#layers holds inversions of each Tag's default, including default-hidden Tags made visible.
    inversions=page.layers if page.use_hidden_layers?
    hidden_folders=page.layer_folders if inversions && page.respond_to?(:layer_folders)
    model.layers.to_h do |layer|
      shown=nil
      if inversions
        default_hidden=(layer.page_behavior & LAYER_HIDDEN_BY_DEFAULT)!=0
        shown=default_hidden==inversions.include?(layer)
        folder=layer.respond_to?(:folder) ? layer.folder : nil
        while shown && folder
          shown=hidden_folders ? !hidden_folders.include?(folder) : nil
          folder=folder.folder
        end
      end
      [layer.name,shown]
    end
  end
  def organization_contexts(model,nodes,entities_by_path)
    model.pages.each_with_object({}) do |page,contexts|
      tags=organization_page_tags(model,page)
      hidden_objects=page.respond_to?(:use_hidden_objects?) ? page.use_hidden_objects? : nil
      hidden_geometry=page.respond_to?(:use_hidden_geometry?) ? page.use_hidden_geometry? : nil
      viewport={}
      nodes.each do |path,node|
        # The native per-element getter queries nested instance visibility as well as root instances.
        explicit=hidden_objects ? page.get_drawingelement_visibility(entities_by_path.fetch(path)) : nil
        ancestors=node[:parent] ? viewport.fetch(node[:parent]) : true
        contributions=[ancestors,tags.fetch(node[:tag]),explicit]
        viewport[path]=contributions.include?(false) ? false : contributions.all? ? true : nil
      end
      context_key=page.name
      context_key=[context_key,page.persistent_id].join('/') if contexts.key?(context_key)
      contexts[context_key]={name:page.name,tags:tags,viewport:viewport,
        saved:{tags:page.use_hidden_layers?,hidden_objects:hidden_objects,hidden_geometry:hidden_geometry}}
    end
  end
  def texture_info(material,folder)
    tex=material.texture
    return [] unless tex
    name=File.basename(tex.filename.tr('\\','/')).gsub(/[<>:"|?*]/,'_')
    name="texture.png" if name.empty?
    target=File.join(folder,"#{material.persistent_id}_#{name}")
    written=tex.write(target)
    [{path:written ? target : tex.filename,sha256:written && File.file?(target) ? sha(target) : nil,
      original_path:tex.filename,embedded:!!written,width_mm:tex.width.to_mm,height_mm:tex.height.to_mm}]
  end
  def write_mesh(path,faces)
    File.open(path,'wb') do |io|
      faces.each do |face|
        mesh=face.mesh(0)
        triangles=mesh.polygons.flat_map do |polygon|
          ids=polygon.map(&:abs)
          (1...ids.size-1).map { |j| [ids[0],ids[j],ids[j+1]].flat_map { |k| point_mm(mesh.point_at(k)) } }
        end
        io.write([face.persistent_id,(!face.hidden? && visible_layer?(face.layer)) ? 1 : 0,triangles.size].pack('q<l<l<'))
        io.write(triangles.flatten.pack('e*'))
      end
    end
  end
  def finish_vector(frame, point)
    (0...3).map { |row| 3.times.sum { |column| frame[4*row+column]*point[column] } }
  end

  def finish_project(frame, point)
    finish_vector(frame, point).each_with_index.map { |value, i| value+frame[4*i+3] }
  end

  def finish_unproject(frame, point)
    delta=(0...3).map { |i| point[i]-frame[4*i+3] }
    (0...3).map { |i| 3.times.sum { |j| frame[4*j+i]*delta[j] } }
  end

  def finish_edge_data(edge, world, frame)
    {pid:edge.persistent_id,
      points_mm:[edge.start,edge.end].map { |vertex| finish_project(frame,point_mm(vertex.position.transform(world))) },
      face_pids:edge.faces.map(&:persistent_id)}
  end

  def finish_direction(surface, member)
    coordinates=member.fetch('points_st_mm')
    plane=surface.fetch('plane')
    delta=coordinates.last.zip(coordinates.first).map { |a,b| a-b }
    s_axis=plane.fetch('axis_s')
    t_axis=plane.fetch('axis_t')
    (0...3).map { |i| s_axis[i]*delta[0]+t_axis[i]*delta[1] }
  end

  def finish_pick_edge(rows, direction, station_mm)
    return nil unless rows.length==1
    edge,data=rows.first
    start,finish=data.fetch(:points_mm)
    delta=finish.zip(start).map { |a,b| a-b }
    if delta.zip(direction).sum { |a,b| a*b }<0
      start=finish
      delta=delta.map { |value| -value }
    end
    length=Math.sqrt(delta.sum { |value| value*value })
    return nil unless length>0 && station_mm>=0 && station_mm<=length+1e-5
    fraction=[station_mm,length].min/length
    [edge,start.zip(delta).map { |value,step| value+fraction*step }]
  end

  def finish_witness(spec, member, surface, edges, world, frame, textures)
    lip=spec.fetch('lip')
    other={'lip_a'=>'lip_b','lip_b'=>'lip_a'}.fetch(lip)
    direction=finish_direction(surface,member)
    return nil if direction.all?(&:zero?)
    station=spec.fetch('station_mm')
    selected=finish_pick_edge(edges.fetch(lip),direction,station)
    mate=finish_pick_edge(edges.fetch(other),direction,station)
    return nil unless selected && mate
    edge,anchor=selected
    outward=anchor.zip(mate.last).map { |a,b| a-b }
    width=Math.sqrt(outward.sum { |value| value*value })
    return nil unless width>0
    distance=spec.fetch('inset_mm')/width
    project_point=anchor.zip(outward).map { |value,delta| value+distance*delta }
    return nil unless world.xaxis.cross(world.yaxis).dot(world.zaxis)>0.0
    inverse=world.inverse
    local=Geom::Point3d.new(finish_unproject(frame,project_point).map(&:mm)).transform(inverse)
    side=spec.fetch('side')
    front={'front'=>true,'back'=>false}.fetch(side)
    inv=inverse.to_a
    normal=Geom::Vector3d.new(surface.fetch('plane').fetch('normal'))
    selected_faces=edge.faces.select do |face|
      next false if face.hidden? || !visible_layer?(face.layer)
      next false unless [Sketchup::Face::PointInside,Sketchup::Face::PointOnFace].include?(face.classify_point(local))
      n=face.normal.to_a
      world_normal=(0...3).map { |i| 3.times.sum { |j| inv[4*i+j]*n[j] } }
      (Geom::Vector3d.new(finish_vector(frame,world_normal)).dot(normal)>0)==front
    end
    return nil unless selected_faces.length==1
    face=selected_faces.first
    material=front ? face.material : face.back_material
    return nil unless material&.texture
    material_id=material.persistent_id.to_s
    texture_sha=textures[material_id]
    return nil unless texture_sha
    mapping=if face.texture_projected?(front)
      'projected'
    elsif face.texture_positioned?(front)
      'positioned'
    else
      'default'
    end
    helper=face.get_UVHelper(front,!front)
    uvq=(front ? helper.get_front_UVQ(local) : helper.get_back_UVQ(local)).to_a.map(&:to_f)
    return nil unless uvq.all?(&:finite?) && !uvq[2].zero?
    {id:spec.fetch('id'),face_pid:face.persistent_id,side:side,material_id:material_id,
      texture_sha256:texture_sha,point_mm:project_point,uvq:uvq,mapping:mapping}
  end

  def finish_identity(record)
    [record.fetch('uid'),record.fetch('sub_id')]
  end

  def finish_tagged_edges(instance, seam, member)
    roles=%w[lip_a lip_b bottom_a bottom_b]
    selected=roles.to_h { |role| [role,[]] }
    instance.definition.entities.grep(Sketchup::Edge).each do |edge|
      attrs=edge.attribute_dictionary('finish_layout')
      next unless attrs && attrs['seam_uid']==seam['uid'] && attrs['seam_sub_id']==seam['sub_id'] &&
        attrs['member_id']==member['id'] && selected.key?(attrs['edge_role']) && !edge.hidden? && visible_layer?(edge.layer)
      selected.fetch(attrs['edge_role']) << edge
    end
    selected if selected.values.any? { |list| !list.empty? }
  end

  def finish_panel_edges(paths, host_path, seam, member, frame)
    paths.flat_map do |path,(instance,world,visible)|
      next [] unless visible && (path==host_path || path.start_with?(host_path+'/'))
      uid=instance.get_attribute('space_model','uid')
      sub_id=instance.get_attribute('space_model','sub_id')
      next [] if uid.to_s.empty? || sub_id.to_s.empty?
      instance.definition.entities.grep(Sketchup::Edge).filter_map do |edge|
        attrs=edge.attribute_dictionary('finish_layout')
        next unless attrs && attrs['seam_uid']==seam['uid'] && attrs['seam_sub_id']==seam['sub_id'] &&
          attrs['member_id']==member['id'] && %w[lip_a lip_b].include?(attrs['panel_lip']) &&
          !edge.hidden? && visible_layer?(edge.layer)
        finish_edge_data(edge,world,frame).merge(role:attrs['panel_lip'],instance_path:path,
          owner_ref:{uid:uid.to_s,sub_id:sub_id.to_s})
      end
    end
  end

  def aperture_witness(paths, id, label)
    instance,world,visible=paths.fetch(id)
    raise 'Aperture witness owner is not visible' unless visible
    faces=instance.definition.entities.grep(Sketchup::Face).select do |face|
      face.get_attribute('dcc_aperture','witness')==label && !face.hidden? && visible_layer?(face.layer)
    end
    raise "Aperture witness #{label} is missing or ambiguous" unless faces.length==1
    face=faces.first
    local=face.bounds.center
    unless [Sketchup::Face::PointInside,Sketchup::Face::PointOnEdge,Sketchup::Face::PointOnVertex].include?(face.classify_point(local))
      raise "Aperture witness #{label} is outside the native face"
    end
    {object:id,face:face.persistent_id,point_mm:point_mm(local.transform(world))}
  end

  def aperture_rows(paths, objects)
    by_id=objects.to_h { |object| [object.fetch(:id),object] }
    paths.filter_map do |id,(instance,_,visible)|
      raw=instance.get_attribute('dcc_aperture','spec')
      next unless visible && raw && %w[door window].include?(by_id.fetch(id)[:role])
      begin
        spec=JSON.parse(raw)
        opening,frame,support=%w[opening frame support].map { |role| spec.fetch(role) }
        width=%w[width_left width_right].map { |label| aperture_witness(paths,opening,label) }
        height=%w[height_bottom height_top].map { |label| aperture_witness(paths,opening,label) }
        anchors=[[aperture_witness(paths,frame,'anchor_frame'),aperture_witness(paths,support,'anchor_support')]]
        row={id:id,opening:opening,frame:frame,support:support,width:width,height:height,anchors:anchors}
        if spec.fetch('motion')=='none'
          row[:sweep]={mode:'none'}
        elsif spec['motion']=='slide'
          leaf=spec.fetch('leaf')
          obstacle_ids=spec.fetch('obstacles').uniq
          a,b=spec.fetch('interval').map { |value| Float(value) }.minmax
          axis=%w[x y].index(spec.fetch('axis'))
          raise 'Invalid slide or obstacle scope' unless axis && a.finite? && b.finite? && a<b && !obstacle_ids.empty?
          # The translated bounding box covers every intermediate position of the leaf.
          # Clearance between it and each native obstacle envelope is a conservative bound.
          leaf_object=by_id.fetch(leaf)
          raise 'Slide leaf evidence is not visible geometry' unless leaf_object[:visible] && leaf_object[:mesh]
          lo,hi=leaf_object.fetch(:bounds_mm).map(&:dup)
          lo[axis]+=a;hi[axis]+=b
          clearance=obstacle_ids.map do |obstacle|
            item=by_id.fetch(obstacle)
            raise 'Slide obstacle evidence is not visible geometry' unless item[:visible] && item[:mesh]
            other_lo,other_hi=item.fetch(:bounds_mm)
            Math.sqrt((0...3).sum { |i| [lo[i]-other_hi[i],other_lo[i]-hi[i],0].max**2 })
          end.min
          row[:leaf]=leaf
          row[:sweep]={mode:'slide',interval:spec.fetch('interval'),complete:true,min_clearance_mm:clearance,
            obstacles:obstacle_ids,method:'Continuous translated native leaf envelope against native obstacle envelopes'}
        end
        row
      rescue KeyError,ArgumentError,RuntimeError,TypeError => error
        {id:id,error:error.message}
      end
    end
  end

  def vray_transform(value)
    return Geom::Transformation.new if value.nil?
    vectors=[value.matrix.v0,value.matrix.v1,value.matrix.v2,value.offset].map do |vector|
      [vector.x,vector.y,vector.z].map(&:to_f)
    end
    return nil unless vectors.flatten.all?(&:finite?)
    Geom::Transformation.axes(Geom::Point3d.new(vectors[3]),*vectors.take(3).map { |axis| Geom::Vector3d.new(axis) })
  rescue NoMethodError,ArgumentError,TypeError
    nil
  end

  def vray_proxy_rectangle(plugin)
    path=File.realpath(plugin[:filepath])
    return nil unless plugin[:add_lights]==true && plugin[:add_nodes]==false && File.size(path)<=65536
    bytes=File.binread(path)
    body=bytes.force_encoding('UTF-8')
    match=body.match(/\A\s*LightRectangle\s+([A-Za-z_][\w]*)\s*\{([^{}]*)\}\s*\z/)
    return nil unless match
    fields=match[2].split(';').map(&:strip).reject(&:empty?).map { |line| line.split('=',2).map(&:strip) }
    return nil unless fields.all? { |pair| pair.length==2 } && fields.map(&:first).uniq.length==fields.length
    fields=fields.to_h
    return nil if %w[intensity_tex color_tex rect_tex].any? { |name| fields[name] && fields[name]!='""' }
    return nil if %w[is_disc lightPortal use_rect_tex].any? { |name| fields.fetch(name,'0')!='0' }
    keys=%w[enabled affectDiffuse doubleSided]
    return nil unless keys.all? { |key| %w[0 1].include?(fields[key]) }
    transform=fields.fetch('transform')
    token='[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
    vector="Vector\\(\\s*(#{token})\\s*,\\s*(#{token})\\s*,\\s*(#{token})\\s*\\)"
    structure=Regexp.new("\\ATransform\\(\\s*Matrix\\(\\s*#{vector}\\s*,\\s*#{vector}\\s*,\\s*#{vector}\\s*\\)\\s*,\\s*#{vector}\\s*\\)\\z")
    coordinates=structure.match(transform)&.captures&.map { |value| Float(value) }
    return nil unless coordinates && coordinates.all?(&:finite?)
    x,y,z,origin=coordinates.each_slice(3).to_a
    tx=Geom::Transformation.axes(Geom::Point3d.new(origin),*[x,y,z].map { |axis| Geom::Vector3d.new(axis) })
    values=keys.to_h { |key| [key.to_sym,fields[key]=='1'] }
    %w[intensity u_size v_size].each { |key| values[key.to_sym]=Float(fields.fetch(key)) }
    values.merge(is_disc:false,transform:tx,light_plugin:match[1],
      source:{path:path,sha256:Digest::SHA256.hexdigest(bytes)})
  rescue KeyError,ArgumentError,SystemCallError,TypeError
    nil
  end

  def vray_strip(scene, name, obj, world)
    row={id:obj.fetch(:id),host:obj['host'],native_asset:name,type:'Unresolved',
      enabled:obj[:visible] ? nil : false,emissive:nil}
    return row unless name
    plugin=scene[name]
    return row unless plugin&.valid?
    type=plugin.type.to_s
    row[:type]=type
    if type=='VRayScene'
      values=vray_proxy_rectangle(plugin)
      return row unless values
      row[:source]=values[:source]
      row[:source_plugin]=values[:light_plugin]
    elsif type=='LightRectangle'
      keys=%i[enabled intensity affectDiffuse doubleSided is_disc u_size v_size]
      values=keys.to_h { |key| [key,plugin[key]] }
      values[:transform]=vray_transform(plugin[:transform])
      return row if plugin[:use_rect_tex]==true || plugin[:lightPortal]==true
    else
      return row
    end
    enabled,intensity,diffuse=values.values_at(:enabled,:intensity,:affectDiffuse)
    row[:enabled]=obj[:visible] && enabled if enabled==true || enabled==false
    if intensity.is_a?(Numeric) && intensity.finite? && (diffuse==true || diffuse==false)
      row[:emissive]=intensity>0 && diffuse
    end
    row[:parameters]=values.reject { |key,_| %i[transform source light_plugin].include?(key) }
    sizes=values.values_at(:u_size,:v_size)
    local=values[:transform]
    if local && sizes.all? { |value| value.is_a?(Numeric) && value.finite? && value>0 } &&
        values[:doubleSided]==false && values[:is_disc]==false
      tx=world*local
      axes=[Geom::Vector3d.new(1,0,0).transform(tx),Geom::Vector3d.new(0,1,0).transform(tx)]
      axis=(0...2).max_by { |i| sizes[i]*axes[i].length }
      ends=[-1,1].map do |sign|
        xyz=[0,0,0];xyz[axis]=sign*sizes[axis]
        point_mm(Geom::Point3d.new(xyz).transform(tx))
      end
      direction=axes[1].cross(axes[0])
      actual_z=Geom::Vector3d.new(0,0,-1).transform(tx)
      direction.reverse! if direction.dot(actual_z)<0
      if direction.valid? && actual_z.valid?
        row[:world_endpoints_mm]=ends
        row[:direction_world]=direction.normalize.to_a.map(&:to_f)
      end
    end
    row
  rescue TypeError,ArgumentError,RuntimeError,NoMethodError
    row
  end

  def finish_native_rows(layout, scopes, instances, paths, materials)
    frame=layout.fetch('native_to_project',Geom::Transformation.new.to_a)
    surfaces=layout.fetch('surfaces').to_h { |surface| [finish_identity(surface),surface] }
    textures=materials.to_h do |material|
      [material.fetch(:id),material.fetch(:textures).first&.fetch(:sha256)]
    end
    layout.fetch('seam_sets').flat_map do |seam|
      next [] if scopes && !scopes.include?(finish_identity(seam.fetch('zone_ref')))
      seam.fetch('members').filter_map do |member|
        surface=surfaces.fetch(finish_identity(member.fetch('surface_ref')))
        matches=instances[finish_identity(surface.fetch('host_ref'))]
        next unless matches && matches.length==1
        host_path=matches.first
        matches=paths.filter_map do |path,(instance,world,visible)|
          next unless visible && (path==host_path || path.start_with?(host_path+'/'))
          selected=finish_tagged_edges(instance,seam,member)
          [path,world,selected] if selected
        end
        panels=finish_panel_edges(paths,host_path,seam,member,frame)
        if matches.length!=1
          next if panels.empty?
          next({seam_ref:{uid:seam.fetch('uid'),sub_id:seam.fetch('sub_id')},member_id:member.fetch('id'),
            instance_path:host_path,edges:{},witnesses:[],panel_edges:panels})
        end
        path,world,selected=matches.first
        edges=selected.transform_values do |entities|
          entities.map { |edge| [edge,finish_edge_data(edge,world,frame)] }
        end
        witnesses=member.fetch('uv',{}).fetch('witnesses',[]).filter_map do |spec|
          finish_witness(spec,member,surface,edges,world,frame,textures)
        end
        row={seam_ref:{uid:seam.fetch('uid'),sub_id:seam.fetch('sub_id')},member_id:member.fetch('id'),
          instance_path:path,edges:edges.transform_values { |entries| entries.map(&:last) },witnesses:witnesses}
        row[:panel_edges]=panels unless panels.empty?
        row
      end
    end
  end

  def finish_native_evidence(spec, model_sha, instances, paths, materials, root)
    approved=spec.fetch('layout')
    layout_path=File.realpath(approved.fetch('path'))
    layout_sha=sha(layout_path)
    raise 'Finish layout SHA-256 differs from approval' unless layout_sha==approved.fetch('sha256')
    design=JSON.parse(File.read(layout_path,encoding:'utf-8'))
    raise 'Expected an approved space-model/v0' unless design['schema']=='space-model/v0'
    layout=design.fetch('finish_layout')
    scopes=spec['zone_refs']&.map { |ref| finish_identity(ref) }
    proof={schema:'dcc-finish-seams-native/1',host:'su',version:Sketchup.version,model_sha256:model_sha,
      layout_sha256:layout_sha,frame_id:layout.fetch('frame_id'),native_to_project:layout.fetch('native_to_project',Geom::Transformation.new.to_a),
      rows:finish_native_rows(layout,scopes,instances,paths,materials)}
    raise 'Finish layout changed during the native read' unless sha(layout_path)==layout_sha
    path=File.join(root,'finish-seams-native.json')
    File.write(path+'.tmp',JSON.generate(proof),mode:'w:UTF-8')
    File.rename(path+'.tmp',path)
    {path:path,sha256:sha(path)}
  end

  def export(model,directory,options={})
    raise 'Save the current document before scanning' if model.path.to_s.empty?
    raise 'Save the current native edit before scanning' if model.modified?
    root=File.expand_path(directory)
    texdir=File.join(root,'textures');meshdir=File.join(root,'meshes')
    [texdir,meshdir].each { |dir| FileUtils.mkdir_p(dir) }
    model_sha=sha(model.path)
    cache=options['mesh_cache']
    if cache
      proof=JSON.parse(File.read(options.fetch('mesh_cache_receipt'),encoding:'utf-8'))
      raise 'Mesh cache does not identify this exact native revision' unless proof['model_sha256']==model_sha && File.identical?(cache,proof.fetch('directory'))
    end
    materials=model.materials.map do |m|
      {id:m.persistent_id.to_s,name:m.name,color:m.color.to_a.take(3),alpha:m.alpha,textures:texture_info(m,texdir)}
    end
    uvref=options['uv_evidence']
    if uvref
      proof=JSON.parse(File.read(uvref.fetch('receipt'),encoding:'utf-8'))
      raise 'UV evidence revision differs' unless proof.fetch('model_sha256')==model_sha
      %w[path materials].each { |key| raise 'UV evidence content differs' unless sha(uvref.fetch(key))==proof.fetch(key+'_sha256') }
    end
    geometries={};meshes={};objects=[];lights=[]
    independent_faces={}
    inspect_entities=lambda do |entities,key|
      geometries[key] ||= begin
        faces=entities.grep(Sketchup::Face)
        count=Hash.new(0)
        visible_count=0
        face_map=File.join(meshdir,"#{key}.materials.bin")
        uvpath=File.join(meshdir,"#{key}.uv.jsonl")
        unless faces.empty?
          uvio=File.open(uvpath,'w:UTF-8')
          begin
            File.open(face_map,'wb') do |index|
              faces.each do |f|
                front_material=f.material;back_material=f.back_material
                front=front_material&.persistent_id;back=back_material&.persistent_id
                count[[front,back].join('/')]+=1
                shown=!f.hidden? && visible_layer?(f.layer)
                visible_count+=1 if shown
                index.write([f.persistent_id,front||0,back||0,shown ? 1 : 0].pack('q<q<q<l<'))
                if (!front_material || front_material.texture) || (!back_material || back_material.texture)
                  mesh=f.mesh(0)
                  first=mesh.polygons.find { |polygon| polygon.size>=3 }
                  if first
                    pts=first.first(3).map { |i| mesh.point_at(i.abs) }
                    helper=f.get_UVHelper(true,true)
                    uvio.puts(JSON.generate({face:f.persistent_id,xyz:pts.map{|p|point_mm(p)},front_uvq:pts.map{|p|helper.get_front_UVQ(p).to_a},back_uvq:pts.map{|p|helper.get_back_UVQ(p).to_a}}))
                  end
                end
              end
            end
          ensure
            uvio.close
          end
        end
        if !faces.empty?
          path=cache ? File.join(cache,"#{key}.bin") : File.join(meshdir,"#{key}.bin")
          if !cache || !File.file?(path)
            path=File.join(meshdir,"#{key}.bin")
            write_mesh(path,faces)
          end
          uvq={path:uvpath,sha256:sha(uvpath),format:'jsonl-native-face-three-point-uvq'}
          meshes[key]={path:path,sha256:sha(path),format:'skp-mesh-v1',faces:faces.length,visible_faces:visible_count,material_pairs:count,
            face_bindings:{path:face_map,sha256:sha(face_map),format:'little-endian int64 face/front/back persistent IDs (0 inherits); int32 visible'},
            uv:uvref || uvq}
          meshes[key][:uvq]=uvq if uvref
        end
        count.keys
      end
    end
    organization={schema:'dcc-organization-native/1',host:'su',nodes:{},raw_tag_violations:[]}
    default_tag=model.layers[0]
    raw_by_definition={};entity_by_path={}
    finish_instances=Hash.new { |items,key| items[key]=[] } if options.key?('finish_seams')
    native_paths={} if finish_instances || options['coupling_apertures']
    strip_instances=[]
    visit=lambda do |entities,parent,transform,show,inherited,definition_key|
      raw_violations=raw_by_definition[definition_key] ||= organization_raw_tags(entities,default_tag)
      raw_violations.each do |violation|
        path=[parent,violation[:entity]].compact.join('/')
        organization[:raw_tag_violations] << violation.merge(owner:parent,path:path)
      end
      entities.each do |e|
        kind=case e
             when Sketchup::Group then 'group'
             when Sketchup::ComponentInstance then 'component'
             when Sketchup::Image then 'image'
             else next
             end
        id=[parent,e.persistent_id].compact.join('/')
        entity_by_path[id]=e
        if kind=='image'
          organization[:nodes][id]={name:File.basename(e.path.to_s.tr('\\','/')),kind:kind,parent:parent,definition:nil,tag:e.layer.name}
          next
        end
        world=transform*e.transformation
        active=show && !e.hidden? && visible_layer?(e.layer)
        inherited_mat=e.material&.persistent_id&.to_s || inherited
        d=e.definition;key=d.persistent_id.to_s
        pairs=inspect_entities.call(d.entities,key)
        mats=pairs.flat_map { |pair| pair.split('/',-1).map { |side| side.empty? ? inherited_mat : side } }.compact.uniq
        box=Geom::BoundingBox.new
        8.times { |i| box.add(d.bounds.corner(i).transform(world)) } if d.bounds.valid?
        native=e.attribute_dictionary('dcc_assembly')
        native_attrs={}
        native.each_pair { |k,v| native_attrs[k]=v } if native
        obj={id:id,name:e.name.empty? ? d.name : e.name,parent:parent,mesh:meshes.key?(key) ? key : nil,
          definition:key,definition_name:d.name,tag:e.layer.name,bounds_mm:box.valid? ? [point_mm(box.min),point_mm(box.max)] : nil,
          world:matrix(world),visible:active,materials:mats,instance_material:inherited_mat,role:native_attrs['role'],
          native:native_attrs,source_assembly:e.get_attribute('redesign','id'),source_part:e.get_attribute('redesign','part')}
        %w[assembly_id host rest_on companions].each { |key| obj[key]=native_attrs[key] } unless native_attrs.empty?
        objects << obj
        node={name:obj[:name],kind:kind,parent:parent,definition:key,tag:e.layer.name}
        uid=e.get_attribute('space_model','uid')
        sub_id=e.get_attribute('space_model','sub_id')
        node[:uid]=uid.to_s if uid && !uid.to_s.empty?
        node[:sub_id]=sub_id.to_s if sub_id && !sub_id.to_s.empty?
        business_id=node[:uid] || native_attrs['business_id']
        node[:business_id]=business_id.to_s if business_id && !business_id.to_s.empty?
        business_sub_id=node[:sub_id] || native_attrs['business_sub_id']
        node[:business_sub_id]=business_sub_id.to_s if business_sub_id && !business_sub_id.to_s.empty?
        organization[:nodes][id]=node
        native_paths[id]=[e,world,active] if native_paths
        if finish_instances && node[:uid] && node[:sub_id]
          finish_instances[[node[:uid],node[:sub_id]]] << id
        end
        if obj[:role]=='shelf_light_strip'
          strip_instances << [d.get_attribute('VRayInfo','main_plugin'),obj,world]
        end
        visit.call(d.entities,id,world,active,inherited_mat,key)
      end
    end
    visit.call(model.entities,nil,Geom::Transformation.new,true,nil,'0')
    pairs=inspect_entities.call(model.entities,'0')
    if meshes['0']
      objects << {id:'0',name:'Root geometry',parent:nil,mesh:'0',bounds_mm:[point_mm(model.bounds.min),point_mm(model.bounds.max)],
        world:matrix(Geom::Transformation.new),visible:true,materials:pairs.flat_map { |pair| pair.split('/') }.reject(&:empty?).uniq}
    end
    if defined?(VRay::Context)
      context=VRay::Context.active(false)
      if context && context.model==model
        context.scene.to_enum(:each).each do |proxy|
          type=proxy.type.to_s
          keys=case type
               when 'VRayScene' then %i[filepath add_lights add_nodes]
               when /\A(?:Light|SunLight)/ then %i[enabled intensity units invisible]
               else next
               end
          props=keys.to_h { |key| [key,proxy[key]] }
          lights << {id:proxy.name,type:type,parameters:props}
        end
      end
    end
    if defined?(VRay::Context) && context && context.model==model
      lights.concat(strip_instances.map { |name,object,world| vray_strip(context.scene,name,object,world) })
    else
      lights.concat(strip_instances.map { |name,object,_| {id:object[:id],host:object['host'],native_asset:name,
        type:'Unresolved',enabled:object[:visible] ? nil : false,emissive:nil} })
    end
    # Re-enumerate the native hierarchy separately, without using the output rows as the source of counts.
    count_objects=0;count_rendered=0;count_rendered_faces=0
    seen_defs={};missing=[];dumped=objects.to_h{|x|[x[:id],true]}
    independent=lambda do |entities,parent,visible|
      entities.each do |e|
        next unless e.is_a?(Sketchup::Group) || e.is_a?(Sketchup::ComponentInstance)
        id=[parent,e.persistent_id].compact.join('/')
        count_objects+=1
        vis=visible && !e.hidden? && visible_layer?(e.layer)
        count_rendered+=1 if vis
        missing<<id unless dumped[id]
        defn=e.definition
        info=seen_defs[defn.persistent_id] ||= begin
          fs=defn.entities.grep(Sketchup::Face);[fs.length,fs.count{|f|!f.hidden? && visible_layer?(f.layer)}]
        end
        count_rendered_faces+=info[1] if vis
        independent.call(defn.entities,id,vis)
      end
    end
    independent.call(model.entities,nil,true)
    rootfaces=model.entities.grep(Sketchup::Face)
    if !rootfaces.empty?
      count_objects+=1;count_rendered+=1;count_rendered_faces+=rootfaces.count{|f|!f.hidden? && visible_layer?(f.layer)}
    end
    coverage={native_objects:count_objects,exported_objects:objects.size,native_visible_objects:count_rendered,
      exported_visible_objects:objects.count{|o|o[:visible]},native_unique_faces:seen_defs.values.sum(&:first)+rootfaces.size,
      exported_unique_faces:meshes.values.sum{|m|m[:faces]},native_visible_face_occurrences:count_rendered_faces,
      exported_visible_face_occurrences:objects.sum{|o|o[:visible] && o[:mesh] ? meshes[o[:mesh]][:visible_faces] : 0},unrepresented_ids:missing,
      hidden_objects:count_objects-count_rendered}
    organization[:contexts]=organization_contexts(model,organization[:nodes],entity_by_path)
    finish_proof=finish_native_evidence(options.fetch('finish_seams'),model_sha,finish_instances,native_paths,materials,root) if finish_instances
    aperture_ref=nil
    if options['coupling_apertures']
      aperture_path=File.join(root,'apertures-native.json')
      records=aperture_rows(native_paths,objects)
      File.write(aperture_path+'.tmp',JSON.generate({model_sha256:model_sha,targets:records.map { |row| row.fetch(:id) },
        rows:records}),mode:'w:UTF-8')
      File.rename(aperture_path+'.tmp',aperture_path)
      aperture_ref={path:aperture_path,sha256:sha(aperture_path)}
    end
    raise 'Native hierarchy changed during the scan' if model.modified? || sha(model.path)!=model_sha
    scene={schema:'dcc-model-preflight/1',host:"SketchUp #{Sketchup.version}",units:'mm',coverage:coverage,
      model:{path:model.path,sha256:model_sha},objects:objects,materials:materials,lights:lights,meshes:meshes,
      selected_scene:model.pages.selected_page&.name,scenes:model.pages.map(&:name),organization:organization}
    scene[:audit]=options['audit'] if options['audit']
    scene[:finish_seam_evidence]=finish_proof if finish_proof
    scene[:aperture_evidence]=aperture_ref if aperture_ref
    path=File.join(root,'scene-dump.json')
    File.write(path+'.tmp',JSON.generate(scene),mode:'w:UTF-8')
    File.rename(path+'.tmp',path)
    {path:path,model_sha256:model_sha,objects:objects.size,materials:materials.size,meshes:meshes.size,lights:lights.size}
  end
end
