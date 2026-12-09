from django.contrib import admin

from .models import Certification, StudentProfile, Subject, TutorAssignment, User


class StudentProfileInline(admin.StackedInline):
    model = StudentProfile
    can_delete = False
    extra = 0


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "first_name", "last_name", "role", "is_blocked", "is_verified", "date_joined")
    list_filter = ("role", "is_blocked", "is_verified")
    search_fields = ("email", "first_name", "last_name")
    exclude = ("password",)
    inlines = [StudentProfileInline]


@admin.register(TutorAssignment)
class TutorAssignmentAdmin(admin.ModelAdmin):
    list_display = ("student", "tutor", "subject", "is_active", "created_at")
    list_filter = ("is_active",)


admin.site.register(Subject)
admin.site.register(Certification)
