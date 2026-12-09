import os
from datetime import timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from academics.models import ExamPaper, Note, Question, Test, TestAttempt
from accounts.models import Subject, TutorAssignment, User
from fees.models import FeeDueDateChange, FeeRecord
from timeslots.models import TimeSlots

DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "Demo@12345")
USERS = [
    ("admin@demo.tutorconnect.app", "Asha", "Admin", User.Role.ADMIN),
    ("sales@demo.tutorconnect.app", "Sanjay", "Sales", User.Role.SALES),
    ("coordinator@demo.tutorconnect.app", "Chitra", "Coordinator", User.Role.COORDINATOR),
    ("tutor@demo.tutorconnect.app", "Tara", "Menon", User.Role.TUTOR),
    ("student@demo.tutorconnect.app", "Arjun", "Rao", User.Role.STUDENT),
    ("student2@demo.tutorconnect.app", "Meera", "Iyer", User.Role.STUDENT),
]


class Command(BaseCommand):
    help = f"Create one demo account per role (password: {DEMO_PASSWORD}) plus sample data. Safe to re-run."

    @transaction.atomic
    def handle(self, *args, **options):
        users = {}
        for email, first, last, role in USERS:
            user, created = User.objects.get_or_create(
                email=email, defaults={"first_name": first, "last_name": last, "role": role, "is_verified": True}
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.is_staff = role == User.Role.ADMIN
                user.is_superuser = role == User.Role.ADMIN
                user.save()
            users[role if role != User.Role.STUDENT or "student2" not in email else "STUDENT2"] = user

        admin, sales, coordinator, tutor = (users[r] for r in ("ADMIN", "SALES", "COORDINATOR", "TUTOR"))
        arjun, meera = users["STUDENT"], users["STUDENT2"]

        if TimeSlots.objects.filter(tutor=tutor).exists():
            self._print_logins()
            return

        maths, _ = Subject.objects.get_or_create(owner=tutor, name="Mathematics")
        Subject.objects.get_or_create(owner=tutor, name="Physics")
        for student, grade, fee in ((arjun, "Grade 10", 3000), (meera, "Grade 9", 2500)):
            student.created_by = sales
            student.save(update_fields=["created_by"])
            profile = student.student_profile
            profile.grade, profile.board, profile.monthly_fee = grade, "CBSE", Decimal(fee)
            profile.parent_name = f"Parent of {student.first_name}"
            profile.parent_phone = "+919800000000"
            profile.save()
            TutorAssignment.objects.get_or_create(student=student, tutor=tutor, subject=maths, assigned_by=sales)

        now = timezone.now().replace(minute=0, second=0, microsecond=0)
        past = TimeSlots.objects.create(
            tutor=tutor, student=arjun, subject=maths, topic="Quadratic equations",
            start_time=now - timedelta(days=2), status=TimeSlots.Status.COMPLETED,
            summary="Factorisation and the quadratic formula.",
        )
        TimeSlots.objects.create(tutor=tutor, student=arjun, subject=maths, topic="Arithmetic progressions", start_time=now + timedelta(days=1, hours=2))
        TimeSlots.objects.create(tutor=tutor, student=meera, subject=maths, topic="Linear equations", start_time=now + timedelta(days=2, hours=3))

        test = Test.objects.create(
            session=past, tutor=tutor, student=arjun, title="Quadratics check-in",
            subject="Mathematics", topic="Quadratic equations", is_published=True,
        )
        questions = [
            ("Roots of x² − 5x + 6 = 0?", ["2 and 3", "1 and 6", "−2 and −3"], 0),
            ("Discriminant of x² + 4x + 4?", ["0", "4", "16"], 0),
            ("x² = 49 gives x =", ["7", "±7", "−7"], 1),
        ]
        for i, (text, options, correct) in enumerate(questions):
            Question.objects.create(test=test, text=text, options=options, correct_option=correct, order=i)
        q = list(test.questions.all())
        TestAttempt.objects.create(
            test=test, student=arjun, answers={str(q[0].id): 0, str(q[1].id): 0, str(q[2].id): 0},
            score=2, max_score=3, submitted_at=now - timedelta(days=1),
        )

        note = Note.objects.create(
            author=tutor, title="Quadratic formula cheat sheet", subject="Mathematics",
            body="x = (−b ± √(b² − 4ac)) / 2a\n\nAlways check the discriminant first.", session=past, is_pinned=True,
        )
        note.students.set([arjun, meera])

        paper = ExamPaper(
            student=arjun, uploaded_by=arjun, subject="Mathematics", exam_name="Unit test 1",
            exam_date=timezone.localdate() - timedelta(days=10), marks_obtained=Decimal(38), max_marks=Decimal(50),
        )
        paper.file.save("unit-test-1.pdf", ContentFile(b"%PDF-1.4 demo"), save=False)
        paper.save()

        today = timezone.localdate()
        FeeRecord.objects.create(student=arjun, title="November tuition", amount=3000, due_date=today - timedelta(days=5), created_by=coordinator)
        dec = FeeRecord.objects.create(student=meera, title="December tuition", amount=2500, due_date=today + timedelta(days=3), created_by=coordinator)
        FeeDueDateChange.objects.create(fee=dec, previous_date=today - timedelta(days=4), new_date=dec.due_date, reason="Parent travelling", changed_by=coordinator)
        dec.original_due_date = today - timedelta(days=4)
        dec.save()
        FeeRecord.objects.create(
            student=meera, title="November tuition", amount=2500, due_date=today - timedelta(days=20),
            status=FeeRecord.Status.PAID, paid_on=today - timedelta(days=22), paid_amount=2500, payment_mode="UPI",
            created_by=coordinator,
        )
        self.stdout.write(self.style.SUCCESS("Demo data created."))
        self._print_logins()

    def _print_logins(self):
        self.stdout.write(f"\nDemo logins (password: {DEMO_PASSWORD}):")
        for email, _first, _last, role in USERS:
            self.stdout.write(f"  {role:<12} {email}")
