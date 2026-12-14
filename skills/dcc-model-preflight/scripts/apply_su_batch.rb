# encoding: UTF-8
# Run inside an already registered background SketchUp bridge. Writes a new SKP only.
require 'json'
require 'digest'
require 'fileutils'
module DCCPreflightBatchSU
  module_function
  def sha(p)
    Digest::SHA256.file(p).hexdigest
  end
  def chain(model,id)
    owner=model.entities
    id.split('/').map do |s|
      item=model.find_entity_by_persistent_id(Integer(s,10))
      raise "Wrong occurrence: #{id}" unless item && (item.is_a?(Sketchup::Group) || item.is_a?(Sketchup::ComponentInstance)) && owner.include?(item)
      owner=item.definition.entities
      item
    end
  end
  def world(rows)
    rows.reduce(Geom::Transformation.new){|t,e|t*e.transformation}
  end
  def from_matrix(m)
    raise 'World transform requires 16 finite values' unless m.is_a?(Array) && m.size==16 && m.all? { |v| v.is_a?(Numeric) && v.finite? }
    raise 'Perspective transform is not a model placement' unless m[12,4]==[0,0,0,1]
    out=(0...16).map do |i|
      j=(i%4)*4+i/4
      [3,7,11].include?(j) ? m[j]/25.4 : m[j]
    end
    Geom::Transformation.new(out)
  end
  def unshared!(rows)
    raise 'This placement shares parent geometry with other physical instances; split or plan all affected occurrences first' if rows.any? { |o| o.definition.count_used_instances>1 }
  end
  def bearing_height(model,rows,id,xy)
    face=model.find_entity_by_persistent_id(Integer(id))
    raise 'Bearing surface outside selected occurrence' unless face.is_a?(Sketchup::Face) && face.parent==rows.last.definition && !face.hidden?
    tr=world(rows);inv=tr.inverse
    low=Geom::Point3d.new(xy[0].mm,xy[1].mm,0).transform(inv)
    high=Geom::Point3d.new(xy[0].mm,xy[1].mm,1000.mm).transform(inv)
    at=Geom.intersect_line_plane([low,high-low],face.plane)
    good=[Sketchup::Face::PointInside,Sketchup::Face::PointOnEdge,Sketchup::Face::PointOnVertex]
    raise 'Bearing sample falls in an actual opening or outside the surface' unless at && good.include?(face.classify_point(at))
    at.transform(tr).z.to_mm
  end
  def assign(model,obj,op)
    definition=obj.definition
    raise 'Shared face collection needs an explicit definition-wide plan' if definition.count_used_instances>1
    mat=model.materials.find { |x| x.persistent_id.to_s==op.fetch('material').to_s }
    raise 'Planned material unavailable' unless mat
    faces=op.fetch('faces').map do |id|
      f=model.find_entity_by_persistent_id(Integer(id))
      raise "Face outside fixed assembly: #{id}" unless f.is_a?(Sketchup::Face) && f.parent==definition
      f
    end
    raise 'No native faces selected' if faces.empty?
    side=op.fetch('side','both')
    raise 'Unknown material side' unless ['front','back','both'].include?(side)
    faces.each do |f|
      f.material=mat if side!='back'
      f.back_material=mat if side!='front'
    end
    raise 'Face material readback failed' unless faces.all? { |f| (side=='back' || f.material==mat) && (side=='front' || f.back_material==mat) }
    faces.map(&:persistent_id)
  end
  def run(model,batch_path,new_skp,receipt_path)
    before=File.expand_path(model.path);dest=File.expand_path(new_skp)
    raise 'Save the original scene before starting' if model.path.empty? || model.modified?
    raise 'An unused SKP work-copy path is required' if before.casecmp?(dest) || File.exist?(dest) || File.extname(dest).downcase!='.skp'
    plan=JSON.parse(File.read(batch_path,encoding:'utf-8'))
    raise 'Batch has expired' unless plan['schema']=='dcc-batch/1' && plan['before_sha256']==sha(before)
    actions=plan.fetch('actions')
    raise 'Fixed batch count does not match' if actions.empty? || actions.size!=plan['planned'] || actions.map{|a|a['id']}.uniq.size!=actions.size
    FileUtils.mkdir_p(File.dirname(dest))
    done=[]
    model.start_operation('DCC audited batch',true)
    begin
      actions.each do |a|
        uid=a.fetch('object');op=a['host_op'] || {};state=a.fetch('action')
        row={id:a.fetch('id'),object:uid,action:state,applied:true}
        if state=='add'
          pp=op['parent'] ? chain(model,op['parent']) : []
          unshared!(pp)
          ents=pp.empty? ? model.entities : pp.last.definition.entities
          defn=model.definitions.find { |d|d.persistent_id.to_s==op.fetch('definition').to_s }
          raise 'Required native definition unavailable' unless defn
          target=from_matrix(a.fetch('expect').fetch('world'))
          item=ents.add_instance(defn,world(pp).inverse*target)
          item.name=a['expect']['name'] if a['expect']['name']
          %w[role assembly_id host rest_on companions].each { |key|item.set_attribute('dcc_assembly',key,a['expect'][key]) if a['expect'].key?(key) }
          row[:result_object]=(pp+[item]).map(&:persistent_id).join('/')
          row[:method]='native add_instance and placement readback'
        else
          rr=chain(model,uid);item=rr.last
          case state
          when 'keep'
            row[:method]='original occurrence id resolved, check after cold reopen'
          when 'remove'
            unshared!(rr[0...-1]);item.erase!
            raise 'Remove failed' if item.valid?
            row[:method]='native erase_entities'
          when 'follow','reseat'
            unshared!(rr[0...-1])
            if op['kind']=='assign_faces'
              row[:faces]=assign(model,item,op);row[:method]='front/back native face material readback'
            else
              parent=world(rr[0...-1])
              desired=if op['kind']=='rest_on'
                host=chain(model,op.fetch('host'));samples=op.fetch('samples_xy_mm')
                raise 'Three separate bearing samples are required' unless samples.length>=3 && samples.uniq.length==samples.length
                clearance=op.fetch('clearance_mm',0.0)
                dz=samples.map do |xy|
                  raise 'Invalid XY bearing sample' unless xy.size==2 && xy.all?{|k|k.is_a?(Numeric) && k.finite?}
                  bearing_height(model,host,op.fetch('support_face'),xy)-bearing_height(model,rr,op.fetch('bearing_face'),xy)+clearance
                end
                raise 'Support and bearing planes disagree' if dz.max-dz.min>0.05
                Geom::Transformation.translation([0,0,(dz.sum/dz.length).mm])*world(rr)
              elsif op['kind']=='translate_mm'
                v=op.fetch('delta_mm')
                raise 'Expected three finite millimetre distances' unless v.size==3 && v.all?{|k|k.is_a?(Numeric) && k.finite?}
                Geom::Transformation.translation(v.map(&:mm))*world(rr)
              else
                from_matrix(a.fetch('expect').fetch('world'))
              end
              item.transformation=parent.inverse*desired
              raise 'Native world transformation readback failed' unless world(rr).to_a.zip(desired.to_a).all? { |a,b|(a-b).abs<1e-6 }
              row[:method]='absolute world transform, parent-local conversion, cold reopen pending'
            end
          else
            raise "Unknown disposition: #{state}"
          end
        end
        done << row
      end
      raise 'Saving new native work copy failed' unless model.save_copy(dest)
    ensure
      model.abort_operation
    end
    raise 'Original scene changed unexpectedly' unless sha(before)==plan['before_sha256']
    receipt={schema:'dcc-native-batch/1',before_sha256:plan['before_sha256'],model_sha256:sha(dest),batch_sha256:sha(batch_path),output:dest,actions:done}
    FileUtils.mkdir_p(File.dirname(File.expand_path(receipt_path)))
    File.write(receipt_path+'.tmp',JSON.pretty_generate(receipt),mode:'w:UTF-8')
    File.rename(receipt_path+'.tmp',receipt_path)
    receipt
  end
end
