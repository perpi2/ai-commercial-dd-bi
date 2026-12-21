# Power BI DAX Measures Cheat Sheet (`ai-commercial-dd-bi`)

> **Important setup step (Swedish Power BI Desktop):**  
> Go to **Modellvyn** (Model view) and connect:
> - `dim_date[date_key]` → `fact_sales[date_key]` (`1:*`, Single)
> - `dim_customer[customer_id]` → `fact_sales[customer_id]` (`1:*`, Single)
> - `dim_product[product_id]` → `fact_sales[product_id]` (`1:*`, Single)  
> Then right-click `dim_date` → **Markera som datumtabell** (*Mark as date table*) → pick `full_date`.

Create a blank measure table (`Ange data` → name it `_Measures`) and paste these DAX formulas using **Nytt mätvärde** (*New measure*):

## Core Financials
```dax
Net Revenue =
SUM ( fact_sales[net_revenue_eur] )
```

```dax
Gross Revenue =
SUM ( fact_sales[gross_revenue_eur] )
```

```dax
Gross Profit =
SUM ( fact_sales[gross_profit_eur] )
```

```dax
Gross Margin % =
DIVIDE ( [Gross Profit], [Net Revenue], 0 )
```

```dax
Discount Rate % =
DIVIDE ( SUM ( fact_sales[discount_amount_eur] ), [Gross Revenue], 0 )
```

## Growth & Margin Bridge (Time Intelligence)
```dax
Revenue PY =
CALCULATE ( [Net Revenue], SAMEPERIODLASTYEAR ( dim_date[full_date] ) )
```

```dax
Revenue YoY % =
DIVIDE ( [Net Revenue] - [Revenue PY], [Revenue PY] )
```

```dax
Gross Margin PY % =
CALCULATE ( [Gross Margin %], SAMEPERIODLASTYEAR ( dim_date[full_date] ) )
```

```dax
Gross Margin YoY (bps) =
( [Gross Margin %] - [Gross Margin PY %] ) * 10000
```

## Revenue Quality & Concentration
```dax
Recurring Revenue Share % =
DIVIDE (
    CALCULATE ( [Net Revenue], dim_product[is_recurring] = 1 ),
    [Net Revenue],
    0
)
```

```dax
Top 10 Customer Share % =
VAR RankedCustomers =
    ADDCOLUMNS (
        ALLSELECTED ( dim_customer[customer_id] ),
        "@Rev", [Net Revenue]
    )
VAR Top10 =
    TOPN ( 10, RankedCustomers, [@Rev], DESC )
RETURN
    DIVIDE ( SUMX ( Top10, [@Rev] ), [Net Revenue], 0 )
```

## Dynamic Executive Action Title (Card Visual)
```dax
Executive CDD Headline =
VAR RevM = FORMAT ( DIVIDE ( [Net Revenue], 1000000 ), "0.0" )
VAR YoY = FORMAT ( [Revenue YoY %], "+0.0%;-0.0%;0.0%" )
VAR GM = FORMAT ( [Gross Margin %], "0.0%" )
VAR Rec = FORMAT ( [Recurring Revenue Share %], "0.0%" )
RETURN
    "EUR " & RevM & "M Net Revenue (" & YoY & " YoY)  |  "
        & GM & " Gross Margin  |  " & Rec & " Recurring Mix"
```
