-- Generic integrity check templates rendered by gcp/load/bq_loader.py `validate`.
-- Every check returns one row with INT64 `failures` (0 = pass; NULL = compared in Python)
-- and `observed` (row count, NULL when not applicable).

-- @check row_count
SELECT CAST(NULL AS INT64) AS failures, COUNT(*) AS observed FROM `${project}.${dataset}.${table}`

-- @check primary_key
-- Duplicate keys plus rows whose key contains NULL (Fabric assert_primary_key semantics).
SELECT
  COUNT(*) - COUNT(DISTINCT TO_JSON_STRING(STRUCT(${key_columns}))) + COUNTIF(${null_predicate})
    AS failures,
  COUNT(*) AS observed
FROM `${project}.${dataset}.${table}`

-- @check foreign_key
-- Orphan child rows: non-null child key with no matching parent key.
SELECT COUNT(*) AS failures, CAST(NULL AS INT64) AS observed
FROM `${project}.${child_dataset}.${child}` AS child
LEFT JOIN (SELECT DISTINCT ${parent_column} AS parent_key FROM `${project}.${parent_dataset}.${parent}`) AS parent
  ON child.${child_column} = parent.parent_key
WHERE child.${child_column} IS NOT NULL AND parent.parent_key IS NULL

-- @check row_fingerprint
-- Order-independent content fingerprint over the CSV columns: XOR of the first 60 bits of
-- SHA-256(canonical row). Canonical text matches gcp/load/local_expectations.row_fingerprint
-- (NULL -> \N, NUMERIC as shortest decimal, TIMESTAMP as %Y-%m-%dT%H:%M:%S UTC, CHR(31) separator).
SELECT
  CAST(NULL AS INT64) AS failures,
  BIT_XOR(CAST(CONCAT('0x', SUBSTR(TO_HEX(SHA256(ARRAY_TO_STRING([${canonical_columns}], CHR(31)))), 1, 15)) AS INT64))
    AS observed
FROM `${project}.${dataset}.${table}`
