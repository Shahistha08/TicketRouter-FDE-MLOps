
import os
import json
import requests
import pandas as pd

from datetime import datetime, timezone
from evidently import Report
from evidently.presets import DataDriftPreset


API_URL = os.getenv(
    "TICKETROUTER_API_URL",
    "https://ticketrouter-api.onrender.com/api/tickets"
)

REFERENCE_PATH = "reference_monitoring.csv"
REPORT_DIR = "reports"


def build_monitoring_features(
    df,
    text_column=None,
    queue_column="queue"
):
    """Create privacy-safe monitoring features."""

    if text_column:
        text = df[text_column].fillna("").astype(str)
    else:
        text = (
            df["subject"].fillna("").astype(str)
            + " "
            + df["description"].fillna("").astype(str)
        )

    return pd.DataFrame({
        "text_length": text.str.len().astype("float64"),
        "word_count": text.str.split().str.len().astype("float64"),
        "queue": df[queue_column].fillna("Unknown").astype(str)
    })


def save_no_data_report(reference):
    """Generate reports when no production tickets are available."""

    os.makedirs(REPORT_DIR, exist_ok=True)

    output = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "NO DATA",
        "message": (
            "No production tickets are currently available. "
            "Evidently drift analysis was skipped."
        ),
        "reference_records": len(reference),
        "current_records": 0,
        "total_columns": 0,
        "drifted_columns": 0,
        "drift_share": None,
        "features": []
    }

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    json_path = f"{REPORT_DIR}/monitoring_status_{timestamp}.json"
    html_path = f"{REPORT_DIR}/drift_report_{timestamp}.html"

    with open(json_path, "w") as f:
        json.dump(output, f, indent=2)

    html_content = f"""
    <html>
    <head>
        <title>TicketRouter Monitoring Report</title>
    </head>
    <body>
        <h1>TicketRouter Monitoring Report</h1>
        <h2>Status: NO DATA</h2>
        <p>{output["message"]}</p>
        <p>Reference records: {len(reference)}</p>
        <p>Current production records: 0</p>
        <p>Drift analysis was not performed.</p>
        <p>Generated: {output["timestamp"]}</p>
    </body>
    </html>
    """

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(json.dumps(output, indent=2))
    print(f"\nHTML report: {html_path}")
    print(f"JSON report: {json_path}")

    return output


def fetch_production_tickets():
    response = requests.get(API_URL, timeout=60)
    response.raise_for_status()

    tickets = response.json().get("tickets", [])

    if not tickets:
        return pd.DataFrame(
            columns=["subject", "description", "queue"]
        )

    return pd.DataFrame([
        {
            "subject": ticket.get("subject") or "",
            "description": ticket.get("description") or "",
            "queue": ticket.get("predicted_queue") or "Unknown"
        }
        for ticket in tickets
    ])


def run_monitoring():

    os.makedirs(REPORT_DIR, exist_ok=True)

    # Load the privacy-safe baseline artifact.
    reference = pd.read_csv(REFERENCE_PATH)

    required_columns = {"text_length", "word_count", "queue"}

    if not required_columns.issubset(reference.columns):
        raise ValueError(
            f"Reference dataset missing columns: "
            f"{required_columns - set(reference.columns)}"
        )

    reference["text_length"] = reference["text_length"].astype("float64")
    reference["word_count"] = reference["word_count"].astype("float64")
    reference["queue"] = reference["queue"].astype(str)

    # Fetch current production tickets.
    production_raw = fetch_production_tickets()

    # Handle an empty production dataset safely.
    if production_raw.empty:
        return save_no_data_report(reference)

    # Convert production tickets into monitoring features.
    current = build_monitoring_features(production_raw)

    # Run Evidently data drift analysis.
    report = Report([DataDriftPreset()])

    snapshot = report.run(
        current_data=current,
        reference_data=reference
    )

    report_data = snapshot.dict()

    dataset_metric = next(
        m for m in report_data["metrics"]
        if m["metric_name"].startswith("DriftedColumnsCount")
    )

    drifted_count = int(dataset_metric["value"]["count"])
    drift_share = float(dataset_metric["value"]["share"])

    features = []

    for metric in report_data["metrics"]:
        if metric["metric_name"].startswith("ValueDrift"):
            score = float(metric["value"])
            threshold = float(metric["config"]["threshold"])

            features.append({
                "feature": metric["config"]["column"],
                "method": metric["config"]["method"],
                "threshold": threshold,
                "drift_score": score,
                "drift_detected": bool(score > threshold)
            })

    status = "DRIFT DETECTED" if drift_share >= 0.5 else "NORMAL"

    output = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "reference_records": len(reference),
        "current_records": len(current),
        "total_columns": len(features),
        "drifted_columns": drifted_count,
        "drift_share": drift_share,
        "features": features
    }

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    json_path = f"{REPORT_DIR}/monitoring_status_{timestamp}.json"
    html_path = f"{REPORT_DIR}/drift_report_{timestamp}.html"

    with open(json_path, "w") as f:
        json.dump(output, f, indent=2)

    snapshot.save_html(html_path)

    print(json.dumps(output, indent=2))
    print(f"\nHTML report: {html_path}")
    print(f"JSON report: {json_path}")

    return output


if __name__ == "__main__":
    run_monitoring()
