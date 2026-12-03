from django.contrib import admin
from .models import Letter


@admin.register(Letter)
class LetterAdmin(admin.ModelAdmin):
    list_display = ("tracing_no", "symbol", "letter_code", "published_at", "is_amendment", "detail_status")
    list_filter = ("letter_code", "is_amendment", "is_consolidated", "detail_status")
    search_fields = ("symbol", "company_name", "title", "tracing_no")
