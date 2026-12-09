{#- Write-destination and location readiness for the mapped warehouse kind; no page compares kind names itself.
    Requires: #kind, #location, #write_project, #write_dataset, #write_database, #write_schema
    Provides: writeDestReady, catalogLocationReady
    Used by: index.html, funnel.html, retention.html
-#}
// Which fields a write destination and a catalog job need are the warehouse's
// own identity fields, not a capability, so the kind picks them here, once.
function writeDestReady() {
  const kind = document.getElementById("kind").value || "bigquery";
  if (kind === "snowflake") {
    return !!(
      document.getElementById("write_database").value.trim() &&
      document.getElementById("write_schema").value.trim()
    );
  }
  return !!(
    document.getElementById("write_project").value.trim() &&
    document.getElementById("write_dataset").value.trim()
  );
}
// BigQuery jobs need the dataset's location; Snowflake has none to wait for.
function catalogLocationReady() {
  const kind = document.getElementById("kind").value || "bigquery";
  return kind === "snowflake" || !!document.getElementById("location").value;
}
