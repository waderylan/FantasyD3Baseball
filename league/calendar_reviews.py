"""Exact, source-reviewed calendar aliases; no statistical deduplication."""
import json
from pathlib import Path


REVIEW_MANIFEST = Path(__file__).parent / 'source_fixtures' / 'fixture_identity_reviews2026' / 'manifest.json'


def reviewed_aliases():
    return json.loads(REVIEW_MANIFEST.read_text(encoding='utf-8'))['aliases']


def reviewed_replacements():
    return json.loads(REVIEW_MANIFEST.read_text(encoding='utf-8')).get('replacements', [])


def apply_reviewed_calendar_aliases(records):
    """Remove only reviewed duplicate records before assigning DH ordinals.

    Every published fixture field must still match the reviewed capture. Changed
    records remain separate and require renewed source review.
    """
    from league.sources import canonical_url

    def matches(game, facts):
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

    for review in reviewed_aliases():
        kept, duplicate = records.get(review['event']), records.get(review['legacy_event'])
        if not kept or not duplicate:
            continue
        if not matches(kept, review['canonical_facts']) or not matches(duplicate, review['legacy_facts']):
            continue
        kept['duplicate_source_event_ids'] = list(dict.fromkeys([
            *kept.get('duplicate_source_event_ids', []), review['legacy_event']]))
        kept['source_details']['reviewed_source_aliases'] = [{
            key: review[key] for key in ('legacy_event', 'legacy_url', 'school_schedule_url', 'school_game_urls', 'reason')}]
        del records[review['legacy_event']]
    for review in reviewed_replacements():
        game = records.get(review['event'])
        if not game or not matches(game, review['legacy_facts']):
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
