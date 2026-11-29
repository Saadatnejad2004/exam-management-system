from django.db import migrations, models
import django.core.validators


def copy_exam_duration_to_attempts(apps, schema_editor):
    ExamAttempt = apps.get_model("exams", "ExamAttempt")
    database = schema_editor.connection.alias

    attempts = ExamAttempt.objects.using(database).select_related("exam")
    for attempt in attempts.iterator():
        ExamAttempt.objects.using(database).filter(pk=attempt.pk).update(
            duration_minutes=attempt.exam.duration_minutes
        )


class Migration(migrations.Migration):
    dependencies = [
        ("exams", "0002_attempt_timing_and_answer_constraints"),
    ]

    operations = [
        migrations.AddField(
            model_name="examattempt",
            name="duration_minutes",
            field=models.PositiveIntegerField(
                default=60,
                validators=[django.core.validators.MinValueValidator(1)],
            ),
            preserve_default=False,
        ),
        migrations.RunPython(
            copy_exam_duration_to_attempts,
            migrations.RunPython.noop,
        ),
    ]
