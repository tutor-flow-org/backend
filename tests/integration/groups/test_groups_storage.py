"""Ограничения владения и миграция групп на заполненной схеме PostgreSQL."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from psycopg import Error as PostgresError
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.identity_testkit import seed_account
from tests.postgres_testkit import check_schema, migrate, migrated_schema
from tutorflow.modules.groups.models import GroupModel, MembershipModel
from tutorflow.modules.identity.models import AccountModel
from tutorflow.modules.students.models import StudentCardModel


pytestmark = pytest.mark.anyio


@pytest.mark.br_022
@pytest.mark.br_091
async def test_database_rejects_cross_owner_duplicate_and_invalid_memberships(database):
    owner, other, group_id, card_id, foreign_card = [uuid4() for _ in range(5)]
    now = datetime.now(UTC)

    async with AsyncSession(database) as db, db.begin():
        for account_id in (owner, other):
            await seed_account(
                db,
                account_id=account_id,
                contact_kind="email",
                contact=f"{account_id}@example.com",
                password_hash="hash",
                verified_at=now,
                role="teacher",
            )

        await db.execute(insert(GroupModel).values(id=group_id, teacher_id=owner, name="Группа"))
        await db.execute(insert(StudentCardModel).values(id=card_id, teacher_id=owner, name="Свой"))
        await db.execute(
            insert(StudentCardModel).values(id=foreign_card, teacher_id=other, name="Чужой")
        )
        await db.execute(
            insert(MembershipModel).values(
                group_id=group_id, card_id=card_id, teacher_id=owner, amount=0
            )
        )

    for target, teacher_id, amount, constraint in [
        (card_id, owner, 1, "groups_memberships_pkey"),
        (foreign_card, owner, 1, "groups_memberships_card_id_teacher_id_fkey"),
        (foreign_card, other, 1, "groups_memberships_group_id_teacher_id_fkey"),
    ]:
        with pytest.raises(IntegrityError) as error:
            async with AsyncSession(database) as db, db.begin():
                await db.execute(
                    insert(MembershipModel).values(
                        group_id=group_id, card_id=target, teacher_id=teacher_id, amount=amount
                    )
                )

        assert isinstance(error.value.orig, PostgresError)
        assert error.value.orig.diag.constraint_name == constraint

    async with AsyncSession(database) as db, db.begin():
        assert await db.scalar(select(func.count()).select_from(MembershipModel)) == 1
        await db.execute(delete(MembershipModel))

    for amount in ("-1", "NaN"):
        with pytest.raises(IntegrityError) as error:
            async with AsyncSession(database) as db, db.begin():
                await db.execute(
                    insert(MembershipModel).values(
                        group_id=group_id, card_id=card_id, teacher_id=owner, amount=amount
                    )
                )

        assert isinstance(error.value.orig, PostgresError)
        assert error.value.orig.diag.constraint_name == "ck_group_member_price"


@pytest.mark.br_021
@pytest.mark.br_093
async def test_upgrade_preserves_existing_cards_and_orm_matches_schema(cluster):
    owner, card_id = uuid4(), uuid4()

    async with migrated_schema(cluster, "0010") as engine:
        async with AsyncSession(engine) as db, db.begin():
            await seed_account(
                db,
                account_id=owner,
                contact_kind="email",
                contact="teacher@example.com",
                password_hash="hash",
                verified_at=datetime.now(UTC),
                role="teacher",
            )
            await db.execute(
                insert(StudentCardModel).values(id=card_id, teacher_id=owner, name="Ученик")
            )

        await migrate(engine, "head")
        await check_schema(engine)

        async with AsyncSession(engine) as db:
            student = await db.get(StudentCardModel, card_id)
            account = await db.get(AccountModel, owner)

            assert student is not None and student.name == "Ученик"
            assert account is not None and account.password_hash == "hash"
            assert await db.scalar(select(func.count()).select_from(GroupModel)) == 0

        await migrate(engine, "0010", downgrade=True)
        await migrate(engine, "head")
        await check_schema(engine)
