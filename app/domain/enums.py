from enum import StrEnum


class UserStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DEACTIVATED = "deactivated"


class TicketType(StrEnum):
    BUG = "bug"
    FEATURE = "feature"
    TASK = "task"
    QUESTION = "question"


class TicketPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    CLOSED = "closed"


class TicketResolution(StrEnum):
    FIXED = "fixed"
    WONT_FIX = "wont_fix"
    DUPLICATE = "duplicate"
    CANNOT_REPRODUCE = "cannot_reproduce"
    DONE = "done"


class TicketAction(StrEnum):
    """Workflow actions, declared in the order menus list them."""

    START_PROGRESS = "start_progress"
    STOP_PROGRESS = "stop_progress"
    RESOLVE = "resolve"
    CLOSE = "close"
    REOPEN = "reopen"


class HistoryField(StrEnum):
    CREATED = "created"
    STATUS = "status"
    RESOLUTION = "resolution"
    ASSIGNEE = "assignee"
    PRIORITY = "priority"
    TYPE = "type"
    TITLE = "title"
    DESCRIPTION = "description"
    ATTACHMENT_ADDED = "attachment_added"
    ATTACHMENT_REMOVED = "attachment_removed"
    DELETED = "deleted"


class NotificationKind(StrEnum):
    ASSIGNED = "assigned"
    MENTIONED = "mentioned"
    COMMENTED = "commented"
    STATUS_CHANGED = "status_changed"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    CLOSED = "closed"
    AUTO_CLOSED = "auto_closed"


class TicketSort(StrEnum):
    UPDATED_AT = "updated_at"
    CREATED_AT = "created_at"
    PRIORITY = "priority"
    STATUS = "status"


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"
