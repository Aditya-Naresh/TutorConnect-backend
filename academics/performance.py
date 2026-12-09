"""Student performance analysis and categorisation.

The overall score blends school exam results with the post-session tests:
exams carry more weight because they reflect formal assessment, while tests
show how well the student follows each tuition topic.
"""

from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from accounts.models import StudentProfile

EXAM_WEIGHT = 0.6
TEST_WEIGHT = 0.4

# (minimum %, category) checked top-down.
CATEGORY_THRESHOLDS = [
    (85, StudentProfile.Category.EXCELLENT),
    (70, StudentProfile.Category.GOOD),
    (50, StudentProfile.Category.AVERAGE),
    (0, StudentProfile.Category.NEEDS_ATTENTION),
]


def categorise(score):
    if score is None:
        return StudentProfile.Category.NOT_ASSESSED
    for minimum, category in CATEGORY_THRESHOLDS:
        if score >= minimum:
            return category
    return StudentProfile.Category.NEEDS_ATTENTION


def _avg(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 2) if values else None


def _attempts(student):
    from .models import TestAttempt

    return (
        TestAttempt.objects.filter(student=student, submitted_at__isnull=False)
        .select_related("test")
        .order_by("submitted_at")
    )


def _exams(student):
    from .models import ExamPaper

    return ExamPaper.objects.filter(student=student).order_by("exam_date")


def overall_score(test_avg, exam_avg):
    if test_avg is None and exam_avg is None:
        return None
    if test_avg is None:
        return exam_avg
    if exam_avg is None:
        return test_avg
    return round(exam_avg * EXAM_WEIGHT + test_avg * TEST_WEIGHT, 2)


def recompute_student_performance(student):
    """Recalculate and cache the student's score + category on their profile."""
    profile, _ = StudentProfile.objects.get_or_create(user=student)
    test_avg = _avg([a.percentage for a in _attempts(student)])
    exam_avg = _avg([e.percentage for e in _exams(student)])
    score = overall_score(test_avg, exam_avg)
    profile.performance_score = Decimal(str(score)) if score is not None else None
    profile.category = categorise(score)
    profile.performance_updated_at = timezone.now()
    profile.save(update_fields=["performance_score", "category", "performance_updated_at"])
    return profile


def performance_report(student):
    """Detailed breakdown used by the performance page."""
    attempts = list(_attempts(student))
    exams = list(_exams(student))

    test_avg = _avg([a.percentage for a in attempts])
    exam_avg = _avg([e.percentage for e in exams])
    score = overall_score(test_avg, exam_avg)

    by_subject = defaultdict(lambda: {"tests": [], "exams": []})
    by_topic = defaultdict(list)
    for a in attempts:
        subject = a.test.subject or "General"
        by_subject[subject]["tests"].append(a.percentage)
        if a.test.topic:
            by_topic[(subject, a.test.topic)].append(a.percentage)
    for e in exams:
        by_subject[e.subject or "General"]["exams"].append(e.percentage)

    subjects = []
    for name, data in sorted(by_subject.items()):
        t, x = _avg(data["tests"]), _avg(data["exams"])
        s = overall_score(t, x)
        subjects.append(
            {
                "subject": name,
                "test_average": t,
                "exam_average": x,
                "score": s,
                "category": categorise(s),
                "tests_taken": len(data["tests"]),
                "exams_recorded": len(data["exams"]),
            }
        )

    topics = sorted(
        (
            {"subject": subj, "topic": topic, "average": _avg(values), "attempts": len(values)}
            for (subj, topic), values in by_topic.items()
        ),
        key=lambda t: t["average"] if t["average"] is not None else 101,
    )

    timeline = [
        {
            "date": timezone.localtime(a.submitted_at).date().isoformat(),
            "kind": "TEST",
            "title": a.test.title,
            "subject": a.test.subject,
            "percentage": a.percentage,
        }
        for a in attempts
    ] + [
        {
            "date": e.exam_date.isoformat(),
            "kind": "EXAM",
            "title": e.exam_name,
            "subject": e.subject,
            "percentage": e.percentage,
        }
        for e in exams
    ]
    timeline.sort(key=lambda row: row["date"])

    # Trend: compare the average of the latest 3 results with the 3 before them.
    recent = [row["percentage"] for row in timeline if row["percentage"] is not None]
    trend = None
    if len(recent) >= 4:
        latest, previous = _avg(recent[-3:]), _avg(recent[-6:-3])
        trend = round(latest - previous, 2) if previous is not None else None

    return {
        "student": student.id,
        "student_name": student.get_full_name(),
        "overall_score": score,
        "category": categorise(score),
        "test_average": test_avg,
        "exam_average": exam_avg,
        "tests_taken": len(attempts),
        "exams_recorded": len(exams),
        "trend": trend,
        "subjects": subjects,
        "weak_topics": [t for t in topics if t["average"] is not None and t["average"] < 60][:5],
        "strong_topics": [t for t in reversed(topics) if t["average"] is not None and t["average"] >= 80][:5],
        "timeline": timeline,
        "weights": {"exam": EXAM_WEIGHT, "test": TEST_WEIGHT},
    }
