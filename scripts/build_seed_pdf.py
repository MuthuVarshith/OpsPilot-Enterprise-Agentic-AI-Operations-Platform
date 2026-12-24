"""Writes the one seed document that is a PDF, so that PDF ingestion is part of the demo. Needs the dev dependencies."""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

TARGET = Path(__file__).resolve().parents[1] / "backend/seed/knowledge/runbook__deployment-rollback.pdf"

PAGES = [
    [
        (
            "1. When to roll back",
            [
                "Roll back when a problem started shortly after a deployment and the previous version did not have it. "
                "Do not wait for a full explanation. A rollback is reversible and the faulty version can be studied afterwards.",
                "Compare the time of the deployment with the time of the first error. Some faults, such as connection or memory "
                "leaks, need several minutes of traffic before they show.",
            ],
        )
    ],
    [
        (
            "2. Before you roll back",
            [
                "Check that the release contains no database migration that the previous version cannot read. If it does, "
                "talk to the owning team first.",
                "Check that no other change to the same service is in progress. Tell the incident channel which version you are going back to.",
            ],
        ),
        (
            "3. Roll back",
            [
                "Use the predefined rollback action. It returns the service to the version before the current one, replaces the replicas "
                "one after another and restarts them. Requests in flight on a replica that stops can fail once.",
            ],
        ),
    ],
    [
        (
            "4. After the rollback",
            [
                "Confirm that the version has changed, that the health check passes and that the error rate is back to its normal level. "
                "Keep watching for at least ten minutes.",
                "Block the faulty version from being deployed again until it is fixed, and open a ticket for the owning team.",
            ],
        )
    ],
]


def header(canvas, doc):  # type: ignore[no-untyped-def]
    canvas.setFont("Helvetica", 8)
    canvas.drawString(72, 806, "Platform team - Deployment rollback runbook")
    canvas.drawString(280, 30, f"Page {doc.page} of {len(PAGES)}")


def main() -> None:
    styles = getSampleStyleSheet()
    story = []
    for number, page in enumerate(PAGES):
        story += [PageBreak()] if number else []
        for heading, paragraphs in page:
            story += [Paragraph(heading, styles["Heading2"])]
            for text in paragraphs:
                story += [Paragraph(text, styles["BodyText"]), Spacer(1, 6)]
    SimpleDocTemplate(str(TARGET), pagesize=A4, title="Deployment rollback runbook", invariant=1).build(
        story, onFirstPage=header, onLaterPages=header
    )


if __name__ == "__main__":
    main()
