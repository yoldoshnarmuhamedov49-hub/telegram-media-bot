from __future__ import annotations

import unittest

from sqlalchemy import delete

from bot.database import (
    close_db,
    create_ai_payment,
    decide_ai_payment,
    get_ai_until,
    init_db,
    is_ai_active,
    session_scope,
)
from bot.models import AIPayment, User

USER_ID = 999000889


async def cleanup() -> None:
    async with session_scope() as session:
        await session.execute(delete(AIPayment).where(AIPayment.user_id == USER_ID))
        user = await session.get(User, USER_ID)
        if user is not None:
            await session.delete(user)


class TestPaidAI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await init_db()
        await cleanup()
        async with session_scope() as session:
            session.add(User(user_id=USER_ID, full_name="Payer", username="payer", is_active=True))

    async def asyncTearDown(self) -> None:
        await cleanup()
        await close_db()

    async def test_payment_approval_activates_for_period(self) -> None:
        self.assertFalse(await is_ai_active(USER_ID))
        payment = await create_ai_payment(
            user_id=USER_ID,
            amount=10000,
            receipt_file_id="receipt-file",
            receipt_message_id=42,
        )
        decided = await decide_ai_payment(int(payment.id), approved=True, decided_by=8527026238, days=30)
        self.assertIsNotNone(decided)
        self.assertEqual(decided.status, "approved")
        self.assertTrue(await is_ai_active(USER_ID))
        self.assertIsNotNone(await get_ai_until(USER_ID))

    async def test_payment_rejection_does_not_activate(self) -> None:
        payment = await create_ai_payment(
            user_id=USER_ID,
            amount=10000,
            receipt_file_id="receipt-file-2",
            receipt_message_id=43,
        )
        decided = await decide_ai_payment(int(payment.id), approved=False, decided_by=8527026238, days=30)
        self.assertIsNotNone(decided)
        self.assertEqual(decided.status, "rejected")
        self.assertFalse(await is_ai_active(USER_ID))


if __name__ == "__main__":
    unittest.main()
