"""Deterministic managers exercise normal CSRF-protected application routes."""
import datetime as dt
import hashlib

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.urls import reverse

from competition.models import (CoachRosterEntry, Draft, Invitation, League, RosterEntry,
                                SLOT_ELIGIBLE, SLOT_LIMITS, Team, Trade, default_scoring)
from competition.operations_models import default_features
from competition.services import eligible_coaches, eligible_players
from simulation.events import perform_action
from simulation.models import ActionEvent


_CLIENTS = {}


def _credentials(run, number):
    username = f'sim{run.pk}manager{number}'
    digest = hashlib.sha256(f'{run.pk}:{run.config.get("seed", 2026)}:manager:{number}:local-simulation'.encode()).hexdigest()
    return username, f'Sim!{digest[:30]}Aa9'


def _new_client(number):
    # Separate loopback clients represent separate users without bypassing the
    # real authentication/IP throttles or leaving the isolated application.
    return Client(enforce_csrf_checks=True, HTTP_HOST='127.0.0.1', REMOTE_ADDR=f'127.0.0.{number + 2}')


def _post(client, url, values, *, csrf=True):
    token = client.cookies.get(settings.CSRF_COOKIE_NAME)
    if token is None:
        client.get(reverse('competition:login'))
        token = client.cookies.get(settings.CSRF_COOKIE_NAME)
    headers = {'HTTP_REFERER': 'http://127.0.0.1' + url}
    if csrf and token is not None:
        headers['HTTP_X_CSRFTOKEN'] = token.value
    response = client.post(url, values, **headers)
    if response.status_code >= 500:
        raise AssertionError(f'Application request failed with HTTP {response.status_code}.')
    return response


def _client(run, number):
    key = (str(connection.settings_dict['NAME']), run.pk, str(run.created_at), number)
    client = _CLIENTS.get(key)
    if client is not None and client.get(reverse('competition:leagues')).status_code == 200:
        return client
    client = _new_client(number)
    client.get(reverse('competition:login'))
    username, password = _credentials(run, number)
    response = _post(client, reverse('competition:login'), {'username': username, 'password': password})
    if response.status_code != 302 or client.get(reverse('competition:leagues')).status_code != 200:
        raise AssertionError('Synthetic manager could not authenticate through the normal login form.')
    _CLIENTS[key] = client
    return client


def _event(run, key, callback, *, date, phase, kind, actor=None, league=None, payload=None):
    return perform_action(run, key, callback, date=date, phase=phase, kind=kind,
                          actor=actor, league=league, payload=payload)


def _users(run):
    return [get_user_model().objects.get(pk=row['id']) for row in run.manager_summary['actors']]


def _leagues(run):
    return list(League.objects.filter(pk__in=[row['id'] for row in run.manager_summary['leagues']]).order_by('pk'))


def _summary(run, actors, leagues, *, deferred=()):
    return {'actors': [{'id': actor.pk, 'username': actor.username, 'synthetic': True,
                       'team_ids': list(Team.objects.filter(owner=actor, league__in=leagues).values_list('pk', flat=True))}
                      for actor in actors],
            'leagues': [{'id': league.pk, 'name': league.name, 'sport': league.sport,
                         'visibility': league.visibility, 'status': league.status,
                         'team_ids': list(league.teams.order_by('pk').values_list('pk', flat=True))}
                        for league in leagues],
            'deferred': list(deferred), 'teams_per_league': int(run.config.get('teams_per_league', 4)),
            'roster_size': int(run.config.get('roster_size', 18))}


def bootstrap_managers(run):
    """Create accounts and competitions through the same routes as real users."""
    count = int(run.config.get('teams_per_league', 4))
    roster_size = int(run.config.get('roster_size', 18))
    if not 2 <= count <= 32 or not 1 <= roster_size <= 18:
        raise ValueError('Simulation requires 2-32 managers per league and 1-18 roster slots.')
    actors = []
    for number in range(count + 1):  # The last account remains an outsider.
        def register(number=number):
            username, password = _credentials(run, number)
            if get_user_model().objects.filter(username=username).exists():
                raise AssertionError('Synthetic username exists without its completed signup event.')
            client = _new_client(number)
            client.get(reverse('competition:register'))
            response = _post(client, reverse('competition:register'),
                             {'username': username, 'password1': password, 'password2': password})
            user = get_user_model().objects.filter(username=username).first()
            if response.status_code != 302 or user is None:
                raise AssertionError('Normal signup did not create the synthetic manager.')
            return {'id': user.pk, 'username': username, 'http_status': response.status_code}
        item = _event(run, f'bootstrap:signup:{number}', register, date=run.start_date,
                      phase='bootstrap', kind='signup', payload={'manager_number': number})
        actors.append(get_user_model().objects.get(pk=item['id']))
    leagues = []
    from league.models import Conference
    requested = run.config['conferences']
    pool = Conference.objects.filter(is_sample=False)
    if requested != ['all']:
        pool = pool.filter(slug__in=requested)
    conferences = list(pool.values_list('pk', flat=True))
    if not conferences or (requested != ['all'] and len(conferences) != len(set(requested))):
        raise AssertionError('Simulation conferences are not all configured official sources.')
    for sport in run.config['sports']:
        for visibility in ('private', 'public'):
            name = f'Simulation {run.pk} {sport} {visibility}'
            def create(sport=sport, visibility=visibility, name=name):
                client = _client(run, 0)
                response = _post(client, reverse('competition:league_create'), {'name': name,
                    'team_name': f'Manager 1 {sport}', 'season': run.season, 'sport': sport,
                    'conferences': conferences, 'roster_size': roster_size,
                    'visibility': visibility, 'max_teams': count})
                league = League.objects.filter(name=name, commissioner=actors[0], sport=sport, season=run.season).first()
                if response.status_code != 302 or league is None:
                    raise AssertionError('Normal league creation failed.')
                return {'league_id': league.pk, 'http_status': response.status_code}
            item = _event(run, f'bootstrap:league:{sport}:{visibility}', create, date=run.start_date,
                phase='bootstrap', kind='league_create', actor=actors[0], payload={'sport': sport, 'visibility': visibility})
            league = League.objects.get(pk=item['league_id'])
            invitation_id = None
            if visibility == 'private':
                def invite(league=league):
                    response = _post(_client(run, 0), reverse('competition:settings', args=[league.pk]),
                        {'action': 'invite', 'max_uses': count - 1, 'days': 30})
                    invitation = Invitation.objects.filter(league=league).order_by('-pk').first()
                    if response.status_code != 302 or invitation is None:
                        raise AssertionError('Commissioner invitation form failed.')
                    return {'invitation_id': invitation.pk, 'http_status': response.status_code}
                invitation_id = _event(run, f'bootstrap:invite:{league.pk}', invite, date=run.start_date,
                    phase='bootstrap', kind='invite', actor=actors[0], league=league)['invitation_id']
            for number in range(1, count):
                def join(number=number, league=league, invitation_id=invitation_id, visibility=visibility):
                    url = (reverse('competition:join', args=[Invitation.objects.get(pk=invitation_id).token])
                           if visibility == 'private' else reverse('competition:public_join', args=[league.pk]))
                    client = _client(run, number)
                    client.get(url)
                    response = _post(client, url, {'team_name': f'Manager {number + 1} {sport}'})
                    team = Team.objects.filter(league=league, owner=actors[number]).first()
                    if response.status_code != 302 or team is None:
                        raise AssertionError('Normal invitation/public join failed.')
                    return {'team_id': team.pk, 'http_status': response.status_code}
                _event(run, f'bootstrap:join:{league.pk}:{number}', join, date=run.start_date,
                    phase='bootstrap', kind='private_join' if visibility == 'private' else 'public_join',
                    actor=actors[number], league=league, payload={'manager_number': number})
            def configure(league=league):
                response = _post(_client(run, 0), reverse('competition:controls', args=[league.pk]),
                    {'action': 'policy', 'reason': 'Enable representative isolated season workflows.',
                     **{key: 'on' for key in default_features()}})
                if response.status_code != 302:
                    raise AssertionError('Commissioner feature configuration failed.')
                weights = default_scoring()
                if league.visibility == 'public':
                    weights.update(single='1.25', coach_win='2.75')
                response = _post(_client(run, 0), reverse('competition:settings', args=[league.pk]),
                    {'action': 'scoring', **weights})
                league.refresh_from_db()
                if response.status_code != 302 or league.scoring != weights:
                    raise AssertionError('Commissioner scoring form did not preserve its selected weights.')
                first = dt.date.fromisoformat(run.config['first_week_date']) if run.config.get('first_week_date') else run.start_date + dt.timedelta(days=7)
                first += dt.timedelta(days=(-first.weekday()) % 7)
                if first <= run.start_date:
                    raise AssertionError('The first scoring week must follow initial drafting.')
                weeks = min(int(run.config.get('regular_weeks', 18)), ((dt.date(run.season, 12, 31) - first).days + 1) // 7)
                response = _post(_client(run, 0), reverse('competition:settings', args=[league.pk]),
                    {'action': 'schedule', 'start_date': first.isoformat(), 'num_weeks': max(1, weeks)})
                if response.status_code != 302 or not league.weeks.exists():
                    raise AssertionError('Commissioner schedule form failed.')
                response = _post(_client(run, 0), reverse('competition:draft_clock_settings', args=[league.pk]),
                                 {'timeout_seconds': 15})
                if response.status_code != 302:
                    raise AssertionError('Draft clock configuration failed.')
                last = league.weeks.order_by('-number').first()
                size = max(value for value in (2, 4, 6, 8) if value <= count)
                playoff_start = last.end_date + dt.timedelta(days=1)
                if (playoff_start + dt.timedelta(days=7 * (size - 1).bit_length() - 1)).year == run.season:
                    response = _post(_client(run, 0), reverse('competition:playoffs', args=[league.pk]),
                        {'action': 'configure', 'config-size': size, 'config-regular_end': last.pk,
                         'config-start_date': playoff_start.isoformat(), 'config-tiebreaker_1': 'points_for',
                         'config-tiebreaker_2': 'head_to_head',
                         'config-reason': 'Schedule postseason using completed regular-season records and frozen weekly scores.'})
                    if response.status_code != 302:
                        raise AssertionError('Commissioner playoff configuration failed.')
                return {'http_status': response.status_code, 'weeks': league.weeks.count(), 'first_week': first.isoformat()}
            _event(run, f'bootstrap:configure:{league.pk}', configure, date=run.start_date,
                   phase='bootstrap', kind='commissioner_configure', actor=actors[0], league=league)
            leagues.append(league)
    return _summary(run, actors, leagues)


def _choose_player(league, team, run):
    occupied = RosterEntry.objects.filter(league=league, released_at__isnull=True).values('player_id')
    candidates = list(eligible_players(league).exclude(pk__in=occupied).order_by('pk'))
    entries = list(team.roster.filter(released_at__isnull=True).values('slot_type', 'slot_number'))
    if len(entries) >= league.roster_size:
        return None
    occupied_slots = {(entry['slot_type'], entry['slot_number']) for entry in entries}
    preferred = next((pos for pos in ('C', 'P', 'OF', 'IF')
                      if not any(entry['slot_type'] == pos for entry in entries)), 'IF')
    seed = run.config.get('seed', 2026)
    candidates.sort(key=lambda p: (p.position != preferred,
        hashlib.sha256(f'{seed}:{p.pk}'.encode()).hexdigest()))
    for player in candidates:
        if any(player.position in SLOT_ELIGIBLE[slot] and any((slot, n) not in occupied_slots
            for n in range(1, SLOT_LIMITS[slot] + 1)) for slot in SLOT_LIMITS):
            return player
    return None


def _prepare_draft(run, league, actors, date):
    pool = list(eligible_players(league).order_by('pk')[:8])
    for team in league.teams.order_by('pk'):
        number = next(i for i, actor in enumerate(actors) if actor.pk == team.owner_id)
        def queue(number=number):
            statuses = [_post(_client(run, number), reverse('competition:preparation_action',
                args=[league.pk, player.pk, 'queue']), {}).status_code for player in pool[:3]]
            if any(status != 302 for status in statuses):
                raise AssertionError('Draft queue form failed.')
            return {'queued': len(statuses), 'http_status': 302}
        _event(run, f'{date}:queue:{league.pk}:{team.pk}', queue, date=date, phase='before',
               kind='draft_queue', actor=actors[number], league=league)
    def prepare():
        if Draft.objects.filter(league=league).exists():
            raise AssertionError('Draft exists without its completed start event.')
        if len(pool) < 2:
            return {'deferred': True, 'reason': 'Verified source roster pool is not ready.'}
        response = _post(_client(run, 0), reverse('competition:draft_action', args=[league.pk, 'start']), {'rounds': league.roster_size})
        draft = Draft.objects.filter(league=league).first()
        if draft is None:
            return {'deferred': True, 'reason': 'Draft feasibility rejected the currently verified source roster pool.',
                    'http_status': response.status_code}
        return {'draft_id': draft.pk, 'http_status': response.status_code, 'queued_before_draft': True}
    return _event(run, f'{date}:draft-start:{league.pk}', prepare, date=date, phase='before',
                  kind='draft_start', actor=actors[0], league=league)


def _pick(run, league, actors, date, phase, number, *, key=None):
    original = Draft.objects.get(league=league)
    round_index, offset = divmod(number - 1, len(original.order))
    team_id = original.order[offset if round_index % 2 == 0 else -1 - offset]
    owner_id = Team.objects.get(pk=team_id, league=league).owner_id
    actor = actors[0] if number % 3 == 0 else next(actor for actor in actors if actor.pk == owner_id)
    def pick():
        draft = Draft.objects.get(league=league)
        if draft.status != 'live' or draft.current_pick != number:
            return {'pick': number, 'expected_denial': True, 'reason': 'Draft turn already advanced.'}
        team = Team.objects.get(pk=draft.on_clock_team_id, league=league)
        manager_number = next(i for i, actor in enumerate(actors) if actor.pk == team.owner_id)
        player = _choose_player(league, team, run)
        if player is None:
            return {'deferred': True, 'reason': 'No currently verified player fits the on-clock roster.'}
        if number % 3 == 0:
            response = _post(_client(run, 0), reverse('competition:autopick', args=[league.pk]),
                {'expected_pick': number, 'reason': 'Commissioner exercises the manager queue and legal fallback.'})
        else:
            response = _post(_client(run, manager_number), reverse('competition:draft_action', args=[league.pk, 'pick']),
                             {'player_id': player.pk, 'expected_pick': number})
        chosen = draft.picks.filter(number=number).first()
        if chosen is None:
            return {'deferred': True, 'reason': 'Draft feasibility preserved another roster position.', 'http_status': response.status_code}
        return {'pick': number, 'player_id': chosen.player_id, 'team_id': chosen.team_id, 'http_status': response.status_code}
    return _event(run, key or f'{date}:{phase}:pick:{league.pk}:{number}', pick, date=date, phase=phase,
                  kind='draft_pick', actor=actor, league=league, payload={'pick': number})


def before_day(run, date):
    actors, leagues = _users(run), _leagues(run)
    results = []
    for league in leagues:
        if league.status == 'setup':
            results.append(_prepare_draft(run, league, actors, date))
        draft = Draft.objects.filter(league=league, status='live').first()
        key = f'{date}:before:pick:{league.pk}'
        previous = ActionEvent.objects.filter(run=run, key=key, status='complete').first()
        if previous:
            results.append(previous.result)
        elif draft:
            results.append(_pick(run, league, actors, date, 'before', draft.current_pick, key=key))
        league.refresh_from_db()
        if league.status == 'active':
            results.extend(_active_day(run, league, actors, date, 'before'))
    return {'date': date.isoformat(), 'phase': 'before', 'actions': results}


def after_day(run, date):
    actors, leagues = _users(run), _leagues(run)
    results = []
    for league in leagues:
        for _ in range(league.roster_size * league.teams.count()):
            draft = Draft.objects.filter(league=league, status='live').first()
            if draft is None:
                break
            result = _pick(run, league, actors, date, 'after', draft.current_pick)
            results.append(result)
            if result.get('deferred') or result.get('expected_denial'):
                break
        league.refresh_from_db()
        if league.status == 'active':
            results.extend(_active_day(run, league, actors, date, 'after'))
    return {'date': date.isoformat(), 'phase': 'after', 'actions': results}


def _active_day(run, league, actors, date, phase):
    """Use deterministic, current-roster choices, never future performance."""
    from competition.waiver_models import WaiverAccount, WaiverClaim, WaiverRound
    teams = list(league.teams.order_by('pk'))
    offset = (date - run.start_date).days
    number = offset % len(teams)
    team = teams[number]
    manager_number = next(i for i, actor in enumerate(actors) if actor.pk == team.owner_id)
    actor = actors[manager_number]
    results = []

    def record(kind, callback, *, who=actor, suffix=''):
        value = _event(run, f'{date}:{phase}:{kind}:{league.pk}{suffix}', callback,
            date=date, phase=phase, kind=kind, actor=who, league=league)
        results.append(value)
        return value

    from competition.playoff_models import PlayoffConfig, PlayoffTournament
    config = PlayoffConfig.objects.filter(league=league).select_related('regular_end').first()
    tournament_exists = PlayoffTournament.objects.filter(league=league, season=run.season).exists()
    if config and config.regular_end.end_date < date and ((phase == 'before' and not tournament_exists) or (phase == 'after' and tournament_exists)):
        def postseason():
            action = 'process' if tournament_exists else 'generate'
            response = _post(_client(run, 0), reverse('competition:playoffs', args=[league.pk]),
                {'action': action, f'{action}-reason': 'Apply completed regular-season records and frozen source-derived weekly points.'})
            tournament = PlayoffTournament.objects.filter(league=league, season=run.season).first()
            if tournament is None:
                # Tied seeds require commissioner judgment, never a PK sort.
                return {'deferred': True, 'reason': 'Automatic seeding needs commissioner review.', 'http_status': response.status_code}
            tied = list(tournament.rounds.filter(matches__state='tied').values_list('matches__pk', flat=True))
            return {'tournament_id': tournament.pk, 'champion_id': tournament.champion_id,
                    'unresolved_tie_match_ids': tied, 'http_status': response.status_code}
        record('playoffs', postseason, who=actors[0])

    if phase == 'before' and offset % 7 == 1:
        def open_waivers():
            # The simulation timezone may be west of UTC; 18:00 local is always
            # after the morning phase and before the evening phase.
            from django.utils import timezone
            deadline = dt.datetime.combine(date, dt.time(18), tzinfo=timezone.get_current_timezone())
            response = _post(_client(run, 0), reverse('competition:waiver_open', args=[league.pk]),
                {'mode': 'faab', 'initial_budget': 100, 'timezone_name': 'UTC', 'closes_at': deadline.isoformat()})
            pending = WaiverRound.objects.filter(league=league, processed_at__isnull=True).order_by('-pk').first()
            if pending is None:
                return {'deferred': True, 'reason': 'No future waiver deadline could be opened.', 'http_status': response.status_code}
            return {'round_id': pending.pk, 'http_status': response.status_code}
        opened = record('waiver_open', open_waivers, who=actors[0])
        if opened.get('round_id'):
            for candidate_team in teams[:2]:
                owner_number = next(i for i, user in enumerate(actors) if user.pk == candidate_team.owner_id)
                def claim(candidate_team=candidate_team, owner_number=owner_number):
                    occupied = RosterEntry.objects.filter(league=league, released_at__isnull=True).values('player_id')
                    owned = list(candidate_team.roster.filter(released_at__isnull=True).select_related('player').order_by('-pk'))
                    free = eligible_players(league).exclude(pk__in=occupied).order_by('pk')
                    pair = next(((player, drop) for player in free for drop in owned
                                 if player.position == drop.player.position), None)
                    player, drop = pair if pair else (None, None)
                    if player is None:
                        return {'deferred': True, 'reason': 'No position-compatible verified waiver pickup/drop pair.'}
                    account = WaiverAccount.objects.get(league=league, team=candidate_team)
                    round_mode = WaiverRound.objects.get(pk=opened['round_id'], league=league).mode
                    bid = min(1 + owner_number, account.remaining) if round_mode == 'faab' else 0
                    response = _post(_client(run, owner_number), reverse('competition:waiver_submit', args=[league.pk]),
                        {'player_id': player.pk, 'bid': bid, 'drop_player': drop.player_id if drop else ''})
                    item = WaiverClaim.objects.filter(round_id=opened['round_id'], team=candidate_team, player=player).first()
                    if item is None:
                        raise AssertionError('Normal waiver claim form did not create a claim.')
                    return {'claim_id': item.pk, 'player_id': player.pk, 'bid': item.bid, 'http_status': response.status_code}
                record('waiver_claim', claim, who=actors[owner_number], suffix=f':{candidate_team.pk}')
    if phase != 'after':
        return results

    for candidate_team in teams:
        if candidate_team.coach_roster.filter(released_at__isnull=True).exists():
            continue
        owner_number = next(i for i, user in enumerate(actors) if user.pk == candidate_team.owner_id)
        def coach(candidate_team=candidate_team, owner_number=owner_number):
            occupied = CoachRosterEntry.objects.filter(league=league, released_at__isnull=True).values('coach__real_team_id')
            coach = eligible_coaches(league).exclude(real_team_id__in=occupied).order_by('real_team_id', 'pk').first()
            if coach is None:
                return {'deferred': True, 'reason': 'No verified unowned school coaching staff.'}
            response = _post(_client(run, owner_number), reverse('competition:coach_action', args=[league.pk, coach.pk, 'add']), {})
            if not candidate_team.coach_roster.filter(coach=coach, released_at__isnull=True).exists():
                raise AssertionError('Normal coach add did not acquire the school slot.')
            return {'coach_id': coach.pk, 'team_id': candidate_team.pk, 'http_status': response.status_code}
        record('coach_add', coach, who=actors[owner_number], suffix=f':{candidate_team.pk}')

    def browse():
        client = _client(run, manager_number)
        statuses = {page: client.get(reverse(f'competition:{page}', args=[league.pk])).status_code
                    for page in ('overview', 'players', 'standings', 'games', 'inbox', 'trade_block')}
        if any(status != 200 for status in statuses.values()):
            raise AssertionError(f'Member page failed: {statuses}')
        response = _post(client, reverse('competition:read_notifications', args=[league.pk]), {})
        if response.status_code != 302:
            raise AssertionError('Notification mark-read form failed.')
        return {'pages': statuses, 'notifications_read': True}
    record('member_reads', browse)

    if offset % 7 == 2:
        def trade():
            other = teams[(number + 1) % len(teams)]
            mine = team.roster.filter(released_at__isnull=True).select_related('player')
            theirs = other.roster.filter(released_at__isnull=True).select_related('player')
            pair = next(((a, b) for a in mine for b in theirs if a.player.position == b.player.position), None)
            if pair is None:
                return {'deferred': True, 'reason': 'No position-compatible current trade pair.'}
            response = _post(_client(run, manager_number), reverse('competition:trades', args=[league.pk]),
                {'receiver': other.pk, 'give': [pair[0].player_id], 'receive': [pair[1].player_id]})
            offer = Trade.objects.filter(league=league, sender=team, receiver=other, status='pending').order_by('-pk').first()
            if offer is None:
                return {'expected_denial': True, 'reason': 'Current trade constraints rejected the offer.', 'http_status': response.status_code}
            other_number = next(i for i, user in enumerate(actors) if user.pk == other.owner_id)
            _post(_client(run, other_number), reverse('competition:trade_action', args=[league.pk, offer.pk, 'accept']), {})
            offer.refresh_from_db()
            return {'trade_id': offer.pk, 'status': offer.status, 'http_status': response.status_code}
        record('trade', trade)
    elif offset % 7 == 3:
        def roster_move():
            entry = team.roster.filter(released_at__isnull=True).first()
            if entry is None:
                return {'deferred': True, 'reason': 'No current roster to move.'}
            occupied = {(row.slot_type, row.slot_number): row for row in
                        team.roster.filter(released_at__isnull=True).select_related('player')}
            target = next(((slot, n) for slot in SLOT_LIMITS for n in range(1, SLOT_LIMITS[slot] + 1)
                           if entry.player.position in SLOT_ELIGIBLE[slot] and
                           (slot, n) != (entry.slot_type, entry.slot_number) and
                           ((slot, n) not in occupied or occupied[slot, n].player.position in SLOT_ELIGIBLE[entry.slot_type])), None)
            if target is None:
                return {'deferred': True, 'reason': 'No empty legal lineup slot.'}
            response = _post(_client(run, manager_number), reverse('competition:player_action', args=[league.pk, entry.player_id, 'move']),
                {'slot_type': target[0], 'slot_number': target[1]})
            current = team.roster.get(player_id=entry.player_id, released_at__isnull=True)
            if (current.slot_type, current.slot_number) != target:
                raise AssertionError('Owned player move failed despite an empty legal slot.')
            return {'player_id': entry.player_id, 'slot': list(target), 'http_status': response.status_code}
        record('roster_move', roster_move)
    elif offset % 7 == 4:
        def advertise():
            entry = team.roster.filter(released_at__isnull=True).first()
            if entry is None:
                return {'deferred': True, 'reason': 'No owned player to list.'}
            response = _post(_client(run, manager_number), reverse('competition:trade_block', args=[league.pk]),
                {'action': 'list', 'player': entry.player_id, 'note': 'Open to a position-balanced offer.'})
            if response.status_code != 302:
                raise AssertionError('Trade block form failed.')
            return {'player_id': entry.player_id, 'http_status': response.status_code}
        record('trade_block', advertise)
    elif offset % 7 == 5:
        def announce():
            response = _post(_client(run, 0), reverse('competition:inbox', args=[league.pk]),
                {'action': 'announce', 'title': f'Season update {date}', 'body': 'Review your lineup before the next weekly lock.'})
            if response.status_code != 302:
                raise AssertionError('Commissioner announcement failed.')
            return {'http_status': response.status_code}
        record('announcement', announce, who=actors[0])
    elif offset % 7 == 6:
        def pickup():
            entry = team.roster.filter(released_at__isnull=True).select_related('player').order_by('-pk').first()
            occupied = RosterEntry.objects.filter(league=league, released_at__isnull=True).values('player_id')
            player = (eligible_players(league).exclude(pk__in=occupied).filter(position=entry.player.position)
                      .order_by('pk').first()) if entry else None
            if player is None:
                return {'deferred': True, 'reason': 'No verified position-compatible free agent.'}
            client = _client(run, manager_number)
            _post(client, reverse('competition:player_action', args=[league.pk, entry.player_id, 'drop']), {})
            response = _post(client, reverse('competition:player_action', args=[league.pk, player.pk, 'add']), {})
            if not team.roster.filter(player=player, released_at__isnull=True).exists():
                # Raising also rolls back the preceding normal HTTP drop.
                raise AssertionError('Position-compatible free-agent pickup failed.')
            return {'dropped_player_id': entry.player_id, 'player_id': player.pk, 'http_status': response.status_code}
        record('free_agent_pickup', pickup)

    if offset % 14 == 6:
        def lock_check():
            subject = teams[1]
            entry = subject.roster.filter(released_at__isnull=True).first()
            if entry is None:
                return {'deferred': True, 'reason': 'No owned roster row to test the lock.'}
            values = {'action': 'policy', 'reason': 'Check the temporary commissioner roster lock.',
                      'roster_locked': 'on', **{key: 'on' for key in default_features()}}
            _post(_client(run, 0), reverse('competition:controls', args=[league.pk]), values)
            before = list(subject.roster.order_by('pk').values_list('pk', 'released_at'))
            owner_number = next(i for i, user in enumerate(actors) if user.pk == subject.owner_id)
            response = _post(_client(run, owner_number), reverse('competition:player_action',
                args=[league.pk, entry.player_id, 'drop']), {})
            if before != list(subject.roster.order_by('pk').values_list('pk', 'released_at')):
                raise AssertionError('A noncommissioner changed ownership under a roster lock.')
            values.pop('roster_locked')
            values['reason'] = 'Restore normal roster management after the lock check.'
            _post(_client(run, 0), reverse('competition:controls', args=[league.pk]), values)
            return {'expected_denial': True, 'locked_drop_http_status': response.status_code, 'unlocked': True}
        record('commissioner_roster_lock', lock_check, who=actors[0])

    if offset % 7 == 0:
        def preferences():
            response = _post(_client(run, manager_number), reverse('competition:inbox', args=[league.pk]),
                {'action': 'preferences', 'draft': 'on', 'trade': 'on', 'lineup': 'on', 'announcement': 'on'})
            if response.status_code != 302:
                raise AssertionError('Notification preferences form failed.')
            return {'http_status': response.status_code}
        record('notification_preferences', preferences)
        def boundaries():
            outsider = _client(run, len(actors) - 1)
            # Both public and private competition details remain member-only.
            private_status = outsider.get(reverse('competition:overview', args=[league.pk])).status_code
            forbidden = _client(run, 1).get(reverse('competition:controls', args=[league.pk])).status_code
            csrf = _post(_client(run, manager_number), reverse('competition:team_settings', args=[league.pk]),
                         {'name': 'Untrusted forged rename'}, csrf=False).status_code
            current_name = Team.objects.get(pk=team.pk).name
            foreign = next(other for other in _leagues(run) if other.pk != league.pk).teams.order_by('pk').first()
            row = team.roster.filter(released_at__isnull=True).first()
            cross = _post(_client(run, 0), reverse('competition:player_action',
                args=[league.pk, row.player_id, 'drop']), {'team_id': foreign.pk}).status_code if row else 403
            if private_status != 404 or forbidden != 403 or csrf != 403 or cross != 403 or current_name == 'Untrusted forged rename':
                raise AssertionError(f'Privacy/role/CSRF boundary failed: {private_status}/{forbidden}/{csrf}.')
            return {'expected_denial': True, 'outsider': private_status, 'noncommissioner': forbidden, 'csrf': csrf, 'cross_league_team': cross}
        record('expected_denials', boundaries)
    return results
