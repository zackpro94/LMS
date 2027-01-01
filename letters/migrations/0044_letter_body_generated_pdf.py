from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('letters', '0043_letter_cancel'),
    ]

    operations = [
        migrations.AddField(
            model_name='letter',
            name='body_html',
            field=models.TextField(blank=True, help_text='The letter itself, written in the LMS letter editor (cleaned HTML). Digital letters with a body get a PDF of it as an attachment.'),
        ),
        migrations.AddField(
            model_name='attachment',
            name='is_generated_letter',
            field=models.BooleanField(default=False, help_text='PDF that LMS made from the letter written in the letter editor. It is replaced when the letter text changes.'),
        ),
    ]
