"""Owner-facing read-only view over a plan, counted records, and a watch decision."""
import re
from collections import Counter

_WEIGHTS = {'D1': 20, 'D2': 40, 'D3': 20, 'D4': 20}
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
_HOLD = {
    'global_hold': 'общая остановка',
    'already_unknown': 'результат пока неизвестен',
    'already_blocked': 'задача приостановлена',
    'dependency_unfinished': 'сначала нужно закончить другую задачу',
    'path_reserved': 'эти файлы уже заняты',
    'parallel_limit': 'достаточно задач в работе',
    'owner_unavailable': 'назначенный помощник недоступен',
    'no_eligible_worker': 'нет подходящего свободного помощника',
}
_ACTION = {
    'hold': 'Не продолжать без проверки.',
    'inspect_event': 'Проверить новое сообщение.',
    'check_deadline': 'Проверить задачу: наступил срок.',
    'health_check': 'Проверить связь.',
    'wait': 'Ждать.',
}
_WHY = {
    'stop_requested': 'Получена просьба остановиться.',
    'unknown_state': 'Что произошло, пока неизвестно.',
    'clock_rollback': 'Время в записях не совпадает.',
    'missing_active_deadline': 'Для задачи не указан срок.',
}


def _require(ok):
    if not ok:
        raise ValueError('Данные для отчёта неполны или противоречат друг другу.')


def _mapping(d, required):
    _require(type(d) is dict and required <= d.keys())


def _count(n):
    _require(type(n) is int and n >= 0)


def _identifier(s):
    _require(type(s) is str and _ID.fullmatch(s) is not None)


def _reason(s):
    _require(type(s) is str and 0 < len(s) <= 128)


def _valid_path(s):
    return (type(s) is str and 0 < len(s) and not any(ord(c)<32 or ord(c)==127 for c in s)
            and '\\' not in s and ':' not in s and all(x not in ('', '.', '..') for x in s.split('/')))


def _advice(a):
    _mapping(a, {'schema', 'source_sha', 'advisory_only', 'dispatch', 'proposals', 'holds',
                 'active', 'closed', 'weights'})
    _require(a['schema'] == 'ssfx.lean.advice.v1' and type(a['source_sha']) is str and
             re.fullmatch(r'[0-9a-f]{40}', a['source_sha']) is not None)
    _require(a['advisory_only'] is True and a['dispatch'] is False)
    _require(type(a['weights']) is dict and a['weights'] == _WEIGHTS and
             all(type(n) is int for n in a['weights'].values()))
    _count(a['active'])
    _count(a['closed'])
    _require(type(a['proposals']) is list and len(a['proposals']) <= 4 and type(a['holds']) is list)
    seen, helpers, delays = set(), set(), Counter()
    for p in a['proposals']:
        _mapping(p, {'id', 'dot', 'paths', 'points'})
        _identifier(p['id'])
        _require(type(p['dot']) is str and p['dot'] in _WEIGHTS and p['dot'] not in helpers)
        _require(p['id'] not in seen and type(p['points']) is int and 1 <= p['points'] <= 100)
        _require(type(p['paths']) is list and all(_valid_path(s) for s in p['paths']))
        seen.add(p['id'])
        helpers.add(p['dot'])
    for h in a['holds']:
        _mapping(h, {'id', 'reason'})
        _identifier(h['id'])
        _require(h['id'] not in seen)
        _reason(h['reason'])
        seen.add(h['id'])
        delays[_HOLD.get(h['reason'], 'причину нужно проверить')] += 1
    return helpers, delays


def _stats(d):
    fields = ('events','accepted','known_bytes','unknown_bytes')
    _mapping(d, set(fields))
    for k in fields:
        _count(d[k])
    _require(d['accepted'] <= d['events'] and d['unknown_bytes'] <= d['events'])
    _require(d['events'] != d['unknown_bytes'] or d['known_bytes'] == 0)
    if 'total_bytes' in d:
        val = d['total_bytes']
        _require(val is None if d['unknown_bytes'] else type(val) is int and val == d['known_bytes'])
    return fields


def _metrics(m):
    fields = _stats(m)
    _mapping(m, {'by_dot','quota_known'})
    _require(m['quota_known'] is False and type(m['by_dot']) is dict)
    sums = dict.fromkeys(fields, 0)
    for dot, row in m['by_dot'].items():
        _require(type(dot) is str and dot in _WEIGHTS)
        _stats(row)
        for k in fields:
            sums[k] += row[k]
    _require(all(sums[k] == m[k] for k in fields))


def render(advice: dict, metrics: dict, watch: dict) -> str:
    """Summarize supplied records; no reading files, posting, or provider calls."""
    helpers, delays = _advice(advice)
    _metrics(metrics)
    _mapping(watch, {'action', 'dispatch', 'retry', 'reason'})
    _require(watch['dispatch'] is False and watch['retry'] is False and
             type(watch['action']) is str and watch['action'] in _ACTION)
    _reason(watch['reason'])
    lines = ['Это план. Он ничего не отправляет.',
             'Предложено поручений: ' + str(len(helpers)) + '.']
    if helpers:
        lines.append('Кому предлагается: ' + ', '.join('Дот'+d[1:]+' ('+d+')' for d in sorted(helpers)) + '.')
    lines.append('Отложено: ' + str(len(advice['holds'])) + '.')
    if delays:
        lines.append('Причины: ' + '; '.join(f'{label}: {n}' for label,n in sorted(delays.items())) + '.')
    lines.extend([
        f"По списку задач: в работе или на паузе: {advice['active']}; закрыто: {advice['closed']}.",
        f"Принято результатов: {metrics['accepted']} (по переданным записям, не по предложениям).",
        f"Записей: {metrics['events']}. Учтённый размер: {metrics['known_bytes']} байт.",
        f"Размер неизвестен для записей: {metrics['unknown_bytes']}. Расход лимита не измерен.",
        'Следующий шаг: ' + _ACTION[watch['action']],
    ])
    if watch['action'] == 'hold' and watch['reason'] in _WHY:
        lines.append(_WHY[watch['reason']])
    return '\n'.join(lines)
