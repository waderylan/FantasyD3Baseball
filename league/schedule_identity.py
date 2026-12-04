"""Invalidate derived display identity when a legacy source update changes facts."""


IDENTITY_FIELDS = ('sport', 'date', 'game_number', 'home_team_name', 'away_team_name',
                   'home_score', 'away_score', 'status', 'start_time_utc', 'game_time',
                   'source_timezone', 'box_score_url', 'source_url')


def preserve_schedule_metadata(existing, defaults, *, revalidated=False):
    if existing is None:
        return
    details = existing.source_details
    if not isinstance(details, dict):
        return
    quarantine = details.get('identity_quarantine')
    if isinstance(quarantine, dict) and not revalidated:
        proposed = dict(defaults.get('source_details', details))
        if proposed.get('display_fixture_key') in quarantine.get('blocked_display_keys', []):
            proposed.pop('display_fixture_key', None)
        proposed['identity_quarantine'] = quarantine
        defaults['source_details'] = proposed
    if 'source_details' in defaults or not details.get('display_fixture_key'):
        return
    if any(field in defaults and defaults[field] != getattr(existing, field) for field in IDENTITY_FIELDS):
        defaults['source_details'] = {key: value for key, value in details.items() if key != 'display_fixture_key'}
