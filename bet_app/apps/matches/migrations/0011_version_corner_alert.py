from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("matches", "0010_live_corner_market_snapshot")]

    operations = [
        migrations.AddField(
            model_name="corneralert",
            name="version",
            field=models.CharField(
                choices=[("v1", "v1"), ("v3", "v3")],
                db_default="v1",
                default="v1",
                max_length=2,
            ),
        ),
        migrations.AlterField(
            model_name="corneralert",
            name="side",
            field=models.CharField(
                choices=[("home", "Home"), ("away", "Away"), ("match", "Match total")],
                max_length=5,
            ),
        ),
        migrations.RemoveConstraint(
            model_name="corneralert", name="unique_match_corner_alert"
        ),
        migrations.AddConstraint(
            model_name="corneralert",
            constraint=models.UniqueConstraint(
                fields=("match", "side", "threshold", "version"),
                name="unique_versioned_corner_alert",
            ),
        ),
    ]
