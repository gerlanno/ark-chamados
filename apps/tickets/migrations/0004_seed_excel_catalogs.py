import json
from pathlib import Path

from django.db import migrations


def seed_excel_catalogs(apps, schema_editor):
    Department = apps.get_model("tickets", "Department")
    OpeningClassification = apps.get_model("tickets", "OpeningClassification")
    ClosureClassification = apps.get_model("tickets", "ClosureClassification")
    DepartmentStatus = apps.get_model("tickets", "DepartmentStatus")

    seed_path = Path(__file__).resolve().parent.parent / "data" / "catalog_seed.json"
    data = json.loads(seed_path.read_text(encoding="utf-8"))

    departments_order = data.get("departments", [])
    catalog = data.get("catalog", {})

    for dept_idx, dept_name in enumerate(departments_order, start=1):
        dept, created = Department.objects.get_or_create(
            name=dept_name,
            defaults={"display_order": dept_idx, "is_active": True},
        )
        if not created and (dept.display_order != dept_idx or not dept.is_active):
            dept.display_order = dept_idx
            dept.is_active = True
            dept.save(update_fields=["display_order", "is_active"])

        entry = catalog.get(dept_name, {})

        for idx, name in enumerate(entry.get("opening", []), start=1):
            OpeningClassification.objects.get_or_create(
                department=dept,
                name=name,
                defaults={"display_order": idx, "is_active": True},
            )

        for idx, name in enumerate(entry.get("closure", []), start=1):
            ClosureClassification.objects.get_or_create(
                department=dept,
                name=name,
                defaults={"display_order": idx, "is_active": True},
            )

        for idx, name in enumerate(entry.get("statuses", []), start=1):
            DepartmentStatus.objects.get_or_create(
                department=dept,
                name=name,
                defaults={"display_order": idx, "is_active": True},
            )


def unseed_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("tickets", "0003_ticket_deleted_at_ticket_deleted_by_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_excel_catalogs, unseed_noop),
    ]
