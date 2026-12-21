from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

RAW_CSV_COLUMNS: Tuple[str, ...] = (
    "order_line_id",
    "order_id",
    "order_date",
    "customer_id",
    "customer_name",
    "segment",
    "country",
    "account_tier",
    "cohort_year",
    "product_id",
    "product_name",
    "product_family",
    "is_recurring",
    "quantity",
    "unit_list_price_eur",
    "discount_pct",
    "gross_revenue_eur",
    "discount_amount_eur",
    "net_revenue_eur",
    "cogs_eur",
    "gross_profit_eur",
)

_COUNTRIES: List[Tuple[str, float]] = [
    ("Sweden", 0.34),
    ("Germany", 0.26),
    ("Norway", 0.16),
    ("Finland", 0.14),
    ("Denmark", 0.10),
]

_SEGMENTS: List[Tuple[str, float]] = [
    ("Enterprise Automotive", 0.28),
    ("Industrial Manufacturing", 0.30),
    ("Energy & Infrastructure", 0.22),
    ("Precision MedTech", 0.20),
]

_PRODUCTS: List[Dict[str, Any]] = [
    # Hardware Systems (~46% gross margin before discounts)
    {"id": "PRD-101", "name": "CMM Coordinate Scanner Pro", "family": "Hardware Systems", "rec": 0, "price": 4200.0, "cost": 2260.0},
    {"id": "PRD-102", "name": "Laser Tracker Industrial X2", "family": "Hardware Systems", "rec": 0, "price": 3100.0, "cost": 1680.0},
    {"id": "PRD-103", "name": "Inline Optical Sensor Unit", "family": "Hardware Systems", "rec": 0, "price": 1850.0, "cost": 990.0},
    {"id": "PRD-104", "name": "Automated Rig Controller", "family": "Hardware Systems", "rec": 0, "price": 2400.0, "cost": 1290.0},
    # Aftermarket Spare Parts (~58% gross margin before discounts)
    {"id": "PRD-201", "name": "Precision Probe Tip Kit", "family": "Aftermarket Spare Parts", "rec": 0, "price": 320.0, "cost": 134.0},
    {"id": "PRD-202", "name": "Optical Lens Assembly", "family": "Aftermarket Spare Parts", "rec": 0, "price": 690.0, "cost": 290.0},
    {"id": "PRD-203", "name": "Servo Actuator Module", "family": "Aftermarket Spare Parts", "rec": 0, "price": 540.0, "cost": 228.0},
    {"id": "PRD-204", "name": "Calibration Reference Artefact", "family": "Aftermarket Spare Parts", "rec": 0, "price": 450.0, "cost": 185.0},
    # Recurring SaaS & Calibration (~80% gross margin before discounts — growth engine!)
    {"id": "PRD-301", "name": "Metrology Cloud Analytics (Seat)", "family": "Recurring SaaS & Calibration", "rec": 1, "price": 1450.0, "cost": 290.0},
    {"id": "PRD-302", "name": "Predictive Maintenance SaaS", "family": "Recurring SaaS & Calibration", "rec": 1, "price": 1950.0, "cost": 370.0},
    {"id": "PRD-303", "name": "Annual ISO Calibration Plan", "family": "Recurring SaaS & Calibration", "rec": 1, "price": 1200.0, "cost": 265.0},
    {"id": "PRD-304", "name": "Remote Diagnostics Subscription", "family": "Recurring SaaS & Calibration", "rec": 1, "price": 880.0, "cost": 175.0},
]

_NAME_PREFIXES = (
    "Nordic", "Scandia", "Baltic", "Vanguard", "Apex", "Helios", "Berg", "Krona",
    "Rhein", "Bavaria", "Fjord", "Oslo", "Turku", "Hansa", "Alba", "Vectra",
    "Solis", "Titan", "Polar", "Svensk", "Dansk", "Suomi", "Aethel", "Kinetix",
)
_NAME_SUFFIXES = (
    "Precision AB", "Industries GmbH", "Systems AS", "Automation Oy", "Tech A/S",
    "Engineering AB", "Components GmbH", "Robotics AB", "Dynamics Oy", "MedTech AS",
    "Manufacturing GmbH", "Solutions AB", "Group A/S", "Motors GmbH", "Aerospace AB",
)


def _weighted_choice(rng: random.Random, options: List[Tuple[str, float]]) -> str:
    r = rng.random()
    acc = 0.0
    for val, w in options:
        acc += w
        if r <= acc:
            return val
    return options[-1][0]


def _maybe_dirty(rng: random.Random, val: str) -> str:
    """Inject realistic ERP string noise (whitespace / casing) so SQL ETL cleaning is meaningful."""
    r = rng.random()
    if r < 0.05:
        return f"  {val.lower()} "
    if r < 0.10:
        return f"{val.upper()} "
    if r < 0.14:
        return f" {val}  "
    return val


def generate_erp_dataset(
    output_csv: Path,
    num_rows: int = 30000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Generate a synthetic B2B industrial ERP order-line dataset with 3 injected CDD anomalies."""
    rng = random.Random(seed)
    output_csv.parent.mkdir(parents=True, exist_ok=True)

    # Build 180 realistic B2B customers
    num_customers = 180
    customers: List[Dict[str, Any]] = []
    for i in range(1, num_customers + 1):
        prefix = _NAME_PREFIXES[(i * 7) % len(_NAME_PREFIXES)]
        suffix = _NAME_SUFFIXES[(i * 11) % len(_NAME_SUFFIXES)]
        cid = f"CUST-{i:04d}"
        cname = f"{prefix} {suffix} #{i}" if i > 10 else f"{prefix} Key Group {i}"
        country = _weighted_choice(rng, _COUNTRIES)
        segment = _weighted_choice(rng, _SEGMENTS)

        # Ensure Top 10 key accounts are spread clearly and drive ~37-42% of total revenue
        if i <= 10:
            tier = "Strategic Key Account"
            weight = 9.5 - (i * 0.32)
            cohort_year = 2024
            if i in (1, 2, 3):
                segment = "Enterprise Automotive"
        elif i <= 45:
            tier = "Mid-Market"
            weight = 1.9
            cohort_year = 2024 if rng.random() < 0.85 else 2025
        else:
            tier = "SMB"
            weight = 0.72
            r_c = rng.random()
            cohort_year = 2024 if r_c < 0.78 else (2025 if r_c < 0.93 else 2026)

        customers.append(
            {
                "customer_id": cid,
                "customer_name": cname,
                "segment": segment,
                "country": country,
                "account_tier": tier,
                "cohort_year": cohort_year,
                "weight": weight,
            }
        )

    # Anomaly 3: Inject elevated customer churn in Finland (non-key accounts)
    finland_non_key = [
        c for c in customers if c["country"] == "Finland" and c["account_tier"] != "Strategic Key Account"
    ]
    rng.shuffle(finland_non_key)
    churned_after_2024: Set[str] = {c["customer_id"] for c in finland_non_key[: int(len(finland_non_key) * 0.44)]}
    churned_after_2025: Set[str] = {
        c["customer_id"]
        for c in finland_non_key[int(len(finland_non_key) * 0.44) : int(len(finland_non_key) * 0.72)]
    }

    # Slight baseline churn (~7-8%) in other countries so cohorts look realistic
    other_non_key = [
        c for c in customers if c["country"] != "Finland" and c["account_tier"] != "Strategic Key Account"
    ]
    rng.shuffle(other_non_key)
    churned_after_2024.update(c["customer_id"] for c in other_non_key[: int(len(other_non_key) * 0.08)])
    churned_after_2025.update(
        c["customer_id"]
        for c in other_non_key[int(len(other_non_key) * 0.08) : int(len(other_non_key) * 0.15)]
    )

    def active_customers_for_year(yr: int) -> Tuple[List[Dict[str, Any]], List[float]]:
        pool: List[Dict[str, Any]] = []
        weights: List[float] = []
        for c in customers:
            if yr < c["cohort_year"]:
                continue
            if yr >= 2025 and c["customer_id"] in churned_after_2024:
                continue
            if yr >= 2026 and c["customer_id"] in churned_after_2025:
                continue
            pool.append(c)
            weights.append(float(c["weight"]))
        return pool, weights

    year_pools = {yr: active_customers_for_year(yr) for yr in (2024, 2025, 2026)}

    # Anomaly 2: Strong recurring SaaS & Calibration growth across 2024 -> 2025 -> 2026
    product_weights_by_year = {
        2024: [1.0, 1.0, 1.1, 0.9, 1.3, 1.2, 1.1, 1.0, 0.65, 0.55, 0.60, 0.50],
        2025: [0.95, 0.95, 1.05, 0.9, 1.25, 1.15, 1.1, 1.0, 1.10, 0.95, 1.05, 0.85],
        2026: [0.90, 0.92, 1.0, 0.85, 1.20, 1.10, 1.05, 0.95, 1.75, 1.55, 1.65, 1.35],
    }

    # Slight overall row growth by year
    rows_2024 = int(num_rows * 0.30)
    rows_2025 = int(num_rows * 0.33)
    rows_2026 = num_rows - rows_2024 - rows_2025
    year_targets = [(2024, rows_2024), (2025, rows_2025), (2026, rows_2026)]

    total_net_rev = 0.0
    total_gp = 0.0
    line_idx = 0
    order_idx = 0

    with output_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(RAW_CSV_COLUMNS)

        for yr, target_count in year_targets:
            c_pool, c_weights = year_pools[yr]
            p_weights = product_weights_by_year[yr]
            start_d = date(yr, 1, 1)
            days_in_yr = 366 if yr == 2024 else 365

            for _ in range(target_count):
                line_idx += 1
                if line_idx == 1 or rng.random() < 0.42:
                    order_idx += 1
                order_id = f"ORD-{yr}-{order_idx:06d}"

                # Mild Q4 seasonality
                day_offset = rng.randrange(days_in_yr)
                if rng.random() < 0.14:
                    day_offset = rng.randrange(int(days_in_yr * 0.72), days_in_yr)
                ord_date = (start_d + timedelta(days=day_offset)).isoformat()

                cust = rng.choices(c_pool, weights=c_weights, k=1)[0]
                prod = rng.choices(_PRODUCTS, weights=p_weights, k=1)[0]

                # Quantities scale by tier so Top 10 represent strategic revenue share
                if cust["account_tier"] == "Strategic Key Account":
                    qty = rng.randint(5, 16) if prod["family"] != "Hardware Systems" else rng.randint(2, 6)
                elif cust["account_tier"] == "Mid-Market":
                    qty = rng.randint(2, 7) if prod["family"] != "Hardware Systems" else rng.randint(1, 3)
                else:
                    qty = rng.randint(1, 4) if prod["family"] != "Hardware Systems" else 1

                # Anomaly 1: Aggressive discounting erodes Enterprise Automotive margin (2024 -> 2026)
                if cust["segment"] == "Enterprise Automotive":
                    disc_base = {2024: 7.5, 2025: 13.5, 2026: 20.5}[yr]
                    if cust["account_tier"] == "Strategic Key Account":
                        disc_base += {2024: 1.5, 2025: 2.5, 2026: 3.5}[yr]
                elif cust["segment"] == "Industrial Manufacturing":
                    disc_base = 8.0
                elif cust["segment"] == "Energy & Infrastructure":
                    disc_base = 6.5
                else:  # Precision MedTech
                    disc_base = 4.5

                # Recurring SaaS holds tighter pricing discipline outside Enterprise Auto
                if prod["is_recurring"] == 1 and cust["segment"] != "Enterprise Automotive":
                    disc_base -= 1.8

                discount_pct = round(max(0.0, min(35.0, rng.gauss(disc_base, 2.2))), 2)
                list_price = float(prod["price"])
                unit_cost = float(prod["cost"])

                gross_rev = round(qty * list_price, 2)
                disc_amt = round(gross_rev * (discount_pct / 100.0), 2)
                net_rev = round(gross_rev - disc_amt, 2)
                cogs = round(qty * unit_cost, 2)
                gp = round(net_rev - cogs, 2)

                total_net_rev += net_rev
                total_gp += gp

                writer.writerow(
                    [
                        f"LN-{line_idx:06d}",
                        order_id,
                        ord_date,
                        cust["customer_id"],
                        cust["customer_name"],
                        _maybe_dirty(rng, cust["segment"]),
                        _maybe_dirty(rng, cust["country"]),
                        cust["account_tier"],
                        cust["cohort_year"],
                        prod["id"],
                        prod["name"],
                        prod["family"],
                        prod["rec"],
                        qty,
                        f"{list_price:.2f}",
                        f"{discount_pct:.2f}",
                        f"{gross_rev:.2f}",
                        f"{disc_amt:.2f}",
                        f"{net_rev:.2f}",
                        f"{cogs:.2f}",
                        f"{gp:.2f}",
                    ]
                )

    return {
        "rows_generated": line_idx,
        "customers_total": num_customers,
        "products_total": len(_PRODUCTS),
        "total_net_revenue_eur": round(total_net_rev, 2),
        "total_gross_profit_eur": round(total_gp, 2),
        "output_csv": str(output_csv),
    }


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "data" / "raw_erp_orders.csv"
    stats = generate_erp_dataset(out, num_rows=30000)
    print(f"Generated {stats['rows_generated']:,} ERP order lines -> {stats['output_csv']}")
    print(f"Total Net Revenue: {stats['total_net_revenue_eur']:,.2f} EUR")
    print(f"Total Gross Profit: {stats['total_gross_profit_eur']:,.2f} EUR")
