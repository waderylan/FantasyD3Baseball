from django.db import migrations, models


def populate_program_coaches(apps, schema_editor):
    Membership = apps.get_model('league', 'ConferenceMembership')
    Coach = apps.get_model('league', 'Coach')
    alias = schema_editor.connection.alias
    teams = Membership.objects.using(alias).filter(conference__is_sample=False,
        sport__in=['baseball', 'softball'], sport=models.F('team__sport')).exclude(
        team__conference__is_sample=True).values_list('team_id', flat=True).distinct()
    existing = set(Coach.objects.using(alias).filter(kind='program').values_list('real_team_id', flat=True))
    Coach.objects.using(alias).bulk_create([Coach(kind='program', real_team_id=pk)
        for pk in teams if pk not in existing])


def remove_program_coaches(apps, schema_editor):
    # Protected ownership and lineup references prevent an unsafe rollback.
    apps.get_model('league', 'Coach').objects.using(schema_editor.connection.alias).filter(kind='program').delete()


class Migration(migrations.Migration):
    dependencies = [('league', '0033_schedule_source_lifecycle')]

    operations = [
        migrations.AddField(model_name='coach', name='kind', field=models.CharField(max_length=7,
            choices=[('person', 'Person'), ('program', 'Coaching staff')], default='person')),
        migrations.AlterField(model_name='coach', name='first_name', field=models.CharField(max_length=100, blank=True)),
        migrations.AlterField(model_name='coach', name='last_name', field=models.CharField(max_length=100, blank=True)),
        migrations.AddConstraint(model_name='coach', constraint=models.UniqueConstraint(fields=['real_team'],
            condition=models.Q(kind='program'), name='one_program_coaching_slot')),
        migrations.AddConstraint(model_name='coach', constraint=models.CheckConstraint(
            condition=models.Q(kind__in=['person', 'program']), name='coach_valid_identity_kind')),
        migrations.AddConstraint(model_name='coach', constraint=models.CheckConstraint(
            condition=models.Q(kind='person') | models.Q(first_name='', last_name=''), name='program_coach_has_no_person_name')),
        migrations.RunPython(populate_program_coaches, remove_program_coaches),
    ]
