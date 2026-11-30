import json
import re
from fastapi import Depends
from . import store as s,jobs,network,upstream,gateway as g,library,content_matrix as matrix
from .speech_helper import speech_from_content, conversion_input, speech_generation_request

_DRAFT_KINDS = {'studio_text_draft', 'studio_draft'}


def _live(owner, ident, kinds):
    obj = s.get(owner, ident)
    if obj['kind'] not in kinds or obj.get('archived') or obj.get('deleted'):
        raise s.Missing('对象不存在或无权访问')
    return obj


def _flow(owner, ident):
    return _live(owner, ident, {'studio_flow'})


def matrix_profile_id(owner, flow):
    if flow.get('profile_mode') == 'latest' or (not flow.get('profile_id') and not flow.get('identity_skipped')
                                                and flow.get('profile_mode') != 'selected'):
        return next((p['id'] for p in s.list_(owner, 'profile') if not p.get('archived') and not p.get('deleted')), '')
    return flow.get('profile_id') or ''


def _draft_flow_ids(owner, obj):
    """Legacy references count as ownership until their flow is upgraded."""
    ids = {obj['flow_id']} if obj.get('flow_id') else set()
    with s.conn() as c:
        ids.update(row['id'] for row in c.execute(
            "SELECT id FROM objects WHERE owner=? AND kind='studio_flow' AND json_extract(data,'$.last_draft')=?",
            (owner, obj['id'])))
    return ids


def _draft_task_ids(owner, obj):
    ids = {obj[key] for key in ('task_id', 'origin_task_id') if obj.get(key)}
    # Scope checks need IDs, never complete conversation histories or generated
    # output blobs. Filter in SQLite before crossing the Python boundary.
    with s.conn() as c:
        ids.update(row['id'] for row in c.execute(
            "SELECT id FROM objects WHERE owner=? AND kind='task' AND EXISTS "
            "(SELECT 1 FROM json_each(json_extract(objects.data,'$.media_outcomes')) WHERE value=?)",
            (owner, obj['id'])))
        for row in c.execute(
                "SELECT json_extract(data,'$.task_id') AS task_id,json_extract(data,'$.input.task_id') AS input_task_id "
                "FROM objects WHERE owner=? AND kind='job' AND json_extract(data,'$.result.draft_id')=?",
                (owner, obj['id'])):
            ids.add(row['task_id'] or row['input_task_id'])
    return ids - {None, ''}


def _task_draft(owner, obj):
    return bool(_draft_task_ids(owner, obj))


def _standalone_drafts(owner, kind):
    # Resolve legacy links once for the whole list. Repeating a JSON projection
    # of every completed job for every draft still scans large result records N
    # times, even when their bodies never cross into Python.
    with s.conn() as c:
        rows = c.execute("SELECT id,kind,json_object('last_draft',json_extract(data,'$.last_draft'),"
                         "'media_outcomes',json_extract(data,'$.media_outcomes'),"
                         "'draft_id',json_extract(data,'$.result.draft_id'),"
                         "'task_id',json_extract(data,'$.task_id'),"
                         "'input_task_id',json_extract(data,'$.input.task_id')) AS data "
                         "FROM objects WHERE owner=? AND kind IN ('studio_flow','task','job')", (owner,)).fetchall()
        drafts = c.execute('SELECT * FROM objects WHERE owner=? AND kind=? ORDER BY updated DESC', (owner, kind)).fetchall()
    linked = set()
    for row in rows:
        meta = json.loads(row['data'])
        if row['kind'] == 'studio_flow':linked.add(meta['last_draft'])
        elif row['kind'] == 'task':linked.update((meta['media_outcomes'] or {}).values())
        elif meta['task_id'] or meta['input_task_id']:linked.add(meta['draft_id'])
    return [obj for obj in map(s.unpack, drafts) if not obj.get('archived') and not obj.get('flow_id')
            and not obj.get('origin_task_id') and not obj.get('task_id') and obj['id'] not in linked]


def _scope_objects(owner):
    # Only scope metadata crosses into Python. Historical bodies, messages and
    # inline media are not needed to recover bindings. Keep the same ordering
    # as list_ so legacy setdefault precedence is unchanged.
    fields = ('flow_id', 'origin_task_id', 'task_id', 'draft_id', 'studio_draft_id',
              'run_id', 'job_id', 'media_outcomes', 'asset_ids', 'status',
              'input_draft_id', 'input_task_id', 'result_content_id', 'topic_id', 'creation_channel')
    paths = ["'$." + key + "'" for key in fields[:10]] + [
        "'$.input.draft_id'", "'$.input.task_id'", "'$.result.content_id'", "'$.topic_id'", "'$.creation_channel'"]
    with s.conn() as c:
        rows = c.execute(
            'SELECT id,kind,version,json_extract(data,' + ','.join(paths) + ') AS scope '
            'FROM objects WHERE owner=? AND kind IN '
            "('studio_text_draft','studio_draft','task','job','studio_run','content','studio_asset') "
            'ORDER BY updated DESC', (owner,)).fetchall()
    return {row['id']: {**dict(zip(fields, json.loads(row['scope']))),
                       'id': row['id'], 'kind': row['kind'], 'version': row['version']}
            for row in rows}


def _latest_flow(owner):
    with s.conn() as c:
        row = c.execute('SELECT * FROM objects WHERE owner=? AND kind=? ORDER BY updated DESC LIMIT 1',
                        (owner, 'studio_flow')).fetchone()
    return s.unpack(row) if row else None


def _sync_flow_outputs(owner, flow_id=None):
    """Recover output scope from stored jobs/runs; provider task IDs are opaque."""
    objects = _scope_objects(owner)
    bindings = {ident: ('flow_id', obj['flow_id']) if obj.get('flow_id') else ('origin_task_id', obj['origin_task_id'])
                for ident, obj in objects.items() if obj['kind'] in _DRAFT_KINDS
                and (obj.get('flow_id') or obj.get('origin_task_id'))
                and (flow_id is None or obj.get('flow_id') == flow_id)}
    for obj in objects.values():
        if obj['kind'] == 'task' and flow_id is None:
            for ident in (obj.get('media_outcomes') or {}).values():
                bindings.setdefault(ident, ('origin_task_id', obj['id']))
    outputs, branches = {}, {}
    for obj in objects.values():
        if obj['kind'] not in {'job', 'studio_run'}:
            continue
        binding = bindings.get(obj.get('draft_id') or obj.get('input_draft_id'))
        if not binding or (obj['kind'] == 'job' and (obj.get('task_id') or obj.get('input_task_id'))):
            continue
        outputs[obj['id']] = binding
        if obj['kind'] == 'job' and obj.get('status') == 'done' and obj.get('result_content_id'):
            outputs[obj['result_content_id']] = binding
            draft = objects.get(obj.get('input_draft_id') or obj.get('draft_id'))
            if draft and draft.get('topic_id') and draft.get('creation_channel') in matrix.CHANNELS:
                branches[obj['result_content_id']] = {'topic_id': draft['topic_id'], 'creation_channel': draft['creation_channel']}
        if obj['kind'] == 'studio_run':
            outputs.update({ident: binding for ident in obj.get('asset_ids') or []})
    for obj in objects.values():
        if obj['kind'] not in {'content', 'studio_asset', 'job', 'studio_run'} or (obj['kind'] in {'content', 'job'} and obj.get('task_id')) or obj.get('origin_task_id'):
            continue
        binding = outputs.get(obj['id']) or outputs.get(obj.get('run_id')) or outputs.get(obj.get('job_id')) or bindings.get(obj.get('studio_draft_id') or obj.get('draft_id'))
        if binding and not obj.get('flow_id'):
            # Callers retain LOCK; fetch the full owned record only when writing
            # a repair, preserving content and optimistic version/history checks.
            obj = s.get(owner, obj['id'])
            s.put(owner, obj['kind'], {**obj, binding[0]: binding[1], **branches.get(obj['id'], {})}, obj['id'], obj['version'])


def _copy(owner, obj, flow_id, source_map=None):
    # Copies keep user-editable content and immutable media files, never task/run
    # associations, export paths, checks or generated-job histories.
    excluded = {'id', 'kind', 'version', 'updated', 'created', 'flow_id', 'task_id',
                'file', 'file_hash', 'file_missing', 'check', 'candidates',
                'job_ids', 'job_versions', 'optimization_job_id', 'generated_at',
                'origin_task_id', 'run_id', 'draft_id', 'studio_draft_id', 'job_id'}
    values = {k: v for k, v in obj.items() if k not in excluded}
    if obj['kind'] == 'studio_draft' and source_map and isinstance(values.get('source_ids'), list):
        values['source_ids'] = [source_map.get(ident, ident) for ident in values['source_ids']]
    values.update(flow_id=flow_id, imported_from=obj['id'], imported_version=obj['version'])
    if obj['kind'] == 'studio_text_draft':
        values.update(job_ids=[], job_versions={})
    if obj['kind'] in {'content', 'studio_delivery'}:
        values.update(status='draft', check=None)
    return s.put(owner, obj['kind'], values)


def _copy_legacy_links(owner, sources, flow_id):
    # Clone the selected document first; only its media-reference ID is remapped.
    changes, source_map = {}, {}
    for field, obj in sorted(sources.items(), key=lambda item: item[0] != 'content_id'):
        copied = _copy(owner, obj, flow_id, source_map)
        changes[field] = copied['id']
        if field == 'content_id':
            source_map[obj['id']] = copied['id']
    return changes


def _at_version(owner, obj, version):
    if type(version) is not int or version < 1:
        return None
    if obj['version'] == version:
        return obj
    return next((record for record in s.versions(owner, obj['id'])
                 if record['version'] == version), None)


def _repair_copied_media_sources(owner, row):
    # Bound to this flow's linked pair; never infer links from a latest document.
    if not row.get('content_id') or not row.get('last_draft'):
        return
    document = _live(owner, row['content_id'], {'content'})
    draft = _live(owner, row['last_draft'], _DRAFT_KINDS)
    source_id = document.get('imported_from')
    if (document.get('flow_id') != row['id'] or draft.get('flow_id') != row['id']
            or draft['kind'] != 'studio_draft' or not source_id
            or not draft.get('imported_from') or not isinstance(draft.get('source_ids'), list)
            or source_id not in draft['source_ids']):
        return
    try:
        original = s.get(owner, source_id)
        original_draft = s.get(owner, draft['imported_from'])
    except s.Missing:
        return
    if original['kind'] != 'content' or original_draft['kind'] != 'studio_draft':
        return
    source = _at_version(owner, original, document.get('imported_version'))
    origin_draft = _at_version(owner, original_draft, draft.get('imported_version'))
    first_document = _at_version(owner, document, 1)
    history = s.versions(owner, draft['id'])
    first_draft = next((record for record in [*history, draft] if record['version'] == 1), None)
    if not source or not origin_draft or not first_document or not first_draft:
        return
    for current, first in [(document, first_document), (draft, first_draft)]:
        if any(first.get(key) != current.get(key) for key in ('imported_from', 'imported_version', 'flow_id')):
            return
    if (first_document.get('body') != source.get('body')
            or first_draft.get('source_ids') != origin_draft.get('source_ids')
            or source_id not in (origin_draft.get('source_ids') or [])
            or any(source_id not in (record.get('source_ids') or []) for record in history)):
        return
    references = [document['id'] if ident == source_id else ident for ident in draft['source_ids']]
    s.put(owner, draft['kind'], {**draft, 'source_ids': references}, draft['id'], draft['version'])


def _draft_path(obj):
    return {'text': 'text', 'text_image': 'image', 'image_edit': 'image',
            'text_video': 'video', 'image_video': 'video', 'text_avatar': 'avatar/text',
            'tts': 'audio/tts', 'compose': 'compose'}.get(obj.get('tool'), '')


def _display_draft(owner, obj):
    if obj['kind'] == 'studio_draft':
        from .media_studio import migrate_video_draft
        return migrate_video_draft(owner, obj)
    return obj


def _display_drafts(owner, objects):
    from .media_studio import MEDIA_CONFIG_KEYS
    with s.config_snapshot(MEDIA_CONFIG_KEYS, locked=True):
        return [_display_draft(owner, obj) for obj in objects]


def _upgrade_flow(owner, row):
    """Copy only already-linked legacy objects, never select a latest object."""
    sources = {}
    for field, kinds in [('last_draft', _DRAFT_KINDS), ('content_id', {'content'}),
                         *[(key, {'studio_asset'}) for key in ('visual_id', 'cover_id', 'video_id', 'audio_id')]]:
        if not row.get(field):
            continue
        obj = _live(owner, row[field], kinds)
        if obj.get('flow_id') != row['id']:
            sources[field] = obj
    changes = _copy_legacy_links(owner, sources, row['id'])
    upgraded = s.put(owner, 'studio_flow', {**row, **changes}, row['id'], row['version']) if changes else row
    _repair_copied_media_sources(owner, upgraded)
    return upgraded


def _install_flow_routes(app, user):
    """Wrap registered handlers: keep existing validation and dependency wiring."""
    from . import outcome_handoff
    outcome_handoff.register(app, user)
    def endpoint(path, method):
        return next(route for route in app.routes if getattr(route, 'path', '') == path
                    and method in getattr(route, 'methods', set()))

    text_create = endpoint('/api/studio/text/drafts', 'POST').dependant.call
    text_patch = endpoint('/api/studio/text/drafts/{id}', 'PATCH').dependant.call
    media_create = endpoint('/api/studio/drafts', 'POST').dependant.call
    media_patch = endpoint('/api/studio/drafts/{id}', 'PATCH').dependant.call

    def save_draft(owner, data, flow_id='', ident=None, task_id=''):
        with s.LOCK:
            if flow_id:
                _flow(owner, flow_id)
            if task_id:
                _live(owner, task_id, {'task'})
            old = _live(owner, ident, _DRAFT_KINDS) if ident else None
            task_ids = _draft_task_ids(owner, old) if old else set()
            if old and (old.get('flow_id', '') != flow_id or
                        (not flow_id and _draft_flow_ids(owner, old)) or
                        (task_ids and task_id not in task_ids) or
                        (task_id and task_id not in task_ids)):
                raise s.Conflict('草稿属于另一创作范围，请使用作品草稿接口或手动导入副本')
            if 'flow_id' in data and data['flow_id'] != flow_id:
                raise ValueError('不能修改草稿归属')
            if any(key in data and data[key] != task_id for key in ('origin_task_id', 'task_id')):
                raise ValueError('不能修改任务草稿归属')
            binding = {key: old[key] for key in ('topic_id', 'creation_channel') if old and key in old}
            if any(key in data for key in ('topic_id', 'creation_channel')):
                if not flow_id:
                    raise ValueError('选题与创作渠道绑定须使用作品草稿接口')
                if binding and any(key in data and data[key] != binding.get(key) for key in ('topic_id', 'creation_channel')):
                    raise s.Conflict('草稿已绑定选题和创作渠道，请新建草稿以切换')
                candidate = {**binding, **{key: data[key] for key in ('topic_id', 'creation_channel') if key in data}}
                topic_id, channel = candidate.get('topic_id'), candidate.get('creation_channel')
                if not isinstance(topic_id, str) or not topic_id or len(topic_id) > 128:
                    raise ValueError('请同时提供有效选题和创作渠道')
                if not isinstance(channel, str) or channel not in set(matrix.CHANNELS) | {'moments', 'video', 'avatar'}:
                    raise ValueError('请同时提供有效选题和创作渠道')
                _live(owner, topic_id, {'studio_topic'})
                binding = candidate
            payload = {k: v for k, v in data.items() if k not in {'flow_id', 'origin_task_id', 'task_id', 'topic_id', 'creation_channel'}}
            # Only a new, exact source-body transfer is normalized. Draft edits
            # and custom speech inputs are authoritative and remain untouched.
            if not old and flow_id and data.get('tool') in {'text_avatar', 'tts'}:
                source_id = _flow(owner, flow_id).get('content_id')
                if source_id and source_id in data.get('source_ids', []):
                    source = _live(owner, source_id, {'content'})
                    if source.get('flow_id') != flow_id:
                        raise s.Conflict('文稿不属于当前作品')
                    if payload.get('input', {}).get('text') == source.get('body'):
                        payload['input'] = {**payload['input'], 'text': speech_from_content(source)['text']}
            if (flow_id or task_id) and isinstance(payload.get('job_ids'), list):
                for job_id in payload['job_ids']:
                    job = _live(owner, job_id, {'job'})
                    if not ident or job.get('input', {}).get('draft_id') != ident:
                        raise s.Conflict('生成记录不属于当前草稿')
            is_text = (old or data).get('tool') == 'text'
            if old and data.get('tool', old['tool']) != old['tool']:
                raise ValueError('请新建草稿以切换工具')
            call = (text_patch if is_text else media_patch) if old else (text_create if is_text else media_create)
            result = call(**({'id': ident} if old else {}), data=payload, u={'id': owner})
            if flow_id or task_id:
                result = s.put(owner, result['kind'], {**result, **binding, **({'flow_id': flow_id} if flow_id else {'origin_task_id': task_id}),
                               **{k: old[k] for k in ('imported_from', 'imported_version', 'matrix_master_version', 'matrix_request') if old and k in old}},
                               result['id'], result['version'])
            return result

    # Generic saves cannot strip or reassign a persistent flow binding.
    for path, kind in [('/api/studio/text/drafts', 'studio_text_draft'), ('/api/studio/drafts', 'studio_draft')]:
        def create(data, u, _kind=kind):
            if data.get('flow_id') or data.get('origin_task_id') or data.get('task_id'):
                raise ValueError('请使用作品或任务草稿接口创建')
            return save_draft(u['id'], {**data, **({'tool': 'text'} if _kind == 'studio_text_draft' else {})})
        def patch(id, data, u, _kind=kind):
            _live(u['id'], id, {_kind})
            return save_draft(u['id'], data, ident=id)
        def listing(u, _kind=kind):
            return {'items': _display_drafts(u['id'], _standalone_drafts(u['id'], _kind))}
        endpoint(path, 'POST').dependant.call = create
        endpoint(path + '/{id}', 'PATCH').dependant.call = patch
        endpoint(path, 'GET').dependant.call = listing

    flow_route = endpoint('/api/studio/flow', 'POST')
    original_save = flow_route.dependant.call

    def flow_save(data, u):
        owner = u['id']
        with s.LOCK:
            old = None if data.get('new') is True else (_flow(owner, data['id']) if data.get('id') else next(iter(s.list_(owner, 'studio_flow')), None))
            if old and data.get('version') != old['version']:
                raise s.Conflict('创作主题已在其他页面更新，请刷新后重试')
            values = {**(old or {}), **data}
            # Old references are copied only when retained by their original flow.
            copies = {}
            _sync_flow_outputs(owner)
            for field, kinds in [('last_draft', _DRAFT_KINDS), ('content_id', {'content'}),
                                 *[(key, {'studio_asset'}) for key in ('visual_id', 'cover_id', 'video_id', 'audio_id')]]:
                if not values.get(field):
                    continue
                obj = _live(owner, values[field], kinds)
                if old and obj.get('flow_id') == old['id']:
                    continue
                if old and old.get(field) == obj['id']:
                    copies[field] = obj
                    continue
                raise s.Conflict('稿件不属于当前作品，请手动导入副本')
            if values.get('last_draft'):
                draft = _live(owner, values['last_draft'], _DRAFT_KINDS)
                path = _draft_path(draft)
                if not path or values.get('last_draft_tool') != path:
                    raise ValueError('草稿与创作工具不一致')
            # Run all original field/reference checks before making legacy copies.
            result = original_save(data=values, u=u)
            if copies:
                changes = _copy_legacy_links(owner, copies, result['id'])
                result = s.put(owner, 'studio_flow', {**result, **changes}, result['id'], result['version'])
            _repair_copied_media_sources(owner, result)
            return result

    flow_route.dependant.call = flow_save
    flow_route.endpoint = flow_save

    @app.post('/api/studio/topics/{topic_id}/open-matrix')
    def open_topic_matrix(topic_id: str, data: dict, u=Depends(user)):
        if set(data) - {'flow_id', 'version'} or bool(data.get('flow_id')) != ('version' in data):
            raise ValueError('进入内容矩阵的参数无效')
        owner = u['id']
        with s.LOCK:
            topic = _live(owner, topic_id, {'studio_topic'})
            if data.get('flow_id'):
                flow = _flow(owner, data['flow_id'])
                if flow.get('topic_id') == topic_id:
                    return flow
                return flow_save({**flow, 'topic_id': topic_id, 'brief': topic['title'],
                                  'stage': 2, 'assembled': 'no', 'version': data['version']}, u)
            for flow in s.list_(owner, 'studio_flow'):
                if flow.get('topic_id') == topic_id and not flow.get('archived') and not flow.get('deleted'):
                    return flow
            return original_save(data={'new': True, 'version': 0, 'topic_id': topic_id,
                                       'brief': topic['title'], 'stage': 2, 'profile_mode': 'latest'}, u=u)

    def flow_read(work_id, u):
        with s.LOCK:
            row = _flow(u['id'], work_id) if work_id else _latest_flow(u['id'])
            _sync_flow_outputs(u['id'])
            return _upgrade_flow(u['id'], row) if row else {'version': 0}
    endpoint('/api/studio/flow', 'GET').dependant.call = flow_read

    @app.get('/api/studio/flows/{flow_id}/drafts')
    def flow_drafts(flow_id: str, tool: str = '', u=Depends(user)):
        with s.LOCK:
            _flow(u['id'], flow_id)
            _sync_flow_outputs(u['id'], flow_id)
            return {'items': flow_draft_list(u['id'], flow_id, tool)}

    def flow_draft_list(owner, flow_id, tool=''):
        kinds = list(_DRAFT_KINDS)
        with s.conn() as c:
            rows = c.execute(
                'SELECT * FROM objects WHERE owner=? AND kind IN (?,?) '
                "AND json_extract(data,'$.flow_id')=? AND json_extract(data,'$.archived') IS NOT 1 "
                + ("AND json_extract(data,'$.tool')=? " if tool else '')
                + 'ORDER BY kind=? DESC,updated DESC',
                [owner, *kinds, flow_id] + ([tool] if tool else []) + [kinds[0]]).fetchall()
        return _display_drafts(owner, (obj for obj in map(s.unpack, rows) if not obj.get('archived')))

    @app.get('/api/studio/flows/{flow_id}/bootstrap')
    def flow_bootstrap(flow_id: str, u=Depends(user)):
        # Both the flow shell and editor need these authoritative records. One
        # lock and reconciliation avoids scanning historical runs twice; the
        # response is never cached and writes keep their version checks.
        with s.LOCK:
            row = _flow(u['id'], flow_id)
            _sync_flow_outputs(u['id'])
            upgraded = _upgrade_flow(u['id'], row)
            if upgraded['version'] != row['version']:
                _sync_flow_outputs(u['id'], flow_id)
            return {'flow': upgraded, 'items': flow_draft_list(u['id'], flow_id)}

    @app.get('/api/studio/tasks/{task_id}/drafts')
    def task_drafts(task_id: str, u=Depends(user)):
        with s.LOCK:
            task = _live(u['id'], task_id, {'task'})
            items = [_live(u['id'], ident, _DRAFT_KINDS)
                     for ident in dict.fromkeys((task.get('media_outcomes') or {}).values())]
            items.extend(obj for kind in _DRAFT_KINDS for obj in s.list_(u['id'], kind)
                         if obj.get('origin_task_id') == task_id and not obj.get('archived')
                         and obj['id'] not in {item['id'] for item in items})
            if any(obj.get('flow_id') for obj in items):
                raise s.Conflict('任务草稿关联异常，不能编辑作品草稿')
            return {'items': [{**_display_draft(u['id'], obj), 'origin_task_id': task_id} for obj in items]}

    @app.post('/api/studio/tasks/{task_id}/drafts')
    def task_draft_create(task_id: str, data: dict, u=Depends(user)):
        return save_draft(u['id'], data, task_id=task_id)

    @app.patch('/api/studio/tasks/{task_id}/drafts/{draft_id}')
    def task_draft_patch(task_id: str, draft_id: str, data: dict, u=Depends(user)):
        return save_draft(u['id'], data, ident=draft_id, task_id=task_id)

    @app.post('/api/studio/flows/{flow_id}/drafts')
    def flow_draft_create(flow_id: str, data: dict, u=Depends(user)):
        return save_draft(u['id'], data, flow_id)

    def matrix_jobs(owner, flow_id):
        with s.conn() as c:
            rows = c.execute("""SELECT id,updated,
                json_extract(data,'$.status') AS status,json_extract(data,'$.error') AS error,
                json_extract(data,'$.input.draft_id') AS draft_id,
                json_extract(data,'$.result.content_id') AS content_id,
                json_extract(data,'$.input.creation_request') AS request_id
                FROM objects WHERE owner=? AND kind='job' AND json_extract(data,'$.flow_id')=?
                AND json_extract(data,'$.archived') IS NOT 1 ORDER BY updated DESC""", (owner, flow_id)).fetchall()
        return [dict(row) for row in rows]

    @app.get('/api/studio/flows/{flow_id}/matrix')
    def flow_matrix(flow_id: str, u=Depends(user)):
        owner = u['id']
        with s.LOCK:
            flow = _flow(owner, flow_id)
            _sync_flow_outputs(owner, flow_id)
            master = matrix.get_master(owner, flow)
            drafts = [draft for draft in flow_draft_list(owner, flow_id, 'text')
                      if draft.get('topic_id') == master['topic_id'] and draft.get('creation_channel') in matrix.CHANNELS]
            by_draft = {draft['id']: draft for draft in drafts}
            result = []
            for job in matrix_jobs(owner, flow_id):
                draft = by_draft.get(job['draft_id'])
                if not draft:
                    continue
                if job.get('content_id'):
                    try:
                        content = _live(owner, job['content_id'], {'content'})
                    except s.Missing:
                        job['content_id'] = ''
                    else:
                        job['title'] = content.get('title', '')
                        job['content_version'] = content['version']
                        job['content'] = content
                result.append({**job, 'platform': draft['creation_channel'],
                               'master_version': draft.get('matrix_master_version')})
            linked = None
            if flow.get('source_outcome_id') and flow.get('delivery_id') and flow.get('content_id'):
                try:
                    delivery = _live(owner, flow['delivery_id'], {'studio_delivery'})
                    content = _live(owner, flow['content_id'], {'content'})
                except s.Missing:
                    pass
                else:
                    if (delivery.get('flow_id') == flow_id and delivery.get('topic_id') == master['topic_id']
                            and content.get('flow_id') == flow_id and content.get('imported_from') == flow['source_outcome_id']):
                        linked = {'id': content['id'], 'title': content.get('title', ''), 'topic_id': delivery['topic_id'],
                                  'platform': delivery.get('platform', '')}
            master_job = next((job for job in s.list_(owner, 'job')
                               if job.get('input', {}).get('action') == 'matrix_master'
                               and job['input'].get('flow_id') == flow_id
                               and job['input'].get('topic_id') == master['topic_id']), None)
            return {'master': master, 'runs': result, 'linked': linked, 'master_job': master_job}

    @app.put('/api/studio/flows/{flow_id}/matrix')
    def save_flow_matrix(flow_id: str, data: dict, u=Depends(user)):
        with s.LOCK:
            return matrix.save_master(u['id'], _flow(u['id'], flow_id), data)

    @app.post('/api/studio/flows/{flow_id}/matrix/write-master')
    def write_flow_master(flow_id: str, data: dict, u=Depends(user)):
        owner = u['id']
        request_id = data.get('request_id')
        if (set(data) - {'topic_id', 'version', 'request_id', 'direct'} or not {'topic_id', 'version', 'request_id'} <= set(data)
                or type(data['version']) is not int or type(data.get('direct', False)) is not bool
                or not isinstance(request_id, str) or not re.fullmatch(r'[0-9a-f-]{36}', request_id)):
            raise ValueError('母版生成参数无效')
        with s.LOCK:
            flow = _flow(owner, flow_id)
            master = matrix.get_master(owner, flow)
            if not master['topic_id'] or data['topic_id'] != master['topic_id'] or data['version'] != master['version']:
                raise s.Conflict('母版或选题已更新，请刷新后重试')
            inputs = {**data, 'action': 'matrix_master', 'flow_id': flow_id}
            for job in s.list_(owner, 'job'):
                request = job.get('input', {})
                if request.get('action') != 'matrix_master' or request.get('flow_id') != flow_id or request.get('topic_id') != master['topic_id']:
                    continue
                if request.get('request_id') == request_id or job['status'] in {'queued', 'running'}:
                    return job
            topic = _live(owner, master['topic_id'], {'studio_topic'})
            profile_id = matrix_profile_id(owner, flow)
            profile = _live(owner, profile_id, {'profile'}) if profile_id else {}
            sources = []
            for source_id in topic.get('source_ids', [])[:6]:
                try:
                    sources.append(_live(owner, source_id, {'source'}))
                except s.Missing:
                    continue
            model = g.select(owner, 'writing')
            from . import capabilities
            method = capabilities.for_platform(capabilities.snapshot('writing', owner), 'wechat')

            def run(progress, event):
                progress('正在根据选题撰写完整文章')
                if event.is_set():
                    raise InterruptedError('母版生成已取消')
                body = matrix.write_master(model, topic, profile, sources, method)
                if event.is_set():
                    raise InterruptedError('母版生成已取消')
                result = {'body': body, 'capabilities': method['metadata']}
                if data.get('direct'):
                    with s.LOCK:
                        latest = _flow(owner, flow_id)
                        result['master'] = matrix.save_master(owner, latest, {
                            'topic_id': topic['id'], 'version': master['version'],
                            'body': body, 'platforms': master['platforms'],
                        })
                return result

            return jobs.start(owner, '内容母版 · ' + topic['title'][:80], run, inputs)

    def matrix_job_reply(owner, job_id):
        job = s.get(owner, job_id)
        return {key: job[key] for key in ('id', 'kind', 'title', 'status', 'created', 'started_at',
                'finished_at', 'progress', 'error', 'version', 'updated') if key in job}

    @app.post('/api/studio/flows/{flow_id}/matrix/generate')
    def generate_flow_matrix(flow_id: str, data: dict, u=Depends(user)):
        owner = u['id']
        platform = data.get('platform')
        request_id = data.get('request_id')
        if (set(data) != {'platform', 'master_version', 'topic_id', 'request_id'} or not isinstance(platform, str)
                or platform not in matrix.CHANNELS or not isinstance(request_id, str)
                or not re.fullmatch(r'[0-9a-f-]{36}', request_id)):
            raise ValueError('平台创作提交参数无效')
        with s.LOCK:
            flow = _flow(owner, flow_id)
            master = matrix.get_master(owner, flow)
            if (not master['topic_id'] or data['topic_id'] != master['topic_id']
                    or type(data['master_version']) is not int or data['master_version'] != master['version']):
                raise s.Conflict('母版或选题已更新，请先核对并保存')
            if not master['body'].strip() or platform not in master['platforms']:
                raise ValueError('请保存母版正文并勾选要生成的平台')
            topic = _live(owner, master['topic_id'], {'studio_topic'})
            request = s.digest(f'matrix-run:{flow_id}:{master["id"]}:{master["version"]}:{platform}:{request_id}')
            drafts = [draft for draft in flow_draft_list(owner, flow_id, 'text')
                      if draft.get('topic_id') == master['topic_id'] and draft.get('creation_channel') == platform]
            draft_ids = {draft['id'] for draft in drafts}
            for job in matrix_jobs(owner, flow_id):
                if job['request_id'] == request or job['draft_id'] in draft_ids and job['status'] in {'queued', 'running'}:
                    return matrix_job_reply(owner, job['id'])
            format_name, words, _ = matrix.CHANNELS[platform]
            brief = matrix.request_brief(topic['title'], master, platform)
            draft = next((d for d in drafts if d.get('matrix_request') == request), None)
            if not draft:
                draft = save_draft(owner, {'title': f'{format_name} · {topic["title"][:48]}', 'tool': 'text',
                    'topic_id': topic['id'], 'creation_channel': platform,
                    'input': {'brief': brief, 'format': format_name, 'target_words': words},
                    'profile_id': matrix_profile_id(owner, flow), 'brand_id': flow.get('brand_id', '')}, flow_id)
                draft = s.put(owner, draft['kind'], {**draft, 'matrix_master_version': master['version'],
                              'matrix_request': request}, draft['id'], expected=draft['version'])
            result = endpoint('/api/studio/text/generate', 'POST').dependant.call(u=u, data={
                'flow_id': flow_id, 'draft_id': draft['id'], 'brief': brief, 'format': format_name,
                'target_words': words, 'profile_id': draft.get('profile_id', ''),
                'brand_id': draft.get('brand_id', ''), 'request_id': request})
            return matrix_job_reply(owner, result['id'])

    def flow_speech(owner, flow_id, content_id=''):
        row = _flow(owner, flow_id)
        source_id = content_id or row.get('content_id')
        source = _live(owner, source_id, {'content'}) if source_id else None
        if source and source.get('flow_id') != flow_id:
            raise s.Conflict('文稿不属于当前作品，请先导入副本')
        return row, source

    @app.get('/api/studio/flows/{flow_id}/speech')
    def speech_read(flow_id: str, content_id: str = '', u=Depends(user)):
        with s.LOCK:
            row, source = flow_speech(u['id'], flow_id, content_id)
            if not source:
                return {'text':'', 'source_field':'', 'needs_conversion':False, 'conversion_input':None}
            return {**speech_from_content(source), 'conversion_input':conversion_input(source)}

    @app.patch('/api/studio/flows/{flow_id}/drafts/{draft_id}')
    def flow_draft_patch(flow_id: str, draft_id: str, data: dict, u=Depends(user)):
        return save_draft(u['id'], data, flow_id, draft_id)

    @app.post('/api/studio/flows/{flow_id}/imports')
    def flow_import(flow_id: str, data: dict, u=Depends(user)):
        kinds = {'last_draft': _DRAFT_KINDS, 'content_id': {'content'},
                 'delivery_id': {'studio_delivery'},
                 **{field: {'studio_asset'} for field in ('visual_id', 'cover_id', 'video_id', 'audio_id')}}
        if set(data) - {'field', 'source_id', 'version'} or data.get('field') not in kinds:
            raise ValueError('请选择有效的作品字段与导入来源')
        with s.LOCK:
            row = _flow(u['id'], flow_id)
            if 'version' in data and (type(data['version']) is not int or data['version'] != row['version']):
                raise s.Conflict('作品已更新，请刷新后导入')
            field = data['field']
            obj = _live(u['id'], data.get('source_id'), kinds[field])
            asset_type = {'visual_id': 'image', 'cover_id': 'image', 'video_id': 'video', 'audio_id': 'audio'}.get(field)
            if asset_type and (obj.get('asset_type') != asset_type or obj.get('status') != 'ready'):
                raise ValueError('请选择可用的对应类型素材')
            if field == 'last_draft' and not _draft_path(obj):
                raise ValueError('此工具不能用于一站式创作')
            if field == 'delivery_id' and obj.get('topic_id') != row.get('topic_id'):
                raise ValueError('导入交付稿的选题须与当前作品一致')
            copied = _copy(u['id'], obj, flow_id)
            changes = {'assembled': 'no'}
            if field != 'delivery_id':
                changes[field] = copied['id']
            if field == 'last_draft':
                changes.update(last_draft_tool=_draft_path(copied), tool_path=_draft_path(copied))
            saved = s.put(u['id'], 'studio_flow', {**row, **changes}, flow_id, row['version'])
            name = 'draft' if field == 'last_draft' else 'delivery' if field == 'delivery_id' else 'content' if field == 'content_id' else 'asset'
            if name == 'asset':
                from .media_studio import _public
                copied = _public(copied)
            return {'flow': saved, name: copied}

    for path in ('/api/studio/text/generate', '/api/studio/generate'):
        route = endpoint(path, 'POST')
        original = route.dependant.call
        def generate(data, u, _original=original, _text=path == '/api/studio/text/generate', **kwargs):
            with s.LOCK:
                draft = _live(u['id'], data['draft_id'], _DRAFT_KINDS) if data.get('draft_id') else None
                flow_id = data.get('flow_id', '')
                task_id = data.get('origin_task_id') or data.get('task_id', '')
                if data.get('origin_task_id') and data.get('task_id') and data['origin_task_id'] != data['task_id']:
                    raise ValueError('任务归属参数不一致')
                if draft and draft.get('flow_id', '') != flow_id:
                    raise s.Conflict('生成草稿不属于当前创作范围')
                task_ids = _draft_task_ids(u['id'], draft) if draft else set()
                if task_ids and not task_id and not flow_id:
                    mapped = {task['id'] for task in s.list_(u['id'], 'task')
                              if draft['id'] in (task.get('media_outcomes') or {}).values()
                              and not task.get('archived')}
                    if len(mapped) == 1:
                        task_id = next(iter(mapped))
                if (task_ids and task_id not in task_ids) or (task_id and (task_id not in task_ids or flow_id)):
                    raise s.Conflict('生成草稿不属于当前任务')
                if task_id:
                    _live(u['id'], task_id, {'task'})
                if flow_id:
                    _flow(u['id'], flow_id)
                if data.get('content_id'):
                    content = _live(u['id'], data['content_id'], {'content'})
                    if content.get('task_id') or content.get('flow_id', '') != flow_id:
                        raise s.Conflict('原稿不属于当前创作范围，请手动导入副本')
                payload = {k: v for k, v in data.items() if k not in {'flow_id', 'task_id', 'origin_task_id'}}
                if _text:
                    payload = speech_generation_request(payload, draft)
                result = _original(data=payload, u=u, **kwargs)
                _sync_flow_outputs(u['id'])
                return result
        route.dependant.call = generate

    for path, method in [('/api/objects/{kind}', 'POST'), ('/api/objects/{id}', 'PATCH')]:
        object_route = next((route for route in app.routes if getattr(route, 'path', '') == path
                             and method in getattr(route, 'methods', set())), None)
        if object_route:
            original_object = object_route.dependant.call
            def object_save(data, u, _original=original_object, **kwargs):
                with s.LOCK:
                    old = s.get(u['id'], kwargs['id']) if 'id' in kwargs else {}
                    protected = ('flow_id', 'origin_task_id', 'task_id', 'studio_draft_id', 'draft_id', 'job_id', 'run_id') if old.get('kind', kwargs.get('kind')) == 'content' else ()
                    for key in protected:
                        if key in data and data[key] != old.get(key, ''):
                            raise ValueError('普通编辑接口不能创建或修改作品/任务归属')
                    return _original(data=data, u=u, **kwargs)
            object_route.dependant.call = object_save

DEFAULTS={
 'daily':'日常沟通与内部工作台协作。资料检索遵循所选范围，写入前展示待写入结果。',
 'qa':'知识库问答。检索本次资料范围，回答销售沟通、软件使用和电梯行业知识问题；不提出写入操作。',
 'writing':'根据所选资料撰写可编辑文稿。适配运营身份和目标读者，事实标明来源，观点与事实分开。',
 'research':'围绕问题梳理资料、证据与缺口，给出清楚的结论。未联网检索时不声称已查到最新信息。',
 'benchmark':'分析所选内容的结构、受众、论据和表达方式，给出可借鉴的方法，不照搬原文。',
 'topics':'根据资料和运营身份提出选题、目标读者、切入角度和参考依据。',
 'profile':'通过简短访谈明确定位、受众、观点与风格，每次只问1至2个问题；不把假设当作真实身份。'}

def infer(text):
    for mode,words in [('profile',['定位','访谈']),('benchmark',['对标','拆解','仿写']),('topics',['选题','选几个主题']),('writing',['写一','写稿','文稿','创作','脚本'])]:
        if any(w in text for w in words):return mode
    return 'research'

def register(app,user,error):
    _install_flow_routes(app, user)
    @app.post('/api/tasks/{id}/profile')
    @jobs.serialized
    def save_task_profile(id:str,data:dict,u=Depends(user)):
        owner=u['id'];task=s.get(owner,id)
        if task['kind']!='task' or task.get('archived'):error(400,'请选择有效对话')
        if task['version']!=data.get('task_version'):error(409,'对话已更新，请重新打开保存窗口核对')
        if not any(m.get('role')=='assistant' and m.get('text','').strip() for m in task.get('messages',[])):error(400,'请先完成定位沟通')
        if any(j.get('task_id')==id and j.get('status') in ['queued','running'] for j in s.list_(owner,'job')):error(409,'请等待对话完成后保存')
        fields={k:str(data.get(k,'')).strip() for k in ['title','position','audience','style','body']}
        if not fields['title'] or not fields['body']:error(400,'请填写身份名称和定位方案')
        if len(fields['title'])>160 or any(len(v)>60000 for v in fields.values()):error(400,'身份内容过长')
        old=s.get(owner,data['profile_id']) if data.get('profile_id') else None
        if old and (old['kind']!='profile' or old.get('archived')):error(400,'请选择有效身份')
        if old and old['version']!=data.get('profile_version'):error(409,'身份已被修改，请重新核对后保存')
        if not old and any(x.get('positioning_task_id')==id and not x.get('archived') for x in s.list_(owner,'profile')):error(409,'此对话已有身份，请选择更新已有身份')
        return s.put(owner,'profile',{**(old or {}),**fields,'status':'accepted','positioning_task_id':id,'positioning_task_version':task['version'],'positioning_confirmed_at':s.now()},old['id'] if old else None,old['version'] if old else None)

    @app.get('/api/prompts')
    def prompts(u=Depends(user)):
        return {'defaults':DEFAULTS,'overrides':s.config('prompts:'+u['id'],{})}

    @app.put('/api/prompts')
    def save_prompts(data:dict,u=Depends(user)):
        if any(k not in DEFAULTS or not isinstance(v,str) or len(v)>12000 for k,v in data.items()):error(400,'提示词类型无效或超过12000字符')
        s.set_config('prompts:'+u['id'],data);return {'ok':True}

    @app.post('/api/tasks/open')
    def open_task(data:dict,u=Depends(user)):
        text=str(data.get('title','')).strip()
        if len(text)>10000:error(400,'本次要求最多10000字')
        mode=data.get('mode') or 'auto'
        if mode not in {*DEFAULTS,'auto'}:error(400,'工作类型无效')
        refs=data.get('source_ids',[]);jobs.contextual_ids(u['id'],refs,data.get('profile_id'))
        scope=library.normalize_scope(u['id'],data.get('reference_scope'),refs)
        with s.LOCK:
            key=s.digest(str((text,mode,sorted(refs),data.get('profile_id') or '',scope)))
            old=next((x for x in s.list_(u['id'],'task') if (x.get('entry_key')==key or (x.get('title')==text[:60] and x.get('mode')==mode and sorted(x.get('source_ids',[]))==sorted(refs) and (x.get('profile_id') or '')==(data.get('profile_id') or ''))) and not x.get('archived')),None)
            if text and old and data.get('new') is not True:return old
            return s.export_object(u['id'],s.put(u['id'],'task',{'title':text[:160] or '新对话','initial_text':text,'messages':[],'mode':mode,'source_ids':refs,'reference_scope':scope,'profile_id':data.get('profile_id'),'entry_key':key,'created':s.now()}))

    @app.post('/api/objects/{id}/trash')
    @jobs.serialized
    def trash(id:str,u=Depends(user)):
        obj=s.get(u['id'],id)
        if obj['kind']=='folder' and any(not x.get('archived') and (x.get('folder_id')==id or x.get('parent_id')==id) for x in s.list_(u['id'])):error(409,'文件夹还有内容，请先移动条目或子文件夹；不会连带删除资料')
        if obj['kind']=='weread_subscription' and any(j.get('input',{}).get('subscription_id')==id and (j.get('status') in ['queued','running'] or j['id'] in jobs.CANCEL) for j in s.list_(u['id'],'job')):error(409,'请先暂停免费订阅并等待当前检查停止')
        if obj['kind']=='job' and (obj.get('status') in ['running','queued'] or id in jobs.CANCEL):error(409,'请先取消并等待执行任务停止')
        if obj['kind'] in ['wechat_article','source','knowledge','memory','task','content'] and any((j.get('status') in ['running','queued'] or j['id'] in jobs.CANCEL) and (id in j.get('input',{}).get('article_ids',[]) or id in j.get('input',{}).get('source_ids',[])) for j in s.list_(u['id'],'job')):error(409,'资料正在被任务使用，请先等待或取消任务')
        if any(j.get('task_id')==id and j.get('status') in ['running','queued'] for j in s.list_(u['id'],'job')):error(409,'会话仍在执行，请先取消')
        return s.put(u['id'],obj['kind'],{**obj,'archived':True,'trashed_at':s.now()},id,obj['version'])

    @app.post('/api/objects/{id}/restore')
    def restore(id:str,u=Depends(user)):
        obj=s.get(u['id'],id)
        return s.put(u['id'],obj['kind'],{**obj,'archived':False,'trashed_at':None},id,obj['version'])

    @app.post('/api/tasks/{id}/distill')
    @jobs.serialized
    def distill(id:str,u=Depends(user)):
        owner=u['id'];task=s.get(owner,id)
        if task['kind']!='task' or task.get('archived'):error(400,'请选择有效对话')
        if not task.get('messages'):error(400,'这段对话暂无内容')
        model=g.select(owner,'knowledge');version=task['version']
        def run(progress,event):
            progress('整理本次对话的一份知识摘要')
            answer=g.generate(model,[{'role':'system','content':jobs.POLICY},{'role':'user','content':'将下面对话整理成一份Markdown摘要，区分用户确认事项、AI建议和未验证内容，保留时间与适用范围，不虚构外部事实。\n'+s.object_body(task)}])
            if event.is_set():return {'cancelled':True}
            with s.LOCK:
                current=s.get(owner,id)
                if current.get('archived'):raise ValueError('对话已删除，未保存摘要')
                previous=next((x for x in s.list_(owner,'source') if x.get('distilled_task')==id and not x.get('archived')),None)
                if previous and previous.get('body')!=previous.get('generated_body'):raise ValueError('已有摘要已手工修改，请先另存，避免覆盖你的编辑')
                obj=s.put(owner,'source',{'title':'对话摘要 · '+task['title'],'body':answer,'generated_body':answer,'source_ids':[id],'distilled_task':id,'task_version':version,'source_type':'手动提炼的对话摘要','status':'ready'},previous['id'] if previous else None)
                obj=s.export_object(owner,obj)
            return {'source_id':obj['id']}
        if any(j.get('input',{}).get('distilled_task')==id and j.get('status') in ['queued','running'] for j in s.list_(owner,'job')):error(409,'正在提炼这段对话')
        return jobs.start(owner,'提炼对话摘要',run,{'distilled_task':id})

    @app.post('/api/import/batch')
    def batch(data:dict,u=Depends(user)):
        urls=list(dict.fromkeys(re.findall(r'https?://[^\s<>]+',str(data.get('urls','')))))
        if not urls or len(urls)>100:error(400,'请提供1至100个链接，每行一个')
        benchmark=data.get('benchmark_id')
        if benchmark and s.get(u['id'],benchmark)['kind']!='benchmark':error(400,'请选择对标账号')
        if benchmark and s.get(u['id'],benchmark).get('platform') in ('抖音','douyin'):error(400,'抖音主页不是文章正文，请到对标作品库获取作品并下载媒体')
        def run(progress,event):
            from .app import import_text
            results=[]
            for i,url in enumerate(urls):
                if event.is_set():break
                progress(f'正在采集 {i+1}/{len(urls)}；成功 '+str(sum(x['status']=='done' for x in results)))
                try:
                    article=network.article(url)
                    if data.get('expected_publisher_biz') and article.get('publisher_biz')!=data['expected_publisher_biz']:
                        raise ValueError('原文发布账号与所选博主不一致或无法核实，未保存此文章')
                    obj=import_text({**article,'benchmark_id':benchmark,'source_type':'批量采集','acquisition_origin':'manual_url','acquisition_provider':'public'},u)
                    results.append({'url':url,'status':'done','source_id':obj['id'],'title':obj['title']})
                except Exception as e:results.append({'url':url,'status':'failed','reason':str(e) if isinstance(e,ValueError) else '读取失败：请检查网络或平台登录限制'})
            success=sum(x['status']=='done' for x in results)
            result={'items':results,'success':success,'failed':len(results)-success,'total':len(urls)}
            s.put(u['id'],'collection',{'title':'批量采集结果','benchmark_id':benchmark,**result})
            if not success and not event.is_set():raise ValueError('没有采集成功的文章，请查看采集记录中的失败原因')
            return result
        return jobs.start(u['id'],'批量采集文章',run,{**data,'action':'batch','trigger':'manual_url'})

    return {'batch':batch,'distill':distill}
