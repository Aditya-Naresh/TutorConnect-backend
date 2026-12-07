from django.db import migrations


def forwards(apps, schema_editor):
    TimeSlots = apps.get_model("timeslots", "TimeSlots")
    # Open, never-booked marketplace slots have no meaning in the tuition-centre model.
    TimeSlots.objects.filter(status="AVAILABLE", student__isnull=True).delete()
    TimeSlots.objects.filter(status__in=["AVAILABLE", "BOOKED"]).update(status="SCHEDULED")
    TimeSlots.objects.filter(status="REFUNDED").update(status="CANCELLED")


class Migration(migrations.Migration):
    dependencies = [("timeslots", "0005_sessions"), ("wallets", "0002_retire_wallets")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
