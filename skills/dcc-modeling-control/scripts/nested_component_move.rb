module SuNestedComponentMove
  NUMERIC_TOLERANCE = 1e-8

  def self.component?(entity)
    entity.is_a?(Sketchup::ComponentInstance) && entity.valid?
  end

  def self.resolve(expected_path, pid_path)
    model = Sketchup.active_model
    unless model && !model.path.empty? && File.absolute_path?(expected_path) &&
           File.realpath(model.path).casecmp?(File.realpath(expected_path)) && model.active_path.nil?
      raise 'Open the named working copy outside component editing'
    end
    path = model.instance_path_from_pid_path(pid_path)
    root, child = path&.to_a || []
    unless path&.valid? && path.to_a.length == 2 && path.persistent_id_path == pid_path &&
           component?(root) && component?(child) && !root.locked? && !child.locked? &&
           model.entities.include?(root) && root.definition.entities.include?(child)
      raise 'Expected a path from an unlocked top-level component to its direct component child'
    end
    [model, root, child, path]
  end

  def self.fingerprint(instance)
    [instance.name, instance.definition.persistent_id, instance.transformation.to_a]
  end

  def self.children(root)
    root.definition.entities.grep(Sketchup::ComponentInstance)
  end

  def self.world_origin(root, child)
    Sketchup::InstancePath.new([root, child]).transformation.origin.to_a
  end

  def self.same_point?(actual, expected)
    actual.zip(expected).all? { |lhs, rhs| (lhs - rhs).abs < NUMERIC_TOLERANCE }
  end

  def self.inspect_path(expected_path:, pid_path:)
    _, root, child, path = resolve(expected_path, pid_path)
    {path: path.persistent_id_path, leaf_id: child.persistent_id,
     ancestors_using_definition: root.definition.instances.map(&:persistent_id).sort,
     world_origin_inches: path.transformation.origin.to_a}
  end

  def self.move(expected_path:, pid_path:, expected_origin_inches:, delta_world_inches:)
    vectors = [expected_origin_inches, delta_world_inches]
    unless vectors.all? { |values| values.is_a?(Array) && values.length == 3 && values.all? { |v| v.is_a?(Numeric) && v.finite? } }
      raise 'Expected two finite XYZ vectors in SketchUp inches'
    end
    model, root, child, path = resolve(expected_path, pid_path)
    before = path.transformation.origin.to_a
    raise 'The target no longer matches its planned world origin' unless same_point?(before, expected_origin_inches)
    key = fingerprint(child)
    unless children(root).count { |item| fingerprint(item) == key } == 1
      raise 'Child correspondence would be ambiguous after copying the ancestor'
    end
    peers = root.definition.instances.reject { |item| item == root }
    raise 'This example expects all repeated ancestors at model root' unless peers.all? { |item| model.entities.include?(item) }

    peer_state = peers.map { |item| [item.persistent_id, fingerprint(item), children(item).map { |c| [c.persistent_id, fingerprint(c)] }] }
    siblings = children(root).reject { |item| item == child }.map { |item| fingerprint(item) }.sort_by(&:inspect)
    moved_to = before.zip(delta_world_inches).map { |lhs, rhs| lhs + rhs }
    local_delta = Geom::Vector3d.new(delta_world_inches).transform(root.transformation.inverse)
    raise 'Could not start SketchUp operation' unless model.start_operation('Move one nested component occurrence', true)
    begin
      root.make_unique unless peers.empty?
      candidates = children(root).select { |item| fingerprint(item) == key }
      raise 'Could not find exactly one counterpart in the copied ancestor' unless candidates.length == 1

      target = candidates.first
      target.transformation = Geom::Transformation.translation(local_delta) * target.transformation
      after = world_origin(root, target)
      after_siblings = children(root).reject { |item| item == target }.map { |item| fingerprint(item) }.sort_by(&:inspect)
      after_peers = peers.map { |item| [item.persistent_id, fingerprint(item), children(item).map { |c| [c.persistent_id, fingerprint(c)] }] }
      unless same_point?(after, moved_to) && after_siblings == siblings && after_peers == peer_state
        raise 'World motion or protected sibling changed unexpectedly'
      end
      new_path = Sketchup::InstancePath.new([root, target]).persistent_id_path
      raise 'Could not commit SketchUp operation' unless model.commit_operation

      {before_path: pid_path, after_path: new_path, before_world_inches: before, after_world_inches: after,
       protected_ancestors: peers.length, protected_siblings: siblings.length}
    rescue StandardError
      model.abort_operation
      raise
    end
  end
end
