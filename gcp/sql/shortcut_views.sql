-- The seven Fabric HotelGuestServices OneLake shortcuts (fabric/topology.json), realised as
-- BigQuery views in the guest-services dataset over the operations dataset, exactly like the
-- ops_* views in databricks/deploy.py. Rendered once per table in bq_specs.SHORTCUTS.
-- @view ops_table
CREATE OR REPLACE VIEW `${project}.${gs}.ops_${table}`
OPTIONS (
  description = ${description},
  labels = [("app", "hotel-agent"), ("kind", "shortcut")]
)
AS SELECT * FROM `${project}.${ops}.${table}`
