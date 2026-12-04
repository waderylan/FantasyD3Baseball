"""Invalidate derived display identity when a legacy source update changes facts."""


IDENTITY_FIELDS = ('sport', 'date', 'game_number', 'home_team_name', 'away_team_name',
                   'home_score', 'away_score', 'status', 'start_time_utc', 'game_time',
                   'source_timezone', 'box_score_url', 'source_url')


def preserve_schedule_metadata(existing, defaults):
    if existing is None or 'source_details' in defaults:
        return
    details = existing.source_details
    if not isinstance(details, dict) or not details.get('display_fixture_key'):
        return
    if any(field in defaults and defaults[field] != getattr(existing, field) for field in IDENTITY_FIELDS):
        defaults['source_details'] = {key: value for key, value in details.items() if key != 'display_fixture_key'}
