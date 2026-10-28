from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0003_chromeheartsaccount_cartrequest")]
    operations = [migrations.AddField(model_name="telegramconnection", name="update_offset", field=models.BigIntegerField(default=0))]
