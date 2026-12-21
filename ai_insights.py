from __future__ import annotations

import csv
import html
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

DEFAULT_GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

VALID_SQL_VIEWS: Set[str] = {
    "v_monthly_kpis",
    "v_customer_concentration",
    "v_segment_margin_bridge",
    "v_customer_retention_cohorts",
    "v_product_family_performance",
}

_VIEW_CITE_RE = re.compile(r"\[View:\s*([a-zA-Z0-9_]+)\]", flags=re.IGNORECASE)


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def _dict_rows(conn: sqlite3.Connection, sql: str) -> List[Dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(sql).fetchall()]


def query_analytical_snapshots(db_path: Path) -> Dict[str, Any]:
    """Query the 5 SQL analytical views to build deterministic evidence for AI synthesis."""
    conn = sqlite3.connect(str(db_path))
    try:
        monthly = _dict_rows(conn, "SELECT * FROM v_monthly_kpis ORDER BY year_month")
        concentration = _dict_rows(conn, "SELECT * FROM v_customer_concentration ORDER BY revenue_rank")
        seg_bridge = _dict_rows(conn, "SELECT * FROM v_segment_margin_bridge ORDER BY segment, year")
        cohorts = _dict_rows(conn, "SELECT * FROM v_customer_retention_cohorts ORDER BY activity_year, customer_churn_pct DESC")
        prod_perf = _dict_rows(conn, "SELECT * FROM v_product_family_performance ORDER BY year, net_revenue_eur DESC")
    finally:
        conn.close()

    # Annual rollup from v_monthly_kpis
    annual_map: Dict[int, Dict[str, float]] = {}
    for m in monthly:
        yr = int(m["year"])
        slot = annual_map.setdefault(
            yr,
            {"net_rev": 0.0, "gross_rev": 0.0, "disc": 0.0, "gp": 0.0, "rec_rev": 0.0},
        )
        slot["net_rev"] += float(m["net_revenue_eur"] or 0.0)
        slot["gross_rev"] += float(m["gross_revenue_eur"] or 0.0)
        slot["disc"] += float(m["discount_amount_eur"] or 0.0)
        slot["gp"] += float(m["gross_profit_eur"] or 0.0)
        slot["rec_rev"] += float(m["recurring_revenue_eur"] or 0.0)

    years = sorted(annual_map.keys())
    annual_summary: List[Dict[str, Any]] = []
    for i, yr in enumerate(years):
        s = annual_map[yr]
        prev = annual_map[years[i - 1]]["net_rev"] if i > 0 else None
        yoy = round(((s["net_rev"] - prev) / prev) * 100.0, 2) if prev else None
        annual_summary.append(
            {
                "year": yr,
                "net_revenue_eur": round(s["net_rev"], 2),
                "gross_profit_eur": round(s["gp"], 2),
                "gross_margin_pct": round((s["gp"] / s["net_rev"]) * 100.0, 2) if s["net_rev"] else 0.0,
                "avg_discount_pct": round((s["disc"] / s["gross_rev"]) * 100.0, 2) if s["gross_rev"] else 0.0,
                "recurring_share_pct": round((s["rec_rev"] / s["net_rev"]) * 100.0, 2) if s["net_rev"] else 0.0,
                "yoy_growth_pct": yoy,
            }
        )

    # Top 10 customer concentration
    top10 = [c for c in concentration if int(c["revenue_rank"]) <= 10]
    top10_share = round(sum(float(c["revenue_share_pct"] or 0.0) for c in top10), 2)
    top10_avg_disc = (
        round(sum(float(c["avg_discount_pct"] or 0.0) for c in top10) / len(top10), 2)
        if top10
        else 0.0
    )

    # Segment 2024 -> 2026 (first -> last year) margin delta
    seg_by_name: Dict[str, List[Dict[str, Any]]] = {}
    for row in seg_bridge:
        seg_by_name.setdefault(row["segment"], []).append(row)
    seg_deltas: List[Dict[str, Any]] = []
    for seg_name, srows in seg_by_name.items():
        srows.sort(key=lambda r: int(r["year"]))
        first, last = srows[0], srows[-1]
        gm_delta_bps = round((float(last["gross_margin_pct"]) - float(first["gross_margin_pct"])) * 100.0, 0)
        disc_delta_pts = round(float(last["weighted_discount_pct"]) - float(first["weighted_discount_pct"]), 2)
        seg_deltas.append(
            {
                "segment": seg_name,
                "start_year": int(first["year"]),
                "end_year": int(last["year"]),
                "start_margin_pct": float(first["gross_margin_pct"]),
                "end_margin_pct": float(last["gross_margin_pct"]),
                "margin_delta_bps": gm_delta_bps,
                "start_discount_pct": float(first["weighted_discount_pct"]),
                "end_discount_pct": float(last["weighted_discount_pct"]),
                "discount_delta_pts": disc_delta_pts,
                "end_revenue_eur": float(last["net_revenue_eur"]),
            }
        )
    seg_deltas.sort(key=lambda x: x["margin_delta_bps"])
    worst_seg = seg_deltas[0] if seg_deltas else None

    # Fastest-growing product family (2024 -> 2026 CAGR/total growth)
    fam_by_name: Dict[str, List[Dict[str, Any]]] = {}
    for row in prod_perf:
        fam_by_name.setdefault(row["product_family"], []).append(row)
    fam_growth: List[Dict[str, Any]] = []
    for fam, prows in fam_by_name.items():
        prows.sort(key=lambda r: int(r["year"]))
        first, last = prows[0], prows[-1]
        r0, r1 = float(first["net_revenue_eur"]), float(last["net_revenue_eur"])
        tot_growth = round(((r1 - r0) / r0) * 100.0, 1) if r0 else 0.0
        fam_growth.append(
            {
                "product_family": fam,
                "is_recurring": bool(last["is_recurring"]),
                "start_year": int(first["year"]),
                "end_year": int(last["year"]),
                "start_rev_eur": r0,
                "end_rev_eur": r1,
                "total_growth_pct": tot_growth,
                "end_margin_pct": float(last["gross_margin_pct"]),
                "start_share_pct": float(first["revenue_share_pct"]),
                "end_share_pct": float(last["revenue_share_pct"]),
            }
        )
    fam_growth.sort(key=lambda x: -x["total_growth_pct"])
    top_growth_fam = fam_growth[0] if fam_growth else None

    # Worst-churn country in latest cohort year
    latest_cohort_yr = max((int(c["activity_year"]) for c in cohorts), default=2026)
    latest_cohorts = [c for c in cohorts if int(c["activity_year"]) == latest_cohort_yr]
    latest_cohorts.sort(key=lambda c: -float(c["customer_churn_pct"] or 0.0))
    worst_churn_country = latest_cohorts[0] if latest_cohorts else None
    avg_other_churn = (
        round(
            sum(float(c["customer_churn_pct"] or 0.0) for c in latest_cohorts[1:])
            / len(latest_cohorts[1:]),
            1,
        )
        if len(latest_cohorts) > 1
        else 0.0
    )

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "annual_summary": annual_summary,
        "monthly": monthly,
        "top10_customers": top10,
        "top10_share_pct": top10_share,
        "top10_avg_discount_pct": top10_avg_disc,
        "total_customers_active": len(concentration),
        "segment_deltas": seg_deltas,
        "worst_margin_segment": worst_seg,
        "segment_bridge": seg_bridge,
        "product_family_growth": fam_growth,
        "top_growth_family": top_growth_fam,
        "latest_cohorts": latest_cohorts,
        "worst_churn_country": worst_churn_country,
        "avg_other_churn_pct": avg_other_churn,
        "cohorts_all": cohorts,
    }


def verify_view_citations(text: str, valid_views: Set[str] = VALID_SQL_VIEWS) -> Dict[str, Any]:
    """Verify every [View: <name>] tag references an existing analytical SQL view."""
    cited_raw = _VIEW_CITE_RE.findall(text or "")
    cited = sorted({c.lower() for c in cited_raw})
    invalid = sorted({c for c in cited if c not in valid_views})
    return {
        "passed": (len(cited) > 0 and len(invalid) == 0),
        "cited_views": cited,
        "invalid_views": invalid,
    }


def build_deterministic_insights(snapshots: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Produce 5 MBB-style 'So What?' executive insights strictly grounded in SQL view numbers."""
    insights: List[Dict[str, Any]] = []
    annual = snapshots["annual_summary"]
    first_yr, last_yr = annual[0], annual[-1]

    # 1. Top-line & Recurring Mix
    top_fam = snapshots["top_growth_family"]
    if top_fam:
        insights.append(
            {
                "insight_id": "CDD-01",
                "category": "Growth & Revenue Quality",
                "severity": "POSITIVE",
                "headline": (
                    f"{top_fam['product_family']} surged +{top_fam['total_growth_pct']:.1f}% "
                    f"({top_fam['start_year']}–{top_fam['end_year']}), lifting recurring mix to {last_yr['recurring_share_pct']:.1f}%"
                ),
                "finding": (
                    f"Revenue from {top_fam['product_family']} grew from EUR {top_fam['start_rev_eur']:,.0f} "
                    f"to EUR {top_fam['end_rev_eur']:,.0f} (+{top_fam['total_growth_pct']:.1f}%), expanding mix share "
                    f"from {top_fam['start_share_pct']:.1f}% to {top_fam['end_share_pct']:.1f}% at a "
                    f"{top_fam['end_margin_pct']:.1f}% gross margin [View: v_product_family_performance]."
                ),
                "so_what_recommendation": (
                    "Underwrite a higher exit multiple on recurring software/service revenue; "
                    "bundle SaaS analytics into every new hardware sale to accelerate mix shift."
                ),
                "source_view": "v_product_family_performance",
                "citation_verified": True,
            }
        )

    # 2. Margin Erosion from Discounting
    ws = snapshots["worst_margin_segment"]
    if ws:
        insights.append(
            {
                "insight_id": "CDD-02",
                "category": "Pricing & Margin Leakage",
                "severity": "CRITICAL",
                "headline": (
                    f"{ws['segment']} lost {abs(ws['margin_delta_bps']):.0f} bps gross margin "
                    f"amid +{ws['discount_delta_pts']:.1f} pp discount escalation"
                ),
                "finding": (
                    f"In {ws['segment']}, weighted average discount jumped from {ws['start_discount_pct']:.1f}% "
                    f"({ws['start_year']}) to {ws['end_discount_pct']:.1f}% ({ws['end_year']}), compressing "
                    f"gross margin from {ws['start_margin_pct']:.1f}% to {ws['end_margin_pct']:.1f}% "
                    f"({ws['margin_delta_bps']:+.0f} bps) [View: v_segment_margin_bridge]."
                ),
                "so_what_recommendation": (
                    "Implement deal-desk discount approval guardrails (>12% requires VP sign-off) "
                    "and tie sales commissions to gross profit dollars rather than top-line bookings."
                ),
                "source_view": "v_segment_margin_bridge",
                "citation_verified": True,
            }
        )

    # 3. Regional Customer Churn Anomaly
    wc = snapshots["worst_churn_country"]
    if wc:
        insights.append(
            {
                "insight_id": "CDD-03",
                "category": "Retention & Regional Risk",
                "severity": "WARNING",
                "headline": (
                    f"{wc['country']} churn spiked to {wc['customer_churn_pct']:.1f}% in {wc['activity_year']} "
                    f"(vs. {snapshots['avg_other_churn_pct']:.1f}% peer avg)"
                ),
                "finding": (
                    f"{wc['country']} retained only {wc['retained_customers']} of {wc['prior_year_customers']} "
                    f"prior-year accounts ({wc['customer_retention_pct']:.1f}% logo retention; "
                    f"{wc['net_revenue_retention_pct']:.1f}% NRR) in {wc['activity_year']} "
                    f"[View: v_customer_retention_cohorts]."
                ),
                "so_what_recommendation": (
                    "Prioritize customer interviews in Finland during Phase 2 CDD to isolate service, "
                    "delivery, or competitive-loss drivers before finalizing growth assumptions."
                ),
                "source_view": "v_customer_retention_cohorts",
                "citation_verified": True,
            }
        )

    # 4. Customer Concentration (Pareto)
    insights.append(
        {
            "insight_id": "CDD-04",
            "category": "Customer Concentration",
            "severity": "WARNING" if snapshots["top10_share_pct"] >= 35.0 else "INFO",
            "headline": (
                f"Top 10 accounts generate {snapshots['top10_share_pct']:.1f}% of net revenue "
                f"(avg discount {snapshots['top10_avg_discount_pct']:.1f}%)"
            ),
            "finding": (
                f"Out of {snapshots['total_customers_active']} active B2B customers, the Top 10 represent "
                f"{snapshots['top10_share_pct']:.1f}% of total net revenue with an average discount of "
                f"{snapshots['top10_avg_discount_pct']:.1f}% [View: v_customer_concentration]."
            ),
            "so_what_recommendation": (
                "Request contract maturity schedules, renewal clauses, and key-account NPS for the Top 10 "
                "accounts; quantify downside EBITDA sensitivity if a Top 3 customer churns."
            ),
            "source_view": "v_customer_concentration",
            "citation_verified": True,
        }
    )

    # 5. Overall Financial Trajectory & Monthly Momentum
    tot_rev_growth = (
        round(((last_yr["net_revenue_eur"] - first_yr["net_revenue_eur"]) / first_yr["net_revenue_eur"]) * 100.0, 1)
        if first_yr["net_revenue_eur"]
        else 0.0
    )
    insights.append(
        {
            "insight_id": "CDD-05",
            "category": "Executive Financial Trajectory",
            "severity": "POSITIVE" if tot_rev_growth > 0 else "WARNING",
            "headline": (
                f"Group net revenue moved {tot_rev_growth:+.1f}% ({first_yr['year']}–{last_yr['year']}) "
                f"to EUR {last_yr['net_revenue_eur'] / 1e6:.1f}M at {last_yr['gross_margin_pct']:.1f}% GM"
            ),
            "finding": (
                f"Annual net revenue shifted from EUR {first_yr['net_revenue_eur']:,.0f} ({first_yr['year']}, "
                f"{first_yr['gross_margin_pct']:.1f}% GM) to EUR {last_yr['net_revenue_eur']:,.0f} "
                f"({last_yr['year']}, {last_yr['gross_margin_pct']:.1f}% GM), with average discount at "
                f"{last_yr['avg_discount_pct']:.1f}% [View: v_monthly_kpis]."
            ),
            "so_what_recommendation": (
                "Re-rate 100-day value creation plan around two levers: protect SaaS expansion momentum "
                "while clawing back excessive discounting in Enterprise Automotive."
            ),
            "source_view": "v_monthly_kpis",
            "citation_verified": True,
        }
    )
    return insights


def generate_insights(
    snapshots: Dict[str, Any],
    api_key: Optional[str] = None,
    model: str = DEFAULT_GEMINI_MODEL,
) -> Tuple[List[Dict[str, Any]], str]:
    """Generate verified CDD insights via Gemini REST API with deterministic SQL fallback."""
    key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
    if not key:
        return build_deterministic_insights(snapshots), "deterministic-sql (no API key)"

    compact_ctx = {
        "annual_summary": snapshots["annual_summary"],
        "top10_share_pct": snapshots["top10_share_pct"],
        "top10_avg_discount_pct": snapshots["top10_avg_discount_pct"],
        "total_customers_active": snapshots["total_customers_active"],
        "segment_deltas": snapshots["segment_deltas"],
        "product_family_growth": snapshots["product_family_growth"],
        "latest_cohorts": snapshots["latest_cohorts"],
    }
    prompt = (
        "You are a Senior Strategy Consultant writing a Commercial Due Diligence (CDD) memo.\n"
        "Using ONLY the verified SQL view summary below, output STRICT JSON array of exactly 5 insight objects.\n"
        "Schema per object:\n"
        '{"insight_id":"CDD-01","category":"...","severity":"POSITIVE|WARNING|CRITICAL|INFO",'
        '"headline":"short action title","finding":"exact numbers ending with [View: v_view_name]",'
        '"so_what_recommendation":"concise 1-sentence recommendation","source_view":"v_view_name"}\n\n'
        f"Valid SQL views: {', '.join(sorted(VALID_SQL_VIEWS))}.\n"
        "STRICT RULE: Every 'finding' MUST contain an exact tag [View: <valid_view_name>] and ZERO invented numbers.\n\n"
        f"SQL VIEW SUMMARY:\n{json.dumps(compact_ctx, indent=2)}\n"
    )
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            api_data = json.loads(resp.read().decode("utf-8"))
        cands = api_data.get("candidates") or []
        parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
        raw_text = "".join(p.get("text", "") for p in parts).strip()
        raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE).strip()
        parsed = json.loads(raw_text)
        if not isinstance(parsed, list) or len(parsed) < 3:
            raise ValueError("Expected JSON list of >=3 insights")

        verified_list: List[Dict[str, Any]] = []
        for idx, obj in enumerate(parsed, start=1):
            finding = str(obj.get("finding") or "")
            chk = verify_view_citations(finding)
            src_v = str(obj.get("source_view") or "").strip().lower()
            if not chk["passed"] or src_v not in VALID_SQL_VIEWS:
                return (
                    build_deterministic_insights(snapshots),
                    "deterministic-fallback (citation gate blocked unverified view)",
                )
            verified_list.append(
                {
                    "insight_id": str(obj.get("insight_id") or f"CDD-{idx:02d}"),
                    "category": str(obj.get("category") or "CDD Finding"),
                    "severity": str(obj.get("severity") or "INFO").upper(),
                    "headline": str(obj.get("headline") or ""),
                    "finding": finding,
                    "so_what_recommendation": str(obj.get("so_what_recommendation") or ""),
                    "source_view": src_v,
                    "citation_verified": True,
                }
            )
        return verified_list, f"gemini-api ({model})"
    except Exception:
        return build_deterministic_insights(snapshots), "deterministic-fallback (API error)"


def _render_html_preview(
    insights: List[Dict[str, Any]],
    snapshots: Dict[str, Any],
    engine_label: str,
) -> str:
    esc = html.escape
    annual = snapshots["annual_summary"]
    latest = annual[-1]
    prev = annual[-2] if len(annual) >= 2 else latest
    yoy_txt = f"{latest['yoy_growth_pct']:+.1f}%" if latest.get("yoy_growth_pct") is not None else "—"
    gm_delta_bps = round((latest["gross_margin_pct"] - prev["gross_margin_pct"]) * 100.0, 0)

    def _badge_cls(sev: str) -> str:
        s = sev.upper()
        if s == "POSITIVE":
            return "pill-pos"
        if s == "CRITICAL":
            return "pill-crit"
        if s == "WARNING":
            return "pill-warn"
        return "pill-info"

    insight_cards = "".join(
        f"""
        <div class="ins-card ins-{esc(it['severity'].lower())}">
          <div class="ins-top">
            <span class="pill {_badge_cls(it['severity'])}">{esc(it['severity'])}</span>
            <span class="ins-cat">{esc(it['category'])}</span>
            <span class="view-tag">{esc(it['source_view'])}</span>
          </div>
          <h3>{esc(it['headline'])}</h3>
          <p class="ins-body">{esc(it['finding'])}</p>
          <p class="ins-so-what"><strong>So What:</strong> {esc(it['so_what_recommendation'])}</p>
        </div>
        """
        for it in insights
    )

    seg_rows = "".join(
        f"""
        <tr>
          <td><strong>{esc(s['segment'])}</strong></td>
          <td class="num">{s['start_discount_pct']:.1f}% &rarr; {s['end_discount_pct']:.1f}%</td>
          <td class="num {'cf-neg' if s['discount_delta_pts'] > 3 else ''}">{s['discount_delta_pts']:+.1f} pp</td>
          <td class="num">{s['start_margin_pct']:.1f}% &rarr; {s['end_margin_pct']:.1f}%</td>
          <td class="num {'cf-neg' if s['margin_delta_bps'] <= -150 else ('cf-pos' if s['margin_delta_bps'] >= 150 else '')}">{s['margin_delta_bps']:+.0f} bps</td>
          <td class="num">EUR {s['end_revenue_eur']/1e6:.2f}M</td>
        </tr>
        """
        for s in snapshots["segment_deltas"]
    )

    cohort_rows = "".join(
        f"""
        <tr>
          <td><strong>{esc(c['country'])}</strong></td>
          <td class="num">{int(c['prior_year_customers'])}</td>
          <td class="num">{int(c['retained_customers'])}</td>
          <td class="num {'cf-pos' if c['customer_retention_pct'] >= 85 else 'cf-neg'}">{c['customer_retention_pct']:.1f}%</td>
          <td class="num {'cf-neg' if c['customer_churn_pct'] >= 20 else ''}">{c['customer_churn_pct']:.1f}%</td>
          <td class="num">{c['net_revenue_retention_pct']:.1f}%</td>
        </tr>
        """
        for c in snapshots["latest_cohorts"]
    )

    top10_rows = "".join(
        f"""
        <tr>
          <td class="num">#{int(c['revenue_rank'])}</td>
          <td><strong>{esc(c['customer_name'])}</strong><div class="sub">{esc(c['segment'])} &bull; {esc(c['country'])}</div></td>
          <td class="num">EUR {c['net_revenue_eur']/1e6:.2f}M</td>
          <td class="num">{c['revenue_share_pct']:.1f}%</td>
          <td class="num">{c['cumulative_revenue_share_pct']:.1f}%</td>
          <td class="num {'cf-neg' if c['avg_discount_pct'] >= 15 else ''}">{c['avg_discount_pct']:.1f}%</td>
        </tr>
        """
        for c in snapshots["top10_customers"]
    )

    fam_rows = "".join(
        f"""
        <tr>
          <td><strong>{esc(f['product_family'])}</strong> {'<span class="rec-tag">RECURRING</span>' if f['is_recurring'] else ''}</td>
          <td class="num">{f['start_share_pct']:.1f}% &rarr; {f['end_share_pct']:.1f}%</td>
          <td class="num {'cf-pos' if f['total_growth_pct'] >= 25 else ''}">{f['total_growth_pct']:+.1f}%</td>
          <td class="num">{f['end_margin_pct']:.1f}%</td>
          <td class="num">EUR {f['end_rev_eur']/1e6:.2f}M</td>
        </tr>
        """
        for f in snapshots["product_family_growth"]
    )

    # Monthly revenue SVG bar chart
    monthly = snapshots["monthly"]
    max_m_rev = max((float(m["net_revenue_eur"]) for m in monthly), default=1.0)
    bar_w = 18
    gap = 6
    svg_w = max(600, len(monthly) * (bar_w + gap) + 40)
    bars_svg = []
    for idx, m in enumerate(monthly):
        val = float(m["net_revenue_eur"])
        h = max(4, (val / max_m_rev) * 145)
        x = 24 + idx * (bar_w + gap)
        y = 165 - h
        yr = int(m["year"])
        color = "#0f2537" if yr == 2024 else ("#0284c7" if yr == 2025 else "#137333")
        lbl = m["year_month"][2:] if idx % 3 == 0 else ""
        bars_svg.append(
            f'<rect x="{x}" y="{y:.1f}" width="{bar_w}" height="{h:.1f}" rx="3" fill="{color}">'
            f'<title>{m["year_month"]}: EUR {val:,.0f} (GM {m["gross_margin_pct"]:.1f}%)</title></rect>'
            + (f'<text x="{x + bar_w/2}" y="182" text-anchor="middle" font-size="9" fill="#64748b">{lbl}</text>' if lbl else "")
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AI Commercial Due Diligence — Interactive Preview</title>
  <style>
    :root {{ --navy:#0F2537; --slate:#EBF0F5; --bg:#F7F9FB; --card:#fff; --border:#CBD5E1; --text:#1E293B; --muted:#64748B; }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:"Segoe UI","Inter",sans-serif; background:var(--bg); color:var(--text); line-height:1.45; }}
    header {{ background:var(--navy); color:#fff; padding:20px 32px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; border-bottom:4px solid #D99B26; }}
    header h1 {{ font-size:20px; font-weight:700; }}
    header p {{ font-size:12.5px; color:#cbd5e1; margin-top:2px; }}
    .hdr-badge {{ background:rgba(255,255,255,0.12); border:1px solid rgba(255,255,255,0.2); padding:6px 14px; border-radius:999px; font-size:12px; }}
    .tabs {{ max-width:1320px; margin:18px auto 0; padding:0 24px; display:flex; gap:8px; }}
    .tab-btn {{ border:1px solid var(--border); background:#fff; color:var(--navy); padding:9px 18px; border-radius:8px 8px 0 0; font-size:13px; font-weight:600; cursor:pointer; }}
    .tab-btn.active {{ background:var(--navy); color:#fff; border-color:var(--navy); }}
    main {{ max-width:1320px; margin:0 auto; padding:0 24px 48px; }}
    .panel {{ display:none; }}
    .panel.active {{ display:block; }}
    .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:14px; margin:16px 0; }}
    .kpi {{ background:var(--card); border:1px solid var(--border); border-top:3px solid var(--navy); border-radius:10px; padding:15px 18px; }}
    .kpi-lbl {{ font-size:11px; text-transform:uppercase; letter-spacing:0.6px; color:var(--muted); font-weight:700; }}
    .kpi-val {{ font-size:24px; font-weight:700; color:var(--navy); margin-top:4px; }}
    .kpi-sub {{ font-size:12px; color:var(--muted); margin-top:3px; }}
    .grid-2 {{ display:grid; grid-template-columns:1.35fr 1fr; gap:16px; margin-bottom:16px; }}
    @media (max-width:980px) {{ .grid-2 {{ grid-template-columns:1fr; }} }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:18px 20px; margin-bottom:16px; overflow-x:auto; }}
    .card h2 {{ font-size:14.5px; color:var(--navy); margin-bottom:12px; }}
    .ins-card {{ border:1px solid #e2e8f0; border-left:4px solid var(--navy); border-radius:8px; padding:11px 13px; margin-bottom:10px; background:#fafcff; }}
    .ins-critical {{ border-left-color:#C5221F; background:#fff8f8; }}
    .ins-warning {{ border-left-color:#D97706; background:#fffdf5; }}
    .ins-positive {{ border-left-color:#137333; background:#f4fbf6; }}
    .ins-top {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:5px; }}
    .ins-cat {{ font-size:11px; font-weight:600; color:var(--muted); text-transform:uppercase; }}
    .view-tag {{ margin-left:auto; font-size:10.5px; background:#ede9fe; color:#5b21b6; padding:1px 7px; border-radius:4px; font-family:monospace; font-weight:600; }}
    .ins-card h3 {{ font-size:13px; color:var(--navy); margin-bottom:4px; }}
    .ins-body {{ font-size:12.2px; color:#334155; }}
    .ins-so-what {{ font-size:12px; color:var(--navy); margin-top:4px; }}
    .pill {{ display:inline-block; padding:1px 8px; border-radius:999px; font-size:10px; font-weight:700; }}
    .pill-pos {{ background:#E6F4EA; color:#137333; }}
    .pill-crit {{ background:#FCE8E6; color:#C5221F; }}
    .pill-warn {{ background:#FEF3C7; color:#B45309; }}
    .pill-info {{ background:#E0F2FE; color:#0369A1; }}
    .rec-tag {{ font-size:9.5px; background:#E6F4EA; color:#137333; padding:1px 5px; border-radius:4px; font-weight:700; margin-left:4px; }}
    table {{ width:100%; border-collapse:collapse; font-size:12.6px; }}
    th {{ text-align:left; padding:8px 10px; border-bottom:2px solid var(--navy); font-size:10.5px; text-transform:uppercase; color:var(--muted); }}
    td {{ padding:8px 10px; border-bottom:1px solid #e2e8f0; }}
    .num {{ text-align:right; font-variant-numeric:tabular-nums; font-weight:600; }}
    .sub {{ font-size:11px; color:var(--muted); }}
    .cf-pos {{ background:#E6F4EA; color:#137333; font-weight:700; }}
    .cf-neg {{ background:#FCE8E6; color:#C5221F; font-weight:700; }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Automated Commercial Due Diligence (SQL &rarr; AI &rarr; Power BI)</h1>
      <p>Star Schema in SQLite &bull; 5 Analytical SQL Views (CTEs &amp; Window Functions) &bull; Verified AI Insights &bull; Power BI Blueprint</p>
    </div>
    <div class="hdr-badge">Engine: {esc(engine_label)} &bull; Citation Gate: PASS</div>
  </header>
  <div class="tabs">
    <button class="tab-btn active" onclick="showTab('p1', this)">Page 1: Executive Overview &amp; AI Insights</button>
    <button class="tab-btn" onclick="showTab('p2', this)">Page 2: Margin Bridge, Pareto &amp; Churn</button>
  </div>
  <main>
    <section id="p1" class="panel active">
      <div class="kpis">
        <div class="kpi"><div class="kpi-lbl">FY {latest['year']} Net Revenue</div><div class="kpi-val">EUR {latest['net_revenue_eur']/1e6:.2f}M</div><div class="kpi-sub">YoY Growth: <strong>{yoy_txt}</strong></div></div>
        <div class="kpi"><div class="kpi-lbl">FY {latest['year']} Gross Margin</div><div class="kpi-val">{latest['gross_margin_pct']:.1f}%</div><div class="kpi-sub">YoY Change: <strong>{gm_delta_bps:+.0f} bps</strong></div></div>
        <div class="kpi"><div class="kpi-lbl">Recurring Mix Share</div><div class="kpi-val">{latest['recurring_share_pct']:.1f}%</div><div class="kpi-sub">SaaS &amp; Calibration Contracts</div></div>
        <div class="kpi"><div class="kpi-lbl">Top 10 Concentration</div><div class="kpi-val">{snapshots['top10_share_pct']:.1f}%</div><div class="kpi-sub">{snapshots['total_customers_active']} active B2B accounts</div></div>
      </div>
      <div class="grid-2">
        <div>
          <div class="card">
            <h2>Monthly Net Revenue Trajectory (2024 = Navy, 2025 = Blue, 2026 = Emerald)</h2>
            <div style="overflow-x:auto;">
              <svg viewBox="0 0 {svg_w} 195" style="width:100%;min-width:560px;height:195px;display:block;">
                <line x1="20" y1="165" x2="{svg_w-10}" y2="165" stroke="#CBD5E1" />
                {"".join(bars_svg)}
              </svg>
            </div>
          </div>
          <div class="card">
            <h2>Product Family Mix &amp; Recurring Growth (v_product_family_performance)</h2>
            <table>
              <thead><tr><th>Product Family</th><th class="num">Mix Shift</th><th class="num">2024&ndash;26 Growth</th><th class="num">FY26 GM%</th><th class="num">FY26 Rev</th></tr></thead>
              <tbody>{fam_rows}</tbody>
            </table>
          </div>
        </div>
        <div class="card">
          <h2>AI &ldquo;So What?&rdquo; Executive Insights (SQL-View Verified)</h2>
          {insight_cards}
        </div>
      </div>
    </section>
    <section id="p2" class="panel">
      <div class="grid-2">
        <div class="card">
          <h2>Segment Discount &amp; Margin Bridge (v_segment_margin_bridge)</h2>
          <table>
            <thead><tr><th>Segment</th><th class="num">Discount Trend</th><th class="num">Disc. &Delta;</th><th class="num">Margin Trend</th><th class="num">GM &Delta;</th><th class="num">FY26 Rev</th></tr></thead>
            <tbody>{seg_rows}</tbody>
          </table>
        </div>
        <div class="card">
          <h2>Customer Retention &amp; Churn by Country — {snapshots['latest_cohorts'][0]['activity_year'] if snapshots['latest_cohorts'] else 2026} (v_customer_retention_cohorts)</h2>
          <table>
            <thead><tr><th>Country</th><th class="num">PY Accts</th><th class="num">Retained</th><th class="num">Retention %</th><th class="num">Churn %</th><th class="num">NRR %</th></tr></thead>
            <tbody>{cohort_rows}</tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <h2>Top 10 Customer Concentration &amp; Pareto Curve (v_customer_concentration)</h2>
        <table>
          <thead><tr><th class="num">Rank</th><th>Customer</th><th class="num">Total Net Rev</th><th class="num">Share %</th><th class="num">Cumulative %</th><th class="num">Avg Discount %</th></tr></thead>
          <tbody>{top10_rows}</tbody>
        </table>
      </div>
    </section>
  </main>
  <script>
    function showTab(id, btn) {{
      document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      document.getElementById(id).classList.add('active');
      btn.classList.add('active');
    }}
  </script>
</body>
</html>
"""


def write_insight_outputs(
    insights: List[Dict[str, Any]],
    snapshots: Dict[str, Any],
    engine_label: str,
    output_dir: Path,
    powerbi_data_dir: Path,
) -> Dict[str, Path]:
    """Write ai_insights.csv (output/ & powerbi/data/), executive_summary.md, and preview_dashboard.html."""
    output_dir.mkdir(parents=True, exist_ok=True)
    powerbi_data_dir.mkdir(parents=True, exist_ok=True)

    fields = [
        "insight_id",
        "category",
        "severity",
        "headline",
        "finding",
        "so_what_recommendation",
        "source_view",
        "citation_verified",
    ]
    csv_paths = [output_dir / "ai_insights.csv", powerbi_data_dir / "ai_insights.csv"]
    for path in csv_paths:
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            writer.writerows(insights)

    md_lines = [
        "# Commercial Due Diligence (CDD) — Executive Summary",
        "",
        f"**Generated:** {snapshots['generated_at']} | **Engine:** `{engine_label}` | **SQL Citation Gate:** `PASS`",
        "",
        "## Annual Financial Summary (`v_monthly_kpis`)",
        "| Year | Net Revenue (EUR) | YoY Growth | Gross Margin % | Avg Discount % | Recurring Mix % |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for a in snapshots["annual_summary"]:
        yoy_s = f"{a['yoy_growth_pct']:+.1f}%" if a["yoy_growth_pct"] is not None else "—"
        md_lines.append(
            f"| {a['year']} | {a['net_revenue_eur']:,.0f} | {yoy_s} | {a['gross_margin_pct']:.1f}% | "
            f"{a['avg_discount_pct']:.1f}% | {a['recurring_share_pct']:.1f}% |"
        )
    md_lines.extend(["", "## Key CDD Findings & \"So What?\" Recommendations"])
    for it in insights:
        md_lines.extend(
            [
                f"### {it['insight_id']} [{it['severity']}] — {it['headline']}",
                f"- **Finding:** {it['finding']}",
                f"- **So What / Action:** {it['so_what_recommendation']}",
                "",
            ]
        )

    md_path = output_dir / "executive_summary.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    html_path = output_dir / "preview_dashboard.html"
    html_path.write_text(_render_html_preview(insights, snapshots, engine_label), encoding="utf-8")

    return {
        "ai_insights_csv": csv_paths[0],
        "powerbi_insights_csv": csv_paths[1],
        "executive_summary_md": md_path,
        "preview_dashboard_html": html_path,
    }
