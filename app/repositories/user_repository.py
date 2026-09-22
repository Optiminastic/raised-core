from collections.abc import Collection, Sequence
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.domain.enums import UserStatus
from app.models import User
from app.repositories.search import LIKE_ESCAPE_CHARACTER, contains_pattern


class UserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, user_id: UUID) -> User | None:
        return self._session.get(User, user_id)

    def get_many(self, user_ids: Collection[UUID]) -> dict[UUID, User]:
        if not user_ids:
            return {}
        users = self._session.scalars(select(User).where(User.id.in_(user_ids))).all()
        return {user.id: user for user in users}

    def get_by_email(self, email: str) -> User | None:
        return self._session.scalar(select(User).where(User.email == email))

    def get_by_google_sub(self, google_sub: str) -> User | None:
        return self._session.scalar(select(User).where(User.google_sub == google_sub))

    def get_by_identity_id(self, identity_id: UUID) -> User | None:
        """Look up by the shared identity. The fast path once a user is bound."""
        return self._session.scalar(select(User).where(User.identity_id == identity_id))

    def add(self, user: User) -> None:
        self._session.add(user)

    def search(
        self,
        *,
        query: str | None,
        statuses: Sequence[UserStatus] | None,
        offset: int,
        limit: int,
    ) -> tuple[list[User], int]:
        conditions = []
        if query and query.strip():
            pattern = contains_pattern(query.strip())
            conditions.append(
                or_(
                    User.email.ilike(pattern, escape=LIKE_ESCAPE_CHARACTER),
                    User.display_name.ilike(pattern, escape=LIKE_ESCAPE_CHARACTER),
                )
            )
        if statuses:
            conditions.append(User.status.in_(statuses))

        total = self._session.scalar(select(func.count()).select_from(User).where(*conditions))
        users = self._session.scalars(
            select(User)
            .where(*conditions)
            .order_by(User.display_name, User.email)
            .offset(offset)
            .limit(limit)
        ).all()
        return list(users), total or 0

    def count_active_tech_leads(self, *, for_update: bool = False) -> int:
        """Count active tech leads; `for_update` locks those rows until the transaction ends."""
        statement = select(User.id).where(
            User.is_tech_lead.is_(True), User.status == UserStatus.ACTIVE
        )
        if for_update:
            statement = statement.with_for_update()
        return len(self._session.scalars(statement).all())
