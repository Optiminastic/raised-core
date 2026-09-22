"""Comment service results for notifications: which mentioned users should hear about it."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.domain.enums import UserStatus
from app.models import Ticket, User
from app.services.comment_service import CommentService
from tests.support.factories import create_ticket, create_user


def mention(user: User | UUID) -> str:
    user_id = user if isinstance(user, UUID) else user.id
    return f"@[Someone](user:{user_id})"


@pytest.fixture
def ticket(db_session: Session) -> Ticket:
    return create_ticket(db_session)


@pytest.fixture
def author(db_session: Session) -> User:
    return create_user(db_session, display_name="Author")


@pytest.fixture
def active(db_session: Session) -> User:
    return create_user(db_session, display_name="Active")


@pytest.fixture
def invited(db_session: Session) -> User:
    return create_user(db_session, display_name="Invited", status=UserStatus.INVITED)


@pytest.fixture
def deactivated(db_session: Session) -> User:
    return create_user(db_session, display_name="Gone", status=UserStatus.DEACTIVATED)


def test_adding_returns_active_and_invited_mentions_in_order(
    db_session: Session,
    ticket: Ticket,
    author: User,
    active: User,
    invited: User,
    deactivated: User,
) -> None:
    body = (
        f"{mention(invited)} {mention(uuid4())} {mention(deactivated)} "
        f"{mention(active)} {mention(invited)}"
    )

    saved = CommentService(db_session).add_comment(actor=author, key=ticket.key, body=body)

    assert saved.mentioned_user_ids == (invited.id, active.id)
    assert saved.ticket.id == ticket.id
    assert saved.details.comment.body == body


def test_adding_without_mentions_returns_none(
    db_session: Session, ticket: Ticket, author: User
) -> None:
    saved = CommentService(db_session).add_comment(actor=author, key=ticket.key, body="Plain")

    assert saved.mentioned_user_ids == ()


def test_the_author_mentioning_themselves_is_kept_for_the_notification_rules(
    db_session: Session, ticket: Ticket, author: User
) -> None:
    saved = CommentService(db_session).add_comment(
        actor=author, key=ticket.key, body=f"Note to self {mention(author)}"
    )

    assert saved.mentioned_user_ids == (author.id,)


def test_writing_a_comment_in_another_transaction_returns_its_mentions(
    db_session: Session, ticket: Ticket, author: User, active: User
) -> None:
    written = CommentService(db_session).write_comment(
        ticket, author=author, body=f"Resolved, {mention(active)} please verify"
    )
    db_session.commit()

    assert written.mentioned_user_ids == (active.id,)
    assert written.comment.id is not None


def test_editing_returns_only_newly_mentioned_users(
    db_session: Session,
    ticket: Ticket,
    author: User,
    active: User,
    invited: User,
    deactivated: User,
) -> None:
    service = CommentService(db_session)
    saved = service.add_comment(actor=author, key=ticket.key, body=f"cc {mention(active)}")

    edited = service.edit_comment(
        actor=author,
        comment_id=saved.details.comment.id,
        body=f"cc {mention(deactivated)} {mention(active)} {mention(invited)}",
    )

    assert edited.mentioned_user_ids == (invited.id,)
    assert edited.details.comment.edited_at is not None


def test_an_unchanged_edit_mentions_nobody(
    db_session: Session, ticket: Ticket, author: User, active: User
) -> None:
    service = CommentService(db_session)
    body = f"cc {mention(active)}"
    saved = service.add_comment(actor=author, key=ticket.key, body=body)

    edited = service.edit_comment(actor=author, comment_id=saved.details.comment.id, body=body)

    assert edited.mentioned_user_ids == ()
    assert edited.details.comment.edited_at is None
