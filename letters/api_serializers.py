from rest_framework import serializers

from .models import FinancialSnapshot, Letter, StatementLine

CODAL = "https://www.codal.ir"


class SnapshotSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="letter.company_name")
    tracing_no = serializers.IntegerField(source="letter.tracing_no")
    statements_of = serializers.SerializerMethodField()
    own_statements = serializers.SerializerMethodField()
    scope = serializers.SerializerMethodField()
    unit = serializers.SerializerMethodField()
    codal_url = serializers.SerializerMethodField()

    class Meta:
        model = FinancialSnapshot
        fields = [
            "id", "symbol", "company_name", "statements_of", "own_statements", "subject_company",
            "scope", "is_consolidated", "period_end_jalali", "period_months", "entity_type",
            "current_audited", "unit_assumed", "unit",
            "revenue", "cogs", "gross_profit", "operating_profit", "finance_cost", "net_income",
            "total_assets", "current_assets", "total_liabilities", "current_liabilities", "equity", "cash",
            "prev_revenue", "prev_net_income",
            "gross_margin", "operating_margin", "net_margin", "current_ratio", "debt_ratio",
            "equity_ratio", "revenue_growth", "net_income_growth",
            "forecast_period_end_jalali", "forecast_months", "forecast_revenue", "forecast_full_year_revenue", "forecast_cogs",
            "forecast_gross_margin", "forecast_revenue_growth",
            "tracing_no", "published_at", "codal_url",
        ]

    def get_statements_of(self, obj):
        return obj.subject_company or obj.letter.company_name

    def get_own_statements(self, obj):
        return not obj.subject_company

    def get_scope(self, obj):
        return "consolidated" if obj.is_consolidated else "standalone"

    def get_unit(self, obj):
        return "million_rial"   # all money fields are normalised to million rials

    def get_codal_url(self, obj):
        return CODAL + obj.letter.url


class LetterSerializer(serializers.ModelSerializer):
    parsed = serializers.SerializerMethodField()
    codal_url = serializers.SerializerMethodField()

    class Meta:
        model = Letter
        fields = [
            "tracing_no", "symbol", "company_name", "title", "letter_code", "published_at",
            "is_amendment", "is_consolidated", "is_audited", "period_months", "period_end_jalali",
            "subject_company", "has_html", "has_pdf", "has_excel", "has_attachment",
            "unit_text", "unit_rials", "unit_source", "parsed", "codal_url", "excel_url",
        ]

    def get_parsed(self, obj):
        return obj.parsed_at is not None

    def get_codal_url(self, obj):
        return CODAL + obj.url


class LineSerializer(serializers.ModelSerializer):
    class Meta:
        model = StatementLine
        fields = ["order", "section", "label", "v1", "v2", "v3", "pct_change"]


class SymbolSerializer(serializers.Serializer):
    symbol = serializers.CharField()
    company_name = serializers.CharField()
    letters = serializers.IntegerField()
    parsed_letters = serializers.IntegerField()
    snapshots = serializers.IntegerField()
    latest_published_at = serializers.DateTimeField()
