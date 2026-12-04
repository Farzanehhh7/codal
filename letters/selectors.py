def latest_per_key(snaps):
    """Keep only the newest snapshot per (symbol, period, months, scope, statements-of). `snaps` newest first."""
    seen, out = set(), []
    for s in snaps:
        key = (s.symbol, s.period_end_jalali, s.period_months, s.is_consolidated, s.subject_company)
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out
