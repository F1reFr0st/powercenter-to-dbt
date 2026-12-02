# Conversion report

- Models: 16
- Errors: 0
- Warnings: 31
- Info: 83

## stg_customers

Mapping: `m_FL_JS_STAGING_FULL`

Transformations converted:

- SQ_RAW_CUSTOMERS (Source Qualifier)

No issues.

## stg_locations

Mapping: `m_FL_JS_STAGING_FULL`

Transformations converted:

- SQ_RAW_STORES (Source Qualifier)
- EXP_LOCATIONS (Expression)
- SRT_LOC_BEFORE (Sorter)
- RTR_REGION (Router)
- SRT_APAC (Sorter)
- EXP_APAC_RENAME_TRANS (Expression)
- SRT_EMEA (Sorter)
- EXP_EMEA_RENAME_TRANS (Expression)
- SRT_AMER (Sorter)
- EXP_AMER_RENAME_TRANS (Expression)
- UN_REGIONS (Union)
- SRT_LOC_AFTER (Sorter)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| warning | PORT_DEFAULT_IGNORED | EXP_LOCATIONS | TAX_RATE | default value "ERROR('Transformation Error')" of the input port is not applied to NULLs |

## stg_orders

Mapping: `m_FL_JS_STAGING_FULL`

Transformations converted:

- SQ_RAW_ORDERS (Source Qualifier)
- EXP_ORDERS (Expression)
- SRT_ORDERS (Sorter)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| warning | PORT_SCALE_NARROWING | EXP_ORDERS | ORDER_TOTAL_CENTS | decimal scale 0 is computed from ORDER_TOTAL_IN (decimal, scale 2); rounding at this port is not emulated (only the target cast rounds) |
| warning | TWO_DIGIT_YEAR | EXP_ORDERS | ORDERED_AT_DAY | TO_CHAR: two-digit year in 'DD-MM-YY'; century rules differ |
| warning | TWO_DIGIT_YEAR | EXP_ORDERS | ORDERED_AT_DAY | TO_DATE: two-digit year in 'DD-MM-YY'; century rules differ |
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| warning | CROSSED_CONNECTORS | STG_ORDERS | ORDER_TOTAL | connectors from SRT_ORDERS form a cycle of names: ORDER_TOTAL -> ORDER_TOTAL_CENTS -> ORDER_TOTAL (each port feeds the next column). They look swapped. Translated literally. |
| warning | CROSSED_CONNECTORS | STG_ORDERS | SUBTOTAL | connectors from SRT_ORDERS form a cycle of names: SUBTOTAL -> SUBTOTAL_CENTS -> SUBTOTAL (each port feeds the next column). They look swapped. Translated literally. |
| warning | CROSSED_CONNECTORS | STG_ORDERS | TAX_PAID | connectors from SRT_ORDERS form a cycle of names: TAX_PAID -> TAX_PAID_CENTS -> TAX_PAID (each port feeds the next column). They look swapped. Translated literally. |

## stg_order_items

Mapping: `m_FL_JS_STAGING_FULL`

Transformations converted:

- SQ_RAW_ITEMS (Source Qualifier)
- EXP_ORDER_ITEMS (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| warning | PORT_DEFAULT_IGNORED | EXP_ORDER_ITEMS | ORDER_ID | default value "ERROR('Transformation Error')" of the input port is not applied to NULLs |

## stg_products

Mapping: `m_FL_JS_STAGING_FULL`

Transformations converted:

- SQ_RAW_PRODUCTS (Source Qualifier)
- EXP_PRODUCTS (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| warning | CROSSED_CONNECTORS | STG_PRODUCTS | PRODUCT_PRICE | connectors from EXP_PRODUCTS form a cycle of names: PRODUCT_PRICE -> PRODUCT_PRICE_CENTS -> PRODUCT_PRICE (each port feeds the next column). They look swapped. Translated literally. |
| info | PORT_SCALE_NARROWING | STG_PRODUCTS | PRODUCT_PRICE | decimal scale 2 receives EXP_PRODUCTS.PRODUCT_PRICE_CENTS (double, scale 0); the target cast rounds it |

## stg_supplies

Mapping: `m_FL_JS_STAGING_FULL`

Transformations converted:

- SQ_RAW_SUPPLIES (Source Qualifier)
- SQ_RAW_PRODUCTS1 (Source Qualifier)
- JNR_SUPPLIES_PRODUCTS (Joiner)
- EXP_SUPPLIES (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| info | PORT_SCALE_NARROWING | STG_SUPPLIES | SUPPLY_COST_CENTS | decimal scale 2 receives EXP_SUPPLIES.SUPPLY_COST_CENTS (double, scale 0); the target cast rounds it |
| info | PORT_SCALE_NARROWING | STG_SUPPLIES | SUPPLY_COST | decimal scale 2 receives EXP_SUPPLIES.SUPPLY_COST (double, scale 0); the target cast rounds it |

## customer_360

Mapping: `m_FL_JS_MARTS_ENRICHED`

Transformations converted:

- SQ_STG_ORDER_ITEMS (Source Qualifier)
- SQ_STG_ORDERS (Source Qualifier)
- JNR_ITEMS_ORDERS (Joiner)
- SQ_STG_PRODUCTS (Source Qualifier)
- JNR_ADD_PRODUCTS (Joiner)
- SQ_STG_CUSTOMERS (Source Qualifier)
- JNR_ADD_CUSTOMERS (Joiner)
- SQ_STG_LOCATIONS (Source Qualifier)
- JNR_ADD_LOCATIONS (Joiner)
- SQ_STG_SUPPLIES (Source Qualifier)
- SRT_SUPPLIES (Sorter)
- AGG_SUPPLIES_BY_PRODUCT (Aggregator)
- JNR_ADD_SUPPLIES (Joiner)
- EXP_ITEM_CALCULATIONS (Expression)
- SRT_ORDER_ID (Sorter)
- AGG_ITEMS_BY_ORDER (Aggregator)
- SQ_STG_ORDERS1 (Source Qualifier)
- JNR_ORDERS_ITEMS_AGG (Joiner)
- EXP_ORDER_FINANCIALS (Expression)
- SRT_FOR_CUSTOMER_SEQ (Sorter)
- EXP_CUSTOMER_ORDER_NUM (Expression)
- SRT_BEFORE_ROUTER (Sorter)
- RTR_ORDER_VALUE_BAND (Router)
- EXP_HIGH_BAND (Expression)
- EXP_STD_BAND (Expression)
- UN_ORDER_BANDS (Union)
- AGGTRANS (Aggregator)
- SQ_STG_CUSTOMERS1 (Source Qualifier)
- JNR_CUSTOMERS (Joiner)
- EXP_CUSTOMER_METRICS (Expression)
- EXP_RECENCY1 (Expression)
- EXP_RECENCY2 (Expression)
- EXP_RFM_SCORES (Expression)
- EXP_RFM_SEGMENT (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | OUTER_JOIN_DIRECTION | JNR_ADD_CUSTOMERS |  | left join: all rows of sq_stg_customers (detail) are kept; rows of jnr_add_products (master) without a match are dropped |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_LOCATIONS |  | left join: all rows of sq_stg_locations (detail) are kept; rows of jnr_add_customers (master) without a match are dropped |
| info | SORTER_CASE_INSENSITIVE | SRT_SUPPLIES |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_SUPPLIES |  | left join: all rows of agg_supplies_by_product (detail) are kept; rows of jnr_add_locations (master) without a match are dropped |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TAX_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TOTAL_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| info | SORTER_CASE_INSENSITIVE | SRT_ORDER_ID |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ORDERS_ITEMS_AGG |  | left join: all rows of agg_items_by_order (detail) are kept; rows of sq_stg_orders1 (master) without a match are dropped |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | EFFECTIVE_TAX_RATE | decimal scale 4 is computed from SUBTOTAL (double, scale 0), TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | DRINK_ITEM_LINES | decimal scale 0 is computed from v_DRINK_ITEM_LINES_CL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | DRINK_SHARE_OF_LINES | decimal scale 4 is computed from v_DRINK_ITEM_LINES_CL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | SORTER_CASE_INSENSITIVE | SRT_FOR_CUSTOMER_SEQ |  | 'Case Sensitive = NO' is not emulated |
| warning | VAR_ASSIGNED_BEFORE_READ | EXP_CUSTOMER_ORDER_NUM | v_ORDER_SEQUENCE | v_PREV_CUSTOMER_ID is assigned before v_ORDER_SEQUENCE reads it, so it holds the current row's value, not the previous row's; comparing it with CUSTOMER_ID is always true or NULL. Translated literally. |
| info | ORDERING_TIES | EXP_CUSTOMER_ORDER_NUM |  | state between rows follows the upstream Sorter keys; if they are not unique, the order among ties is arbitrary in PowerCenter and in SQL, and the window functions may break ties differently from each other |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_SUBTOTAL2 | decimal scale 2 receives EXP_HIGH_BAND.ORDER_SUBTOTAL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_TAX_PAID2 | decimal scale 2 receives EXP_HIGH_BAND.ORDER_TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_SUBTOTAL3 | decimal scale 2 receives EXP_STD_BAND.ORDER_SUBTOTAL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_TAX_PAID3 | decimal scale 2 receives EXP_STD_BAND.ORDER_TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | OUTER_JOIN_DIRECTION | JNR_CUSTOMERS |  | left join: all rows of aggtrans (detail) are kept; rows of sq_stg_customers1 (master) without a match are dropped |
| info | DATE_DIFF_SEMANTICS | EXP_RECENCY1 | v_RECENCY_DAYS | DATE_DIFF returns a fractional number in PowerCenter; the SQL counts whole unit boundaries |
| info | DATE_DIFF_SEMANTICS | EXP_RECENCY2 | v_RECENCY_FINAL | DATE_DIFF returns a fractional number in PowerCenter; the SQL counts whole unit boundaries |
| warning | CROSSED_CONNECTORS | CUSTOMER_360 | LIFETIME_SPEND | connectors from EXP_RFM_SEGMENT form a cycle of names: LIFETIME_SPEND -> LIFETIME_SPEND_PRETAX -> LIFETIME_TAX_PAID -> LIFETIME_SPEND (each port feeds the next column). They look swapped. Translated literally. |

## order_financials

Mapping: `m_FL_JS_MARTS_ENRICHED`

Transformations converted:

- SQ_STG_ORDER_ITEMS (Source Qualifier)
- SQ_STG_ORDERS (Source Qualifier)
- JNR_ITEMS_ORDERS (Joiner)
- SQ_STG_PRODUCTS (Source Qualifier)
- JNR_ADD_PRODUCTS (Joiner)
- SQ_STG_CUSTOMERS (Source Qualifier)
- JNR_ADD_CUSTOMERS (Joiner)
- SQ_STG_LOCATIONS (Source Qualifier)
- JNR_ADD_LOCATIONS (Joiner)
- SQ_STG_SUPPLIES (Source Qualifier)
- SRT_SUPPLIES (Sorter)
- AGG_SUPPLIES_BY_PRODUCT (Aggregator)
- JNR_ADD_SUPPLIES (Joiner)
- EXP_ITEM_CALCULATIONS (Expression)
- SRT_ORDER_ID (Sorter)
- AGG_ITEMS_BY_ORDER (Aggregator)
- SQ_STG_ORDERS1 (Source Qualifier)
- JNR_ORDERS_ITEMS_AGG (Joiner)
- EXP_ORDER_FINANCIALS (Expression)
- SRT_FOR_CUSTOMER_SEQ (Sorter)
- EXP_CUSTOMER_ORDER_NUM (Expression)
- SRT_BEFORE_ROUTER (Sorter)
- RTR_ORDER_VALUE_BAND (Router)
- EXP_HIGH_BAND (Expression)
- EXP_STD_BAND (Expression)
- UN_ORDER_BANDS (Union)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | OUTER_JOIN_DIRECTION | JNR_ADD_CUSTOMERS |  | left join: all rows of sq_stg_customers (detail) are kept; rows of jnr_add_products (master) without a match are dropped |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_LOCATIONS |  | left join: all rows of sq_stg_locations (detail) are kept; rows of jnr_add_customers (master) without a match are dropped |
| info | SORTER_CASE_INSENSITIVE | SRT_SUPPLIES |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_SUPPLIES |  | left join: all rows of agg_supplies_by_product (detail) are kept; rows of jnr_add_locations (master) without a match are dropped |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TAX_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TOTAL_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| info | SORTER_CASE_INSENSITIVE | SRT_ORDER_ID |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ORDERS_ITEMS_AGG |  | left join: all rows of agg_items_by_order (detail) are kept; rows of sq_stg_orders1 (master) without a match are dropped |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | EFFECTIVE_TAX_RATE | decimal scale 4 is computed from SUBTOTAL (double, scale 0), TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | DRINK_ITEM_LINES | decimal scale 0 is computed from v_DRINK_ITEM_LINES_CL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | DRINK_SHARE_OF_LINES | decimal scale 4 is computed from v_DRINK_ITEM_LINES_CL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | SORTER_CASE_INSENSITIVE | SRT_FOR_CUSTOMER_SEQ |  | 'Case Sensitive = NO' is not emulated |
| warning | VAR_ASSIGNED_BEFORE_READ | EXP_CUSTOMER_ORDER_NUM | v_ORDER_SEQUENCE | v_PREV_CUSTOMER_ID is assigned before v_ORDER_SEQUENCE reads it, so it holds the current row's value, not the previous row's; comparing it with CUSTOMER_ID is always true or NULL. Translated literally. |
| info | ORDERING_TIES | EXP_CUSTOMER_ORDER_NUM |  | state between rows follows the upstream Sorter keys; if they are not unique, the order among ties is arbitrary in PowerCenter and in SQL, and the window functions may break ties differently from each other |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_SUBTOTAL2 | decimal scale 2 receives EXP_HIGH_BAND.ORDER_SUBTOTAL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_TAX_PAID2 | decimal scale 2 receives EXP_HIGH_BAND.ORDER_TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_SUBTOTAL3 | decimal scale 2 receives EXP_STD_BAND.ORDER_SUBTOTAL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_TAX_PAID3 | decimal scale 2 receives EXP_STD_BAND.ORDER_TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |

## order_item_enriched

Mapping: `m_FL_JS_MARTS_ENRICHED`

Transformations converted:

- SQ_STG_ORDER_ITEMS (Source Qualifier)
- SQ_STG_ORDERS (Source Qualifier)
- JNR_ITEMS_ORDERS (Joiner)
- SQ_STG_PRODUCTS (Source Qualifier)
- JNR_ADD_PRODUCTS (Joiner)
- SQ_STG_CUSTOMERS (Source Qualifier)
- JNR_ADD_CUSTOMERS (Joiner)
- SQ_STG_LOCATIONS (Source Qualifier)
- JNR_ADD_LOCATIONS (Joiner)
- SQ_STG_SUPPLIES (Source Qualifier)
- SRT_SUPPLIES (Sorter)
- AGG_SUPPLIES_BY_PRODUCT (Aggregator)
- JNR_ADD_SUPPLIES (Joiner)
- EXP_ITEM_CALCULATIONS (Expression)
- SRT_ORDER_ID (Sorter)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | OUTER_JOIN_DIRECTION | JNR_ADD_CUSTOMERS |  | left join: all rows of sq_stg_customers (detail) are kept; rows of jnr_add_products (master) without a match are dropped |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_LOCATIONS |  | left join: all rows of sq_stg_locations (detail) are kept; rows of jnr_add_customers (master) without a match are dropped |
| info | SORTER_CASE_INSENSITIVE | SRT_SUPPLIES |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_SUPPLIES |  | left join: all rows of agg_supplies_by_product (detail) are kept; rows of jnr_add_locations (master) without a match are dropped |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TAX_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TOTAL_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| info | SORTER_CASE_INSENSITIVE | SRT_ORDER_ID |  | 'Case Sensitive = NO' is not emulated |

## product_daily_performance

Mapping: `m_FL_JS_MARTS_ENRICHED`

Transformations converted:

- SQ_STG_ORDER_ITEMS (Source Qualifier)
- SQ_STG_ORDERS (Source Qualifier)
- JNR_ITEMS_ORDERS (Joiner)
- SQ_STG_PRODUCTS (Source Qualifier)
- JNR_ADD_PRODUCTS (Joiner)
- SQ_STG_CUSTOMERS (Source Qualifier)
- JNR_ADD_CUSTOMERS (Joiner)
- SQ_STG_LOCATIONS (Source Qualifier)
- JNR_ADD_LOCATIONS (Joiner)
- SQ_STG_SUPPLIES (Source Qualifier)
- SRT_SUPPLIES (Sorter)
- AGG_SUPPLIES_BY_PRODUCT (Aggregator)
- JNR_ADD_SUPPLIES (Joiner)
- EXP_ITEM_CALCULATIONS (Expression)
- SRT_ORDER_ID (Sorter)
- SRT_BEFORE_AGG_PDP (Sorter)
- AGG_BY_PRODUCT_DAY (Aggregator)
- EXP_PRODUCT_METRICS (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | OUTER_JOIN_DIRECTION | JNR_ADD_CUSTOMERS |  | left join: all rows of sq_stg_customers (detail) are kept; rows of jnr_add_products (master) without a match are dropped |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_LOCATIONS |  | left join: all rows of sq_stg_locations (detail) are kept; rows of jnr_add_customers (master) without a match are dropped |
| info | SORTER_CASE_INSENSITIVE | SRT_SUPPLIES |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_SUPPLIES |  | left join: all rows of agg_supplies_by_product (detail) are kept; rows of jnr_add_locations (master) without a match are dropped |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TAX_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TOTAL_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| info | SORTER_CASE_INSENSITIVE | SRT_ORDER_ID |  | 'Case Sensitive = NO' is not emulated |
| warning | CROSSED_CONNECTORS | PRODUCT_DAILY_PERFORMANCE | MARGIN_PCT | connectors from EXP_PRODUCT_METRICS form a cycle of names: MARGIN_PCT -> PERISHABLE_SALES_FLAG -> MARGIN_PCT (each port feeds the next column). They look swapped. Translated literally. |
| info | PORT_SCALE_NARROWING | PRODUCT_DAILY_PERFORMANCE | PERISHABLE_SALES_FLAG | decimal scale 0 receives EXP_PRODUCT_METRICS.MARGIN_PCT (decimal, scale 4); the target cast rounds it |

## store_daily_kpis

Mapping: `m_FL_JS_MARTS_ENRICHED`

Transformations converted:

- SQ_STG_ORDER_ITEMS (Source Qualifier)
- SQ_STG_ORDERS (Source Qualifier)
- JNR_ITEMS_ORDERS (Joiner)
- SQ_STG_PRODUCTS (Source Qualifier)
- JNR_ADD_PRODUCTS (Joiner)
- SQ_STG_CUSTOMERS (Source Qualifier)
- JNR_ADD_CUSTOMERS (Joiner)
- SQ_STG_LOCATIONS (Source Qualifier)
- JNR_ADD_LOCATIONS (Joiner)
- SQ_STG_SUPPLIES (Source Qualifier)
- SRT_SUPPLIES (Sorter)
- AGG_SUPPLIES_BY_PRODUCT (Aggregator)
- JNR_ADD_SUPPLIES (Joiner)
- EXP_ITEM_CALCULATIONS (Expression)
- SRT_ORDER_ID (Sorter)
- AGG_ITEMS_BY_ORDER (Aggregator)
- SQ_STG_ORDERS1 (Source Qualifier)
- JNR_ORDERS_ITEMS_AGG (Joiner)
- EXP_ORDER_FINANCIALS (Expression)
- SRT_FOR_CUSTOMER_SEQ (Sorter)
- EXP_CUSTOMER_ORDER_NUM (Expression)
- SRT_BEFORE_ROUTER (Sorter)
- RTR_ORDER_VALUE_BAND (Router)
- EXP_HIGH_BAND (Expression)
- EXP_STD_BAND (Expression)
- UN_ORDER_BANDS (Union)
- SRT_BEFORE_AGG (Sorter)
- SRT_FOR_DISTINCT_CUSTOMER (Sorter)
- EXP_MARK_FIRST_CUSTOMER (Expression)
- AGG_BY_LOCATION_DAY (Aggregator)
- EXP_STORE_KPIS (Expression)
- SQ_STG_LOCATIONS1 (Source Qualifier)
- JNR_ADD_LOCATION_INFO (Joiner)
- FIL_LOCS (Filter)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | OUTER_JOIN_DIRECTION | JNR_ADD_CUSTOMERS |  | left join: all rows of sq_stg_customers (detail) are kept; rows of jnr_add_products (master) without a match are dropped |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_LOCATIONS |  | left join: all rows of sq_stg_locations (detail) are kept; rows of jnr_add_customers (master) without a match are dropped |
| info | SORTER_CASE_INSENSITIVE | SRT_SUPPLIES |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_SUPPLIES |  | left join: all rows of agg_supplies_by_product (detail) are kept; rows of jnr_add_locations (master) without a match are dropped |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TAX_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| warning | PORT_SCALE_NARROWING | EXP_ITEM_CALCULATIONS | ITEM_TOTAL_ESTIMATE | decimal scale 2 is computed from v_TAX_RATE_CL (decimal, scale 4); rounding at this port is not emulated (only the target cast rounds) |
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| info | SORTER_CASE_INSENSITIVE | SRT_ORDER_ID |  | 'Case Sensitive = NO' is not emulated |
| info | OUTER_JOIN_DIRECTION | JNR_ORDERS_ITEMS_AGG |  | left join: all rows of agg_items_by_order (detail) are kept; rows of sq_stg_orders1 (master) without a match are dropped |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | EFFECTIVE_TAX_RATE | decimal scale 4 is computed from SUBTOTAL (double, scale 0), TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | DRINK_ITEM_LINES | decimal scale 0 is computed from v_DRINK_ITEM_LINES_CL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | EXP_ORDER_FINANCIALS | DRINK_SHARE_OF_LINES | decimal scale 4 is computed from v_DRINK_ITEM_LINES_CL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | SORTER_CASE_INSENSITIVE | SRT_FOR_CUSTOMER_SEQ |  | 'Case Sensitive = NO' is not emulated |
| warning | VAR_ASSIGNED_BEFORE_READ | EXP_CUSTOMER_ORDER_NUM | v_ORDER_SEQUENCE | v_PREV_CUSTOMER_ID is assigned before v_ORDER_SEQUENCE reads it, so it holds the current row's value, not the previous row's; comparing it with CUSTOMER_ID is always true or NULL. Translated literally. |
| info | ORDERING_TIES | EXP_CUSTOMER_ORDER_NUM |  | state between rows follows the upstream Sorter keys; if they are not unique, the order among ties is arbitrary in PowerCenter and in SQL, and the window functions may break ties differently from each other |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_SUBTOTAL2 | decimal scale 2 receives EXP_HIGH_BAND.ORDER_SUBTOTAL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_TAX_PAID2 | decimal scale 2 receives EXP_HIGH_BAND.ORDER_TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_SUBTOTAL3 | decimal scale 2 receives EXP_STD_BAND.ORDER_SUBTOTAL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | UN_ORDER_BANDS | ORDER_TAX_PAID3 | decimal scale 2 receives EXP_STD_BAND.ORDER_TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | SORTER_CASE_INSENSITIVE | SRT_FOR_DISTINCT_CUSTOMER |  | 'Case Sensitive = NO' is not emulated |
| warning | VAR_ASSIGNED_BEFORE_READ | EXP_MARK_FIRST_CUSTOMER | v_IS_FIRST_CUSTOMER | v_PREV_LOCATION is assigned before v_IS_FIRST_CUSTOMER reads it, so it holds the current row's value, not the previous row's; comparing it with LOCATION_ID is always true or NULL. Translated literally. |
| warning | VAR_ASSIGNED_BEFORE_READ | EXP_MARK_FIRST_CUSTOMER | v_IS_FIRST_CUSTOMER | v_PREV_DAY is assigned before v_IS_FIRST_CUSTOMER reads it, so it holds the current row's value, not the previous row's; comparing it with ORDERED_AT_DAY is always true or NULL. Translated literally. |
| warning | VAR_ASSIGNED_BEFORE_READ | EXP_MARK_FIRST_CUSTOMER | v_IS_FIRST_CUSTOMER | v_PREV_CUSTOMER is assigned before v_IS_FIRST_CUSTOMER reads it, so it holds the current row's value, not the previous row's; comparing it with CUSTOMER_ID is always true or NULL. Translated literally. |
| warning | PORT_SCALE_NARROWING | AGG_BY_LOCATION_DAY | GROSS_PROFIT_TOTAL | decimal scale 0 is computed from ORDER_GROSS_PROFIT (decimal, scale 2); rounding at this port is not emulated (only the target cast rounds) |
| info | OUTER_JOIN_DIRECTION | JNR_ADD_LOCATION_INFO |  | left join: all rows of sq_stg_locations1 (detail) are kept; rows of exp_store_kpis (master) without a match are dropped |

## customers

Mapping: `m_FL_JS_MARTS_CORE`

Transformations converted:

- SQ_STG_CUSTOMERS (Source Qualifier)
- SQ_STG_ORDERS2 (Source Qualifier)
- AGG_ORDERS_BY_CUSTOMER (Aggregator)
- JNR_CUSTOMERS_ORDERS (Joiner)
- EXP_CUSTOMER_METRICS (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | PORT_SCALE_NARROWING | AGG_ORDERS_BY_CUSTOMER | LIFETIME_SPEND_PRETAX | decimal scale 2 is computed from SUBTOTAL (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | PORT_SCALE_NARROWING | AGG_ORDERS_BY_CUSTOMER | LIFETIME_TAX_PAID | decimal scale 2 is computed from TAX_PAID (double, scale 0); rounding at this port is not emulated (only the target cast rounds) |
| info | OUTER_JOIN_DIRECTION | JNR_CUSTOMERS_ORDERS |  | left join: all rows of agg_orders_by_customer (detail) are kept; rows of sq_stg_customers (master) without a match are dropped |

## orders

Mapping: `m_FL_JS_MARTS_CORE`

Transformations converted:

- SQ_STG_SUPPLIES2 (Source Qualifier)
- AGG_SUPPLIES_BY_PRODUCT2 (Aggregator)
- SQ_STG_ORDER_ITEMS1 (Source Qualifier)
- SQ_STG_PRODUCTS2 (Source Qualifier)
- JNR_ITEMS_PRODUCTS (Joiner)
- JNR_ITEMS_SUPPLIES (Joiner)
- AGG_ITEMS_BY_ORDER (Aggregator)
- SQ_STG_ORDERS1 (Source Qualifier)
- JNR_ORDERS_ITEMS_AGG (Joiner)
- EXP_ORDERS_CALC (Expression)
- SRT_BY_CUSTOMER (Sorter)
- EXP_CUSTOMER_ORDER_NUM (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| warning | PORT_SCALE_NARROWING | AGG_SUPPLIES_BY_PRODUCT2 | SUPPLY_COST_PER_PRODUCT | decimal scale 0 is computed from SUPPLY_COST (decimal, scale 2); rounding at this port is not emulated (only the target cast rounds) |
| info | OUTER_JOIN_DIRECTION | JNR_ITEMS_SUPPLIES |  | left join: all rows of agg_supplies_by_product2 (detail) are kept; rows of jnr_items_products (master) without a match are dropped |
| warning | PORT_SCALE_NARROWING | AGG_ITEMS_BY_ORDER | ORDER_ITEMS_SUBTOTAL | decimal scale 0 is computed from PRODUCT_PRICE (decimal, scale 2); rounding at this port is not emulated (only the target cast rounds) |
| info | OUTER_JOIN_DIRECTION | JNR_ORDERS_ITEMS_AGG |  | left join: all rows of agg_items_by_order (detail) are kept; rows of sq_stg_orders1 (master) without a match are dropped |
| info | DIVISION_BY_ZERO |  |  | PowerCenter raises a row error on division by zero; the SQL does not (NULL or infinity, depending on the database settings) |
| info | SORTER_CASE_INSENSITIVE | SRT_BY_CUSTOMER |  | 'Case Sensitive = NO' is not emulated |
| warning | VAR_ASSIGNED_BEFORE_READ | EXP_CUSTOMER_ORDER_NUM | v_ORDER_SEQUENCE | v_PREV_CUSTOMER_ID is assigned before v_ORDER_SEQUENCE reads it, so it holds the current row's value, not the previous row's; comparing it with CUSTOMER_ID is always true or NULL. Translated literally. |
| info | ORDERING_TIES | EXP_CUSTOMER_ORDER_NUM |  | state between rows follows the upstream Sorter keys; if they are not unique, the order among ties is arbitrary in PowerCenter and in SQL, and the window functions may break ties differently from each other |
| info | PORT_SCALE_NARROWING | ORDERS | SUBTOTAL | decimal scale 2 receives EXP_CUSTOMER_ORDER_NUM.SUBTOTAL (double, scale 0); the target cast rounds it |
| info | PORT_SCALE_NARROWING | ORDERS | TAX_PAID | decimal scale 2 receives EXP_CUSTOMER_ORDER_NUM.TAX_PAID (double, scale 0); the target cast rounds it |

## order_items

Mapping: `m_FL_JS_MARTS_CORE`

Transformations converted:

- SQ_STG_ORDER_ITEMS (Source Qualifier)
- SQ_STG_ORDERS (Source Qualifier)
- JNR_ORDER_ITEMS_ORDERS (Joiner)
- SQ_STG_PRODUCTS1 (Source Qualifier)
- JNR_ADD_PRODUCTS (Joiner)
- SQ_STG_SUPPLIES1 (Source Qualifier)
- SRT_SUPPLIES (Sorter)
- AGG_SUPPLIES_BY_PRODUCT (Aggregator)
- JNR_ADD_SUPPLY_COST (Joiner)
- EXP_ORDER_ITEMS_CALC (Expression)

| Level | Code | Transformation | Port | Message |
|---|---|---|---|---|
| info | OUTER_JOIN_DIRECTION | JNR_ADD_SUPPLY_COST |  | left join: all rows of agg_supplies_by_product (detail) are kept; rows of jnr_add_products (master) without a match are dropped |

## products

Mapping: `m_FL_JS_MARTS_CORE`

Transformations converted:

- SQ_STG_PRODUCTS (Source Qualifier)

No issues.

## supplies

Mapping: `m_FL_JS_MARTS_CORE`

Transformations converted:

- SQ_STG_SUPPLIES (Source Qualifier)

No issues.
