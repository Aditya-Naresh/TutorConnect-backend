from django.contrib import admin

from .models import ExamPaper, Note, Question, Test, TestAttempt


class QuestionInline(admin.TabularInline):
    model = Question
    extra = 0


@admin.register(Test)
class TestAdmin(admin.ModelAdmin):
    list_display = ("title", "tutor", "student", "subject", "is_published", "created_at")
    list_filter = ("is_published", "subject")
    inlines = [QuestionInline]


@admin.register(TestAttempt)
class TestAttemptAdmin(admin.ModelAdmin):
    list_display = ("test", "student", "score", "max_score", "submitted_at")


@admin.register(Note)
class NoteAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "subject", "created_at")


@admin.register(ExamPaper)
class ExamPaperAdmin(admin.ModelAdmin):
    list_display = ("student", "subject", "exam_name", "marks_obtained", "max_marks", "status")
    list_filter = ("status", "subject")
