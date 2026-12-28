from django.contrib import admin

from .models import FinancialSnapshot, Letter, StatementLine, StatementTable


class ReadOnlyAdmin(admin.ModelAdmin):
    """All data here is derived from Codal and rebuilt by the pipeline; edits would be overwritten."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Letter)
class LetterAdmin(ReadOnlyAdmin):
    list_display = ("tracing_no", "symbol", "letter_code", "published_at", "subject_company", "is_amendment", "detail_status", "download_status", "parse_status", "parsed_at")
    list_filter = ("letter_code", "is_amendment", "is_consolidated", "detail_status", "download_status", "parse_status", "unit_source")
    search_fields = ("symbol", "company_name", "title", "tracing_no", "subject_company")
    exclude = ("raw",)


@admin.register(FinancialSnapshot)
class FinancialSnapshotAdmin(ReadOnlyAdmin):
    list_display = ("symbol", "subject_company", "is_consolidated", "period_end_jalali", "period_months",
                    "entity_type", "revenue", "net_income", "current_audited", "unit_assumed")
    list_filter = ("entity_type", "is_consolidated", "current_audited", "unit_assumed", "period_months")
    search_fields = ("symbol", "subject_company", "letter__company_name")
    list_select_related = ("letter",)


@admin.register(StatementTable)
class StatementTableAdmin(ReadOnlyAdmin):
    list_display = ("letter", "order", "kind", "is_consolidated", "heading")
    list_filter = ("kind", "is_consolidated")
    search_fields = ("letter__symbol", "heading")
    exclude = ("rows",)   # raw rows can contain personal data (board members' national codes)
    list_select_related = ("letter",)


@admin.register(StatementLine)
class StatementLineAdmin(ReadOnlyAdmin):
    list_display = ("letter", "kind", "is_consolidated", "label", "v1", "v2", "v3", "pct_change")
    list_filter = ("kind", "is_consolidated")
    search_fields = ("label", "letter__symbol")
    list_select_related = ("letter",)
