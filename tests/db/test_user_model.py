from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.enums import UserStatus
from app.models import User


def test_user_round_trips_status_defaults_and_utc_timestamps(db_session: Session) -> None:
    user = User(email="dev.one@optiminastic.com", display_name="Dev One", status=UserStatus.INVITED)
    db_session.add(user)
    db_session.commit()
    db_session.expire_all()

    loaded = db_session.get(User, user.id)

    assert loaded is not None
    assert loaded.status is UserStatus.INVITED
    assert loaded.is_tech_lead is False
    assert loaded.created_at.utcoffset() == timedelta(0)
    assert loaded.updated_at.utcoffset() == timedelta(0)


def test_status_is_stored_as_plain_text(db_session: Session) -> None:
    user = User(email="dev.two@optiminastic.com", display_name="Dev Two", status=UserStatus.ACTIVE)
    db_session.add(user)
    db_session.commit()

    stored = db_session.execute(
        text("SELECT status FROM users WHERE id = :id"), {"id": user.id}
    ).scalar_one()

    assert stored == "active"


def test_database_rejects_uppercase_email(db_session: Session) -> None:
    db_session.add(
        User(email="Dev.Three@optiminastic.com", display_name="Dev", status=UserStatus.ACTIVE)
    )

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_database_rejects_duplicate_email(db_session: Session) -> None:
    db_session.add(User(email="dup@optiminastic.com", display_name="One", status=UserStatus.ACTIVE))
    db_session.add(User(email="dup@optiminastic.com", display_name="Two", status=UserStatus.ACTIVE))

    with pytest.raises(IntegrityError):
        db_session.commit()
