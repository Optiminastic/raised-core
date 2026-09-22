"""Finding a visible ticket by key and describing the current user's relation to it."""

from app.core.errors import NotFoundError
from app.domain.tickets import TicketAccess, parse_ticket_key, ticket_access
from app.models import Ticket, User
from app.repositories.ticket_repository import TicketRepository

TICKET_NOT_FOUND_DETAIL = "Ticket not found."


def require_ticket(tickets: TicketRepository, key: str, *, for_update: bool = False) -> Ticket:
    """A malformed key, an unknown key, and a deleted ticket all read as not found."""
    parsed = parse_ticket_key(key)
    ticket = tickets.get_by_key(*parsed, for_update=for_update) if parsed else None
    if ticket is None:
        raise NotFoundError(TICKET_NOT_FOUND_DETAIL)
    return ticket


def access_to(ticket: Ticket, actor: User) -> TicketAccess:
    return ticket_access(
        actor_id=actor.id,
        actor_is_tech_lead=actor.is_tech_lead,
        actor_status=actor.status,
        reporter_id=ticket.reporter_id,
        assignee_id=ticket.assignee_id,
        project_lead_id=ticket.project.lead_id,
        project_archived=ticket.project.archived_at is not None,
    )
