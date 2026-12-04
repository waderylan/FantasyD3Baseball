from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('league', '0032_pending_player_positions')]

    operations = [
        migrations.AlterField(
            model_name='scheduledgame', name='status',
            field=models.CharField(max_length=12, default='UPCOMING', choices=[
                ('UPCOMING', 'Upcoming'), ('FINAL', 'Final'), ('POSTPONED', 'Postponed'),
                ('CANCELLED', 'Cancelled'), ('IN_PROGRESS', 'In progress'),
                ('SUSPENDED', 'Suspended'), ('REMOVED', 'Removed from source')]),
        ),
        migrations.AddField(model_name='scheduledgame', name='source_url', field=models.URLField(max_length=1200, blank=True, default='')),
        migrations.AddField(model_name='scheduledgame', name='source_timezone', field=models.CharField(max_length=40, blank=True, default='')),
        migrations.AddField(model_name='scheduledgame', name='start_time_utc', field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name='scheduledgame', name='source_details', field=models.JSONField(default=dict, blank=True)),
    ]
