#!/usr/bin/env node
// Read-only registry navigation and reference checks. No DCC connection or mutation.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';

const string = value => typeof value === 'string' && value.length > 0;
const object = value => value && typeof value === 'object' && !Array.isArray(value);
const refs = record => [...(record.dependsOn ?? []), ...(record.materialIds ?? []), ...(record.assetIds ?? []), ...(record.parentId ? [record.parentId] : [])];
const digest = filename => crypto.createHash('sha256').update(fs.readFileSync(filename)).digest('hex');

export function resolvePointer(document, pointer) {
  if (pointer === '') return document;
  if (!string(pointer) || !pointer.startsWith('/')) throw Error('JSON Pointer must be empty or start with /');
  let cursor = document;
  for (const encoded of pointer.slice(1).split('/')) {
    if (/~(?:[^01]|$)/.test(encoded)) throw Error('Invalid JSON Pointer escape');
    const key = encoded.replace(/~1/g, '/').replace(/~0/g, '~');
    if (!object(cursor) && !Array.isArray(cursor)) throw Error('JSON Pointer traverses a scalar');
    if (Array.isArray(cursor) && (!/^(0|[1-9][0-9]*)$/.test(key) || Number(key) >= cursor.length)) throw Error(`Invalid JSON Pointer array index: ${key}`);
    if (!Object.hasOwn(cursor, key)) throw Error(`Missing JSON Pointer segment: ${key}`);
    cursor = cursor[key];
  }
  return cursor;
}

export function auditRegistry(document, {sourceFiles = false, assets = false, baseDir = process.cwd()} = {}) {
  const errors = [], checks = [], limitations = [
    'Native scene enumeration and completeScan are exporter claims, not independently verified here.',
    'Readable source files and declared function names do not prove execution or native property readback.',
    'Reference integrity is not geometry, lighting, photometric, or visual acceptance.'
  ];
  const fail = (issue, data = {}) => errors.push({issue, ...data});
  if (!object(document)) return {valid: false, errors: [{issue: 'document_not_object'}], checks, limitations};
  if (document.schemaVersion !== 1) fail('unsupported_schema_version');
  if (!string(document.host) && !(object(document.host) && string(document.host.application))) fail('missing_host');
  if (!string(document.scenePath)) fail('missing_scene_path');
  if (typeof document.completeScan !== 'boolean') fail('scan_completeness_not_declared');
  const records = Array.isArray(document.records) ? document.records : [];
  const assetList = Array.isArray(document.assets) ? document.assets : [];
  if (!Array.isArray(document.records) || !records.length) fail('no_records');
  if (document.assets !== undefined && !Array.isArray(document.assets)) fail('assets_not_array');
  const index = new Map(), nodeIndex = new Map();
  const validHash = value => typeof value === 'string' && /^[0-9a-f]{64}$/i.test(value);
  for (const [kind, list] of [['record', records], ['asset', assetList]]) for (const item of list) {
    if (!object(item) || !string(item.id)) { fail('invalid_id', {kind}); continue; }
    if (index.has(item.id)) fail('duplicate_id', {id: item.id});
    else index.set(item.id, item);
    if (kind === 'record') nodeIndex.set(item.id, item);
  }
  const localPath = filename => path.isAbsolute(filename) ? filename : path.resolve(baseDir, filename);
  const readSource = (filename, id, field) => {
    try {
      const full = localPath(filename);
      if (!fs.statSync(full).isFile()) throw Error('Not a file');
      checks.push({id, field, readable: true, path: full, sha256: digest(full)});
      return full;
    } catch (error) { fail('source_unreadable', {id, field, message: error.message}); return null; }
  };
  for (const record of records) {
    if (!object(record)) continue;
    const {id} = record;
    if (!string(record.kind)) fail('missing_record_kind', {id});
    if (!object(record.native) || !Object.keys(record.native).length) fail('missing_native_locator', {id});
    if (!Number.isInteger(record.revision) || record.revision < 1) fail('invalid_revision', {id});
    for (const field of ['dependsOn', 'materialIds', 'assetIds']) {
      if (record[field] !== undefined && (!Array.isArray(record[field]) || record[field].some(value => !string(value)))) fail('invalid_reference_array', {id, field});
    }
    if (record.parentId != null && (!string(record.parentId) || !nodeIndex.has(record.parentId))) fail('missing_parent', {id, parentId: record.parentId});
    for (const field of ['dependsOn', 'materialIds', 'assetIds']) if (Array.isArray(record[field])) for (const target of record[field]) {
      if (!index.has(target)) fail('unresolved_reference', {id, field, target});
      else if (field === 'materialIds' && index.get(target).kind !== 'material') fail('reference_not_material', {id, target});
      else if (field === 'assetIds' && !assetList.some(asset => asset?.id === target)) fail('reference_not_asset', {id, target});
    }
    const source = record.source;
    if (!object(source) || !string(source.file) || !string(source.function)) fail('missing_code_binding', {id});
    else {
      if (source.sha256 !== undefined && !validHash(source.sha256)) fail('invalid_checksum', {id, field: 'source.sha256'});
      if (source.configFile !== undefined && !string(source.configFile)) fail('invalid_config_file', {id});
      if (source.configPointer !== undefined) {
        if (!string(source.configFile)) fail('config_pointer_without_file', {id});
        if (typeof source.configPointer !== 'string' || (source.configPointer !== '' && !source.configPointer.startsWith('/')) || /~(?:[^01]|$)/.test(source.configPointer)) fail('invalid_config_pointer', {id});
      }
    }
    if (object(source) && string(source.file) && string(source.function) && sourceFiles) {
      const file = readSource(source.file, id, 'source.file');
      if (file && validHash(source.sha256) && digest(file) !== source.sha256.toLowerCase()) fail('source_checksum_mismatch', {id});
      if (string(source.configFile)) {
        const config = readSource(source.configFile, id, 'source.configFile');
        if (config) try { resolvePointer(JSON.parse(fs.readFileSync(config, 'utf8').replace(/^\uFEFF/, '')), source.configPointer ?? ''); checks.push({id, field: 'source.configPointer', resolves: true}); }
        catch (error) { fail('config_pointer_unresolved', {id, message: error.message}); }
      }
    }
  }
  // Check the combined propagation graph too: a parent depending on its child
  // conflicts with the transform dependency from child to parent.
  for (const graphKind of ['parent', 'dependency', 'effective']) {
    const active = new Set(), done = new Set();
    function visit(id) {
      if (active.has(id)) { fail(`${graphKind}_cycle`, {id}); return; }
      if (done.has(id)) return;
      active.add(id);
      const record = nodeIndex.get(id);
      const parents = record?.parentId ? [record.parentId] : [];
      const dependencies = Array.isArray(record?.dependsOn) ? record.dependsOn : [];
      const materials = Array.isArray(record?.materialIds) ? record.materialIds : [];
      const next = graphKind === 'parent' ? parents : graphKind === 'dependency' ? dependencies : [...parents, ...dependencies, ...materials];
      for (const target of next) if (nodeIndex.has(target)) visit(target);
      active.delete(id); done.add(id);
    }
    for (const id of nodeIndex.keys()) visit(id);
  }
  for (const asset of assetList) if (object(asset) && asset.sha256 !== undefined && !validHash(asset.sha256)) fail('invalid_checksum', {id: asset.id, field: 'asset.sha256'});
  if (assets) for (const asset of assetList) {
    if (!object(asset) || !string(asset.path)) { fail('missing_asset_path', {id: asset?.id}); continue; }
    try {
      const full = localPath(asset.path), sha256 = digest(full);
      checks.push({id: asset.id, field: 'asset.path', readable: true, sha256});
      if (validHash(asset.sha256) && asset.sha256.toLowerCase() !== sha256) fail('asset_checksum_mismatch', {id: asset.id});
    } catch (error) { fail('asset_unreadable', {id: asset.id, message: error.message}); }
  }
  return {valid: errors.length === 0, schemaVersion: 1, host: document.host, recordCount: records.length, assetCount: assetList.length,
    completeScanDeclared: document.completeScan === true, unmapped: document.scan?.unmapped ?? [], opaque: document.scan?.opaque ?? [],
    sourceFilesChecked: sourceFiles, assetFilesChecked: assets, errors, checks, limitations};
}

export function findRecord(document, id) {
  const item = [...(document.records ?? []), ...(document.assets ?? [])].find(record => record.id === id);
  if (!item) throw Error(`Unknown ID: ${id}`);
  return item;
}

export function impactRegistry(document, ids) {
  const structural = auditRegistry(document);
  if (!structural.valid) throw Error(`Registry is invalid: ${structural.errors.map(error => error.issue).join(', ')}`);
  if (!Array.isArray(ids) || !ids.length || ids.some(id => !string(id))) throw Error('impact requires an array of nonempty IDs');
  const all = [...(document.records ?? []), ...(document.assets ?? [])];
  const index = new Map(all.map(record => [record.id, record]));
  const affected = new Set(), queue = [...ids], reasons = {};
  for (const id of ids) if (!index.has(id)) throw Error(`Unknown ID: ${id}`);
  while (queue.length) {
    const id = queue.shift();
    if (affected.has(id)) continue;
    affected.add(id);
    for (const record of document.records ?? []) if (refs(record).includes(id) && !affected.has(record.id)) {
      (reasons[record.id] ??= []).push(id); queue.push(record.id);
    }
  }
  // Aggregates need review, without marking every sibling as changed.
  const aggregates = new Set();
  for (const id of affected) {
    let cursor = index.get(id)?.parentId;
    const visited = new Set();
    while (cursor && !visited.has(cursor)) {
      visited.add(cursor); if (!affected.has(cursor)) aggregates.add(cursor);
      cursor = index.get(cursor)?.parentId;
    }
  }
  return {requestedIds: ids, affectedIds: [...affected], aggregateReviewIds: [...aggregates], reasons,
    limitation: 'Static dependency candidates only; native light transport, shared resources and spatial effects can widen the required render review.'};
}

// Node resolves the module URL through Windows junctions, but argv may keep the link.
const isMain = import.meta.main ?? (process.argv[1] && fs.existsSync(process.argv[1]) &&
  fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url)));
if (isMain) {
  try {
    const [command, input, ...args] = process.argv.slice(2);
    if (!['audit', 'find', 'impact'].includes(command) || !input) throw Error('Usage: scene_registry.mjs audit|find|impact registry.json [ID...] [--source-files] [--assets]');
    const doc = JSON.parse(fs.readFileSync(input, 'utf8').replace(/^\uFEFF/, ''));
    let result;
    if (command === 'audit') {
      if (args.some(arg => !['--source-files', '--assets'].includes(arg))) throw Error('Unknown audit option');
      result = auditRegistry(doc, {sourceFiles: args.includes('--source-files'), assets: args.includes('--assets'), baseDir: path.dirname(path.resolve(input))});
      if (!result.valid) process.exitCode = 1;
    } else {
      const structural = auditRegistry(doc);
      if (!structural.valid) throw Error(`Registry is invalid: ${structural.errors.map(error => error.issue).join(', ')}`);
      if (command === 'find') { if (args.length !== 1) throw Error('find requires one ID'); result = findRecord(doc, args[0]); }
      else { if (!args.length) throw Error('impact requires at least one ID'); result = impactRegistry(doc, args); }
    }
    console.log(JSON.stringify(result, null, 2));
  } catch (error) { console.error(error.message); process.exitCode = 2; }
}
