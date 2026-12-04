from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('competition', '0008_league_discovery')]

    operations = [
        migrations.CreateModel(name='DraftClock', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('timeout_seconds', models.PositiveSmallIntegerField(default=0)),
            ('deadline', models.DateTimeField(blank=True, null=True)),
            ('remaining_seconds', models.PositiveSmallIntegerField(blank=True, null=True)),
            ('pick_number', models.PositiveIntegerField(default=1)),
            ('league', models.OneToOneField(on_delete=models.deletion.CASCADE, related_name='draft_clock', to='competition.league')),
        ], options={'constraints': [
            models.CheckConstraint(condition=models.Q(('timeout_seconds', 0), models.Q(('timeout_seconds__gte', 15), ('timeout_seconds__lte', 3600)), _connector='OR'), name='competition_clock_timeout_range'),
            models.CheckConstraint(condition=models.Q(('pick_number__gte', 1)), name='competition_clock_positive_pick'),
        ]}),
    ]
