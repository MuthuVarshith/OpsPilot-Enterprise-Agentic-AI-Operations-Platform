from enum import StrEnum


class RoleName(StrEnum):
    ADMIN = "admin"
    OPERATOR = "operator"
    TESTER = "tester"
    VIEWER = "viewer"


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class IncidentStatus(StrEnum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    AWAITING_APPROVAL = "awaiting_approval"
    REMEDIATING = "remediating"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    CLOSED = "closed"


class TicketKind(StrEnum):
    """An incident is about a running service. A bug is about the code of a project."""

    INCIDENT = "incident"
    BUG = "bug"


class ProjectSource(StrEnum):
    SAMPLE = "sample"
    GITHUB = "github"


class IncidentType(StrEnum):
    APPLICATION_ERROR = "application_error"
    AUTHENTICATION = "authentication"
    PERFORMANCE = "performance"
    DATABASE = "database"
    CONNECTIVITY = "connectivity"
    DEPLOYMENT = "deployment"
    OTHER = "other"


class WorkflowStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_WORKFLOW = (
    WorkflowStatus.QUEUED,
    WorkflowStatus.RUNNING,
    WorkflowStatus.WAITING_APPROVAL,
    WorkflowStatus.PAUSED,
)


class ExecutionStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DENIED = "denied"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"


class Risk(StrEnum):
    READ_ONLY = "read_only"
    LOW_RISK = "low_risk"
    SENSITIVE = "sensitive"


class EvidenceKind(StrEnum):
    FACT = "fact"
    OBSERVATION = "observation"


class HypothesisStatus(StrEnum):
    PROPOSED = "proposed"
    SUPERSEDED = "superseded"
    CONFIRMED = "confirmed"
    REFUTED = "refuted"


class PlanStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    CONSUMED = "consumed"


class DataMode(StrEnum):
    """Where a tool result came from. Shown next to every result."""

    SIMULATED = "simulated"
    LIVE = "live"
    LOCAL = "local"


class DocumentCategory(StrEnum):
    TROUBLESHOOTING = "troubleshooting"
    RUNBOOK = "runbook"
    API = "api"
    DATABASE = "database"
    AUTHENTICATION = "authentication"
    INCIDENT_REPORT = "incident_report"
    OTHER = "other"
