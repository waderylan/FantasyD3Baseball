"""Atomic catalog imports. Game identity is date, teams, and game number."""

import datetime
import hmac
import json
import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.core.exceptions import RequestDataTooBig, ValidationError
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import HittingGameLog, PitchingGameLog, Player, RealGame, RealTeam, ScheduledGame
from .schedule_identity import preserve_schedule_metadata
from .extra_statistics import validate_optional_statistics

logger = logging.getLogger(__name__)
HITTING_FIELDS = ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')
PITCHING_FIELDS = ('outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr')
DECISION_FIELDS = ('win', 'loss', 'save_game')
MAX_RECORDS = 5000


def _error(message):
    raise ValidationError(message)


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _error(f'Duplicate JSON key: {key}.')
        result[key] = value
    return result


def _object(value, label):
    if not isinstance(value, dict):
        _error(f'{label} must be an object.')
    return value


def _text(value, label, maximum=150, optional=False):
    if not isinstance(value, str) or len(value.strip()) > maximum or (not optional and not value.strip()):
        _error(f'{label} must be a string of 1 to {maximum} characters.')
    return value.strip()


def _integer(value, label, minimum=0, maximum=100000):
    if type(value) is not int or not minimum <= value <= maximum:
        _error(f'{label} must be an integer from {minimum} to {maximum}.')
    return value


def _date(value, label):
    if not isinstance(value, str):
        _error(f'{label} must use YYYY-MM-DD.')
    try:
        parsed = datetime.date.fromisoformat(value)
    except ValueError:
        _error(f'{label} must use YYYY-MM-DD.')
    if parsed.isoformat() != value or not 1900 <= parsed.year <= 2200:
        _error(f'{label} must use YYYY-MM-DD with a year from 1900 to 2200.')
    return parsed


def canonical_source_url(value, *, maximum=500):
    if value in (None, ''):
        return None
    value = _text(value, 'source URL', maximum=maximum)
    try:
        parts = urlsplit(value)
        valid = parts.scheme.lower() in ('http', 'https') and parts.hostname and not parts.username and not parts.password
        parts.port
    except ValueError:
        valid = False
    if not valid:
        _error('Source URLs must be absolute HTTP or HTTPS URLs without credentials.')
    query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
             if not key.lower().startswith('utm_') and key.lower() not in {'fbclid', 'gclid'}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, urlencode(query), ''))


def _sport(value):
    if value not in ('baseball', 'softball'):
        _error('Sport must be baseball or softball.')
    return value


def _team(abbreviation, label, sport='baseball'):
    abbreviation = _text(abbreviation, label, 10)
    try:
        return RealTeam.objects.get(abbreviation=abbreviation, sport=sport)
    except RealTeam.DoesNotExist:
        _error(f'{label}: unknown team {abbreviation}. Import its roster first.')


def _player(data, game_date, participants, label, sport):
    data = _object(data, label)
    first = _text(data.get('player_first_name'), f'{label}.player_first_name', 50)
    last = _text(data.get('player_last_name'), f'{label}.player_last_name', 50)
    team = _team(data.get('player_team'), f'{label}.player_team', sport)
    if team.pk not in participants:
        _error(f'{label}: player team is not playing in this game.')
    season = _integer(data.get('player_season', game_date.year), f'{label}.player_season', 1900, 2200)
    if season != game_date.year:
        _error(f'{label}: player season must match game year.')
    source_id = _text(data.get('player_source_id', ''), f'{label}.player_source_id', 100, optional=True)
    try:
        if source_id:
            return Player.objects.get(source_id=source_id, real_team=team, season=season)
        return Player.objects.get(first_name__iexact=first, last_name__iexact=last, real_team=team, season=season)
    except Player.DoesNotExist:
        _error(f'{label}: player {first} {last} ({team.abbreviation}, {season}) not found. Import its roster first.')
    except Player.MultipleObjectsReturned:
        _error(f'{label}: player identity is ambiguous; fix the catalog before importing.')


def validate_log_statistics(raw, *, pitching=False, label='Statistics'):
    """Validate a complete raw line without looking up or writing catalog rows."""
    fields = PITCHING_FIELDS if pitching else HITTING_FIELDS
    stats = {field: _integer(raw.get(field), f'{label}.{field}') for field in fields}
    if not pitching:
        if stats['hits'] > stats['ab'] or stats['doubles'] + stats['triples'] + stats['hr'] > stats['hits']:
            _error(f'{label}: extra-base hits must not exceed hits, and hits must not exceed at-bats.')
    else:
        for field in DECISION_FIELDS:
            if type(raw.get(field)) is not bool:
                _error(f'{label}.{field} must be a JSON boolean.')
            stats[field] = raw[field]
        if stats['er'] > stats['runs'] or sum(stats[field] for field in DECISION_FIELDS) > 1:
            _error(f'{label}: earned runs cannot exceed runs; pitcher decisions must be mutually exclusive.')
    try:
        stats.update(validate_optional_statistics({**raw, **stats}, pitching=pitching))
    except ValueError as exc:
        _error(f'{label}: {exc}')
    return stats


def _logs(data, key, model, date, participants, label, sport):
    values = data.get(key, [])
    if not isinstance(values, list) or len(values) > 1000:
        _error(f'{label}.{key} must be a list of at most 1000 logs.')
    parsed, seen = [], set()
    for index, raw in enumerate(values):
        prefix = f'{label}.{key}[{index}]'
        player = _player(raw, date, participants, prefix, sport)
        if player.pk in seen:
            _error(f'{prefix}: duplicate player log.')
        seen.add(player.pk)
        stats = validate_log_statistics(raw, pitching=model is PitchingGameLog, label=prefix)
        parsed.append((player, stats))
    return parsed


def _validated_game(raw, label):
    raw = _object(raw, label)
    sport = _sport(raw.get('sport', 'baseball'))
    date = _date(raw.get('date'), f'{label}.date')
    home = _team(raw.get('home_team'), f'{label}.home_team', sport)
    away = _team(raw.get('away_team'), f'{label}.away_team', sport)
    if home == away:
        _error(f'{label}: home and away teams must differ.')
    number = _integer(raw.get('game_number', 1), f'{label}.game_number', 1, 20)
    source_url = canonical_source_url(raw.get('source_url'))
    participants = {home.pk, away.pk}
    hitting = _logs(raw, 'hitting_logs', HittingGameLog, date, participants, label, sport)
    pitching = _logs(raw, 'pitching_logs', PitchingGameLog, date, participants, label, sport)
    winning = [player.real_team_id for player, stats in pitching if stats['win']]
    if len(winning) > 1:
        _error(f'{label}: a game cannot have multiple winning pitchers.')
    winner = _team(raw['winner'], f'{label}.winner', sport).pk if raw.get('winner') else (winning[0] if winning else None)
    if winner is not None and winner not in participants:
        _error(f'{label}: winner must be a participating team.')
    if winning and winner != winning[0]:
        _error(f'{label}: winner disagrees with winning pitcher.')
    replace = raw.get('replace_logs', False)
    if type(replace) is not bool:
        _error(f'{label}.replace_logs must be a JSON boolean.')
    if replace and ('hitting_logs' not in raw or 'pitching_logs' not in raw):
        _error(f'{label}: replace_logs requires both hitting_logs and pitching_logs.')
    return {'date': date, 'home_team': home, 'away_team': away, 'game_number': number,
            'source_url': source_url, 'winner_id': winner, 'hitting': hitting, 'pitching': pitching,
            'replace': replace, 'winner_supplied': 'winner' in raw}


def _authorize_and_parse(request, key):
    secret = settings.INGEST_SECRET
    if not secret:
        return None, JsonResponse({'error': 'Ingest is not configured.'}, status=503)
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer ') or not hmac.compare_digest(auth[7:].encode(), secret.encode()):
        return None, JsonResponse({'error': 'Unauthorized.'}, status=401)
    if request.content_type != 'application/json':
        return None, JsonResponse({'error': 'Content-Type must be application/json.'}, status=415)
    try:
        payload = json.loads(request.body, object_pairs_hook=_json_object,
                             parse_constant=lambda value: _error('Nonfinite JSON numbers are invalid.'))
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError, RecursionError):
        return None, JsonResponse({'error': 'Invalid JSON.'}, status=400)
    except RequestDataTooBig:
        return None, JsonResponse({'error': 'Payload is too large.'}, status=413)
    if not isinstance(payload, dict) or not isinstance(payload.get(key), list) or len(payload[key]) > MAX_RECORDS:
        return None, JsonResponse({'error': f'Payload must contain a {key} list of at most {MAX_RECORDS} records.'}, status=400)
    sport = payload.get('sport', 'baseball')
    if sport not in ('baseball', 'softball'):
        return None, JsonResponse({'error': 'Sport must be baseball or softball.'}, status=400)
    return [{**record, 'sport': record.get('sport', sport)} if isinstance(record, dict) else record
            for record in payload[key]], None


@csrf_exempt
@require_POST
def ingest(request):
    raw, error = _authorize_and_parse(request, 'games')
    if error is not None:
        return error
    try:
        with transaction.atomic():
            games = [_validated_game(game, f'games[{i}]') for i, game in enumerate(raw)]
            participants = {data[key].pk for data in games for key in ('home_team', 'away_team')}
            list(RealTeam.objects.select_for_update().filter(pk__in=participants).order_by('pk'))
            seen, urls, affected = set(), set(), set()
            for data in games:
                identity = (data['date'], tuple(sorted((data['home_team'].pk, data['away_team'].pk))), data['game_number'])
                if identity in seen or (data['source_url'] and data['source_url'] in urls):
                    _error('Duplicate game identity or source URL in request.')
                seen.add(identity)
                if data['source_url']:
                    urls.add(data['source_url'])
                lookup = {field: data[field] for field in ('date', 'home_team', 'away_team', 'game_number')}
                game = RealGame.objects.select_for_update().filter(**lookup).first()
                if game is None and RealGame.objects.filter(date=data['date'], game_number=data['game_number'],
                        home_team=data['away_team'], away_team=data['home_team']).exists():
                    _error('A game already has these participants, date and game number with reversed home/away. Reconcile its source identity first.')
                by_url = RealGame.objects.select_for_update().filter(source_url=data['source_url']).first() if data['source_url'] else None
                if by_url and (game is None or by_url.pk != game.pk):
                    _error('Source URL already identifies a different game. Correct the date, teams, or game number.')
                if game is None:
                    game = RealGame.objects.create(**lookup, source_url=data['source_url'])
                elif not game.source_url and data['source_url']:
                    game.source_url = data['source_url']
                for model, key in ((HittingGameLog, 'hitting'), (PitchingGameLog, 'pitching')):
                    if data['replace']:
                        model.objects.filter(game=game).exclude(player_id__in=[p.pk for p, _ in data[key]]).delete()
                    for player, stats in data[key]:
                        model.objects.update_or_create(game=game, player=player, defaults=stats)
                        affected.add(player.pk)
                winning = list(PitchingGameLog.objects.filter(game=game, win=True).values_list('player__real_team_id', flat=True))
                if len(winning) > 1:
                    _error('Stored game would have multiple winning pitchers; send a complete replacement.')
                if data['winner_supplied'] or data['replace']:
                    game.winner_id = data['winner_id']
                elif winning:
                    game.winner_id = winning[0]
                if winning and game.winner_id != winning[0]:
                    _error('Stored winner disagrees with winning pitcher.')
                game.save(update_fields=['source_url', 'winner'])
    except ValidationError as exc:
        return JsonResponse({'error': ' '.join(exc.messages)}, status=400)
    except IntegrityError:
        logger.warning('Conflicting catalog identity during stats import.')
        return JsonResponse({'error': 'Conflicting catalog identity. No records were imported.'}, status=409)
    return JsonResponse({'status': 'ok', 'games_processed': len(games), 'players_updated': len(affected), 'warnings': []})


def _validated_schedule(raw, label):
    from .models import Conference
    raw = _object(raw, label)
    sport = _sport(raw.get('sport', 'baseball'))
    date = _date(raw.get('date'), f'{label}.date')
    event_id = _text(raw.get('source_event_id'), f'{label}.source_event_id', 200)
    status = _text(raw.get('status'), f'{label}.status', 12)
    if status not in dict(ScheduledGame._meta.get_field('status').choices):
        _error(f'{label}: unknown game status.')
    conference = None
    if raw.get('conference'):
        try:
            conference = Conference.objects.get(slug=_text(raw['conference'], f'{label}.conference', 50))
        except Conference.DoesNotExist:
            _error(f'{label}: unknown conference.')
        if not event_id.startswith(f'{conference.slug}:'):
            _error(f'{label}: source_event_id must start with the conference slug and a colon.')
        parts = event_id.split(':')
        if len(parts) > 1 and parts[1] in {'baseball', 'softball'} and parts[1] != sport:
            _error(f'{label}: event ID sport differs from its payload sport.')
    result = {'date': date, 'conference': conference, 'status': status, 'sport': sport,
              'game_number': _integer(raw.get('game_number', 1), f'{label}.game_number', 1, 20),
              'away_team_name': _text(raw.get('away_team_name'), f'{label}.away_team_name'),
              'home_team_name': _text(raw.get('home_team_name'), f'{label}.home_team_name'),
              'game_time': _text(raw.get('game_time', ''), f'{label}.game_time', 30, optional=True),
              'box_score_url': canonical_source_url(raw.get('box_score_url')) or ''}
    if result['home_team_name'].casefold() == result['away_team_name'].casefold():
        _error(f'{label}: home and away teams must differ.')
    for field in ('away_score', 'home_score'):
        result[field] = None if raw.get(field) is None else _integer(raw[field], f'{label}.{field}', 0, 1000)
    if status == 'FINAL' and (result['away_score'] is None or result['home_score'] is None):
        _error(f'{label}: final games require both scores.')
    if 'source_url' in raw:
        result['source_url'] = canonical_source_url(_text(raw['source_url'], f'{label}.source_url', 1200, optional=True), maximum=1200) or ''
    if 'source_timezone' in raw:
        result['source_timezone'] = _text(raw['source_timezone'], f'{label}.source_timezone', 40, optional=True)
    if 'start_time_utc' in raw:
        result['start_time_utc'] = None
        if raw['start_time_utc'] is not None:
            try:
                value = datetime.datetime.fromisoformat(raw['start_time_utc'].replace('Z', '+00:00'))
                if value.tzinfo is None:
                    raise ValueError('UTC start requires an explicit offset.')
                result['start_time_utc'] = value.astimezone(datetime.timezone.utc)
            except (ValueError, TypeError, AttributeError):
                _error(f'{label}: start_time_utc must be a valid timestamp with an explicit offset.')
    if 'source_details' in raw:
        details = _object(raw['source_details'], f'{label}.source_details')
        try:
            if len(json.dumps(details, allow_nan=False)) > 16000:
                _error(f'{label}: source details exceed 16000 characters.')
        except (TypeError, ValueError):
            _error(f'{label}: source details must contain valid JSON values.')
        result['source_details'] = details
    return event_id, result


@csrf_exempt
@require_POST
def ingest_schedule(request):
    raw, error = _authorize_and_parse(request, 'schedule')
    if error is not None:
        return error
    try:
        with transaction.atomic():
            records = [_validated_schedule(row, f'schedule[{i}]') for i, row in enumerate(raw)]
            seen = set()
            for event_id, defaults in records:
                if event_id in seen:
                    _error('Duplicate schedule event ID in request.')
                seen.add(event_id)
                existing = ScheduledGame.objects.select_for_update().filter(source_event_id=event_id).first()
                if existing and existing.conference_id != (defaults['conference'].pk if defaults['conference'] else None):
                    _error('Schedule event ID belongs to a different conference.')
                if existing and existing.sport != defaults['sport']:
                    _error('Schedule event ID belongs to a different sport.')
                if existing and existing.date.year != defaults['date'].year:
                    _error('Schedule event ID belongs to a different season.')
                preserve_schedule_metadata(existing, defaults)
                ScheduledGame.objects.update_or_create(source_event_id=event_id, defaults=defaults)
    except ValidationError as exc:
        return JsonResponse({'error': ' '.join(exc.messages)}, status=400)
    except IntegrityError:
        return JsonResponse({'error': 'Conflicting schedule identity. No records were imported.'}, status=409)
    return JsonResponse({'status': 'ok', 'games_upserted': len(records), 'warnings': []})
