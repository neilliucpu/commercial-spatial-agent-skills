module SuSingleFaceExample
  def self.model_at(expected_path)
    model = Sketchup.active_model
    raise 'Open the named saved working copy' unless model && File.absolute_path?(expected_path) && !model.path.empty?
    raise 'Wrong active SketchUp document' unless File.realpath(model.path).casecmp?(File.realpath(expected_path))
    raise 'Exit component editing before using this example' if model.active_path

    model
  end

  def self.one_face(instance)
    faces = instance.definition.entities.grep(Sketchup::Face)
    raise 'This example expects exactly one direct face' unless faces.length == 1

    faces.first
  end

  def self.snapshot(instance)
    face = one_face(instance)
    {
      instance: instance.persistent_id, definition: instance.definition.persistent_id,
      face: face.persistent_id, transform: instance.transformation.to_a,
      front: face.material&.name, front_color: face.material&.color&.to_a,
      back: face.back_material&.name, back_color: face.back_material&.color&.to_a
    }
  end

  def self.locate(model, instance_id, face_id)
    instance = model.find_entity_by_persistent_id(Integer(instance_id))
    unless instance.is_a?(Sketchup::ComponentInstance) && instance.valid? && !instance.locked? && model.entities.include?(instance)
      raise 'Expected one unlocked top-level component instance'
    end
    raise 'Face ID does not belong to this component definition' unless one_face(instance).persistent_id == Integer(face_id)

    instance
  end

  def self.plan(expected_path:, instance_id:, face_id:)
    model = model_at(expected_path)
    instance = locate(model, instance_id, face_id)
    peers = instance.definition.instances.reject { |peer| peer == instance }
    raise 'Nested peers require a separate instance-path plan' unless peers.all? { |peer| model.entities.include?(peer) }

    {target: snapshot(instance), peers: peers.map { |peer| snapshot(peer) }}
  end

  def self.apply(expected_path:, instance_id:, face_id:, expected_front:, new_name:, rgb:)
    model = model_at(expected_path)
    previous = plan(expected_path: expected_path, instance_id: instance_id, face_id: face_id)
    raise 'The current front material differs from the plan' unless previous[:target][:front] == expected_front
    raise 'Use a new, nonempty material name' if new_name.strip.empty? || model.materials[new_name]
    unless rgb.is_a?(Array) && rgb.length == 3 && rgb.all? { |value| value.is_a?(Integer) && (0..255).cover?(value) }
      raise 'Expected three RGB integers in 0..255'
    end

    instance = locate(model, instance_id, face_id)
    raise 'Could not start the edit operation' unless model.start_operation('Set one component face material', true)
    begin
      instance.make_unique unless previous[:peers].empty?
      material = model.materials.add(new_name)
      material.color = Sketchup::Color.new(*rgb)
      one_face(instance).material = material
      after = snapshot(instance)
      peers = previous[:peers].map { |entry| snapshot(model.find_entity_by_persistent_id(entry.fetch(:instance))) }
      unless peers == previous[:peers] && after[:front] == material.name && after[:front_color].first(3) == rgb &&
             after.values_at(:back, :back_color, :transform) == previous[:target].values_at(:back, :back_color, :transform)
        raise 'The final material or a protected property differs from the plan'
      end
      raise 'The edit could not be committed' unless model.commit_operation

      {before: previous, after: after, peers: peers}
    rescue StandardError
      model.abort_operation
      raise
    end
  end
end
