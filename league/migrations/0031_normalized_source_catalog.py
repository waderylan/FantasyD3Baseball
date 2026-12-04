"""Remove global fantasy state after its competition import and audit archive."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('league', '0030_sample_catalog_marker'),
        ('competition', '0006_import_single_league'),
    ]

    # Recreating empty legacy tables would not restore their archived records.
    # Refuse the cleanup reversal before any schema changes, rather than only
    # failing when the executor eventually reaches the irreversible import.
    operations = [migrations.RunPython(migrations.RunPython.noop)] + [
        migrations.RemoveField(model_name=model, name=field)
        for model, fields in {
            'player': ('fantasy_team', 'fantasy_team_since', 'cached_season_points',
                       'cached_weekly_points', 'cached_games_played', 'cached_ppg'),
            'coach': ('fantasy_team', 'fantasy_team_since', 'cached_season_points', 'cached_weekly_points'),
            'hittinggamelog': ('entered_by',),
            'pitchinggamelog': ('entered_by',),
        }.items()
        for field in fields
    ] + [
        migrations.DeleteModel(name=name)
        for name in (
            'ActivityEntry', 'TradeItem', 'Transaction', 'PendingRequest',
            'WeeklyLineupSlot', 'ExcludedDay', 'Matchup', 'RosterSlot',
            'Trade', 'Week', 'FantasyTeam', 'PointSettings', 'LeagueSettings',
        )
    ]
