from django.db import migrations, models


def publish_existing_exams(apps, schema_editor):
    Exam = apps.get_model("exams", "Exam")
    Exam.objects.using(schema_editor.connection.alias).update(is_published=True)


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0004_alter_examattempt_options"),
    ]

    operations = [
        migrations.AddField(
            model_name="exam",
            name="is_published",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(publish_existing_exams, migrations.RunPython.noop),
    ]
