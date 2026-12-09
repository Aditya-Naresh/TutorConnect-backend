from django.contrib import admin

from .models import FeeDueDateChange, FeeRecord


class FeeDueDateChangeInline(admin.TabularInline):
    model = FeeDueDateChange
    extra = 0
    readonly_fields = ("previous_date", "new_date", "reason", "changed_by", "changed_at")


@admin.register(FeeRecord)
class FeeRecordAdmin(admin.ModelAdmin):
    list_display = ("student", "title", "amount", "due_date", "status", "paid_on")
    list_filter = ("status",)
    search_fields = ("student__email", "student__first_name", "title")
    inlines = [FeeDueDateChangeInline]
