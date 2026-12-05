"""Exact, source-reviewed calendar aliases; no statistical deduplication."""
import copy
import json
from pathlib import Path


REVIEW_MANIFEST = Path(__file__).parent / 'source_fixtures' / 'fixture_identity_reviews2026' / 'manifest.json'
CORRECTION_MANIFEST = Path(__file__).parent / 'source_fixtures' / 'liberty_softball_corrections2026' / 'manifest.json'


def reviewed_aliases():
    return json.loads(REVIEW_MANIFEST.read_text(encoding='utf-8'))['aliases']


def reviewed_replacements():
    return json.loads(REVIEW_MANIFEST.read_text(encoding='utf-8')).get('replacements', [])


def reviewed_fixture_corrections():
    return json.loads(CORRECTION_MANIFEST.read_text(encoding='utf-8'))['corrections']


def matches_reviewed_facts(game, facts):
    from league.sources import canonical_url
    for key, expected in facts.items():
        actual = game.get(key)
        if key.endswith('_source_host'):
            actual = (game.get(key.removesuffix('_host')) or {}).get('athletics_url')
        elif key == 'box_score_url':
            actual, expected = canonical_url(actual), canonical_url(expected)
        elif key in {'date', 'start_time_utc'}:
            actual = actual.isoformat().replace('+00:00', 'Z') if actual else None
        if actual != expected:
            return False
    return True


def apply_reviewed_calendar_aliases(records):
    """Remove only reviewed duplicate records before assigning DH ordinals.

    Every published fixture field must still match the reviewed capture. Changed
    records remain separate and require renewed source review.
    """
    for review in reviewed_fixture_corrections():
        game = records.get(review['event'])
        if (not game or game.get('source_event_id') != review['event']
                or game.get('sport') != review['sport'] or game['date'].year != review['season']
                or not matches_reviewed_facts(game, review['legacy_facts'])):
            continue
        game['source_details']['reviewed_fixture_correction'] = {
            'original': {key: copy.deepcopy(game[key]) for key in review['updates']},
            'original_facts': copy.deepcopy(review['legacy_facts']),
            'primary_sha256': review['primary_sha256'], 'primary_url': game['box_score_url'],
            'native_evidence': copy.deepcopy(review['native_evidence']), 'reason': review['reason']}
        game.update(copy.deepcopy(review['updates']))
    for review in reviewed_aliases():
        kept, duplicate = records.get(review['event']), records.get(review['legacy_event'])
        if not kept or not duplicate:
            continue
        if not matches_reviewed_facts(kept, review['canonical_facts']) or not matches_reviewed_facts(duplicate, review['legacy_facts']):
            continue
        kept['duplicate_source_event_ids'] = list(dict.fromkeys([
            *kept.get('duplicate_source_event_ids', []), review['legacy_event']]))
        kept['source_details']['reviewed_source_aliases'] = [{
            key: review[key] for key in ('legacy_event', 'legacy_url', 'school_schedule_url', 'school_game_urls', 'reason')}]
        del records[review['legacy_event']]
    for review in reviewed_replacements():
        game = records.get(review['event'])
        if not game or not matches_reviewed_facts(game, review['legacy_facts']):
            continue
        game['source_details']['reviewed_fixture_replacement'] = {
            'original': {key: game[key] for key in review['updates']},
            **{key: review[key] for key in ('legacy_url', 'legacy_sha256', 'canonical_url', 'canonical_sha256',
                'school_schedule_url', 'school_game_urls', 'corroborating_schedule_url', 'reason')}}
        game.update(review['updates'])


def validate_reviewed_replacement(game, content):
    """A changed reviewed school source requires another independent review."""
    import hashlib
    from league.sources import SourceError, canonical_url

    review = (game.get('source_details') or {}).get('reviewed_fixture_replacement')
    if review:
        if (canonical_url(game['box_score_url']) != review['canonical_url']
                or hashlib.sha256(content).hexdigest() != review['canonical_sha256']):
            raise SourceError('Reviewed school fixture source changed; preserve existing statistics for renewed review.')
    correction = (game.get('source_details') or {}).get('reviewed_fixture_correction')
    if correction and (canonical_url(game['box_score_url']) != correction['primary_url']
                       or hashlib.sha256(content).hexdigest() != correction['primary_sha256']):
        raise SourceError('Reviewed corrected fixture source changed; preserve existing statistics for renewed review.')


def reviewed_schedule_retirements(conference, games, *, sport, start, end, quarantined=()):
    """Identify only exact stored aliases, even when unrelated removals pause.

    Stored schedules do not retain school host fields. Their original verified
    display key pins those hosts, scores, start and ordinal; every remaining
    stored fixture field must independently match the captured legacy context.
    """
    from league.models import ScheduledGame

    manifest = json.loads(REVIEW_MANIFEST.read_text(encoding='utf-8'))
    contexts = {row['game']['source_event_id']: row['game'] for row in manifest['contexts']}
    current = {game['source_event_id']: game for game in games if game['source_event_id'] not in quarantined}
    result = []
    for review in manifest['aliases']:
        if (review['conference'], review['sport']) != (conference.slug, sport):
            continue
        kept = current.get(review['event'])
        if (kept is None or not start <= kept['date'] <= end
                or not matches_reviewed_facts(kept, review['canonical_facts'])
                or review['legacy_event'] not in kept.get('duplicate_source_event_ids', [])):
            continue
        existing = ScheduledGame.objects.filter(conference=conference, sport=sport,
            source_event_id=review['legacy_event'], status='FINAL', date__range=(start, end)).first()
        if existing is None or not isinstance(existing.source_details, dict) or existing.source_details.get('identity_quarantine'):
            continue
        expected = contexts[review['legacy_event']]
        fields = {key: value for key, value in review['legacy_facts'].items() if not key.endswith('_source_host')}
        fields.update({key: expected[key] for key in ('game_number', 'game_time', 'source_timezone', 'source_url')})
        actual = {key: getattr(existing, key) for key in fields}
        if (not matches_reviewed_facts(actual, fields)
                or existing.source_details.get('display_fixture_key') != expected['source_details']['display_fixture_key']):
            continue
        result.append((existing, review))
    return result
