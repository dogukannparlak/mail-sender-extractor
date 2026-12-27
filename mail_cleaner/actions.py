"""Arşiv, etiket, okundu, işlem geçmişi ve Gmail filtrelerine yönelik JSON API."""
from functools import wraps

from flask import Blueprint, jsonify
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

from . import accounts, activity, filters, mailbox, protected, state
from .gmail import gmail_execute
from .i18n import t
from .web import _current_paths, _json_body, _mutation_response, _senders_request, _validated_scope, handle_errors

bp = Blueprint('actions', __name__)


@bp.route('/api/action', methods=['POST'])
@handle_errors
def api_action():
    body, paths, senders, emails = _senders_request()
    action = body.get('action')
    label_id = body.get('label_id')
    scope = _validated_scope(body)
    events = {'archive': 'arsiv', 'label': 'etiket', 'read': 'okundu'}
    if not isinstance(action, str) or action not in events:
        raise ValueError(t('err.action_invalid'))
    protected.reject_protected(paths, emails)

    def operation(progress):
        try:
            result = mailbox.modify_senders(paths, senders, emails, scope, action, label_id, progress, body.get('confirm_token'))
        except Exception as exc:
            activity.record(paths, events[action], kapsam=scope, gonderenler=emails, hata=str(exc) or type(exc).__name__)
            raise
        activity.record(paths, events[action], kapsam=scope, toplam=result['total_changed'],
                        gonderenler={d['email']: d['changed'] for d in result['details']})
        return result

    return _mutation_response(paths, action, operation)


@bp.route('/api/labels', methods=['GET', 'POST'])
@handle_errors
def api_labels():
    from flask import request

    body = _json_body()
    paths = _current_paths(body)
    service = accounts.get_service(paths.account)
    if request.method == 'GET':
        return jsonify(labels=mailbox.user_labels(service))
    name = body.get('name')
    if not isinstance(name, str) or not name.strip():
        raise ValueError(t('err.label_name_required'))
    with state.mutation(paths.account):
        label = gmail_execute(service.users().labels().create(userId='me', body={'name': name.strip()}),
                              'labels.create', service)
    return jsonify(label=label)


@bp.get('/api/undo/history')
@handle_errors
def api_undo_history():
    return jsonify(actions=mailbox.undo_history(_current_paths()))


def filter_permission_errors(view):
    """Filtre oturumunun sona ermesi normal posta kutusu oturumunu etkilemesin."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except RefreshError:
            return jsonify(permission=False, error=t('err.filter_permission')), 403
        except HttpError as exc:
            if exc.status_code in (401, 403):
                return jsonify(permission=False, error=t('err.filter_permission')), 403
            raise
    return wrapped


@bp.get('/api/filters')
@handle_errors
@filter_permission_errors
def api_filters():
    return jsonify(filters.list_managed(_current_paths()))


@bp.post('/api/filters')
@bp.post('/api/filters/create')
@handle_errors
@filter_permission_errors
def api_create_filter():
    body = _json_body()
    paths = _current_paths(body)
    with state.mutation(paths.account):
        entry = filters.create_filter(paths, body.get('sender'), body.get('action'), body.get('label_id'),
                                      body.get('confirm_trash'))
        activity.record(paths, 'filtre_eklendi', sender=entry['sender'], action=entry['action'])
    return jsonify(filter=entry)


@bp.post('/api/filters/remove')
@handle_errors
@filter_permission_errors
def api_remove_filter():
    body = _json_body()
    paths = _current_paths(body)
    with state.mutation(paths.account):
        result = filters.remove_filter(paths, body.get('id'))
        activity.record(paths, 'filtre_kaldirildi', id=result['removed'])
    return jsonify(result)
