from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import ExamPaper, TestAttempt
from .performance import recompute_student_performance


@receiver(post_save, sender=TestAttempt)
@receiver(post_delete, sender=TestAttempt)
def refresh_after_attempt(sender, instance, **kwargs):
    if instance.submitted_at:
        recompute_student_performance(instance.student)


@receiver(post_save, sender=ExamPaper)
@receiver(post_delete, sender=ExamPaper)
def refresh_after_exam(sender, instance, **kwargs):
    recompute_student_performance(instance.student)
