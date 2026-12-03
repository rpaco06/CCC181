"""Automated integration & concurrency tests for VarsityQ Week 6."""
from concurrent.futures import ThreadPoolExecutor
import unittest

from app import app, db
from models import CollateralType, Service, Ticket, User


class VarsityQWeek6Tests(unittest.TestCase):
    TEST_STUDENT_IDS = ("9999-0001", "9999-0002", "9999-0003", "9999-0004")
    TEST_GEAR_NAME = "Test Archery Set"

    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        self.client = app.test_client()
        self._cleanup()

    def tearDown(self):
        self._cleanup()
        self.ctx.pop()

    def _cleanup(self):
        db.session.rollback()
        users = db.session.scalars(
            db.select(User).where(User.student_id.in_(self.TEST_STUDENT_IDS))
        ).all()
        user_ids = [u.id for u in users]
        if user_ids:
            db.session.execute(db.delete(Ticket).where(Ticket.user_id.in_(user_ids)))
            db.session.execute(db.delete(User).where(User.id.in_(user_ids)))
        db.session.execute(db.delete(Service).where(Service.name == self.TEST_GEAR_NAME))
        db.session.commit()

    def test_gear_crud_endpoints(self):
        # Create
        res = self.client.post(
            "/api/v1/gear",
            json={"name": self.TEST_GEAR_NAME, "rack": "Rack Z", "avg_minutes": 4, "active": True},
        )
        self.assertEqual(res.status_code, 201)
        gear = res.get_json()["gear"]

        # Read single
        get_res = self.client.get(f"/api/v1/gear/{gear['id']}")
        self.assertEqual(get_res.status_code, 200)
        self.assertEqual(get_res.get_json()["gear"]["waiting_count"], 0)

        # Duplicate -> 409 CONFLICT
        dup_res = self.client.post(
            "/api/v1/gear",
            json={"name": self.TEST_GEAR_NAME, "rack": "Rack Z", "avg_minutes": 4},
        )
        self.assertEqual(dup_res.status_code, 409)
        self.assertEqual(dup_res.get_json()["error"]["code"], "CONFLICT")

        # Update
        patch_res = self.client.patch(
            f"/api/v1/gear/{gear['id']}",
            json={"rack": "Rack Z9", "active": False},
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(patch_res.get_json()["gear"]["rack"], "Rack Z9")
        self.assertFalse(patch_res.get_json()["gear"]["active"])

        # Delete -> 204 No Content
        del_res = self.client.delete(f"/api/v1/gear/{gear['id']}")
        self.assertEqual(del_res.status_code, 204)

    def test_ticket_lifecycle_duplicate_block_and_daily_report(self):
        collateral = db.session.scalar(db.select(CollateralType).order_by(CollateralType.id.asc()))
        self.assertIsNotNone(collateral)

        gear_res = self.client.post(
            "/api/v1/gear",
            json={"name": self.TEST_GEAR_NAME, "rack": "Rack Z", "avg_minutes": 2, "active": True},
        )
        gear_id = gear_res.get_json()["gear"]["id"]

        # Student 1 joins
        t1 = self.client.post(
            "/api/v1/tickets",
            json={
                "name": "Test Student One",
                "student_id": "9999-0001",
                "service_id": gear_id,
                "collateral_type_id": collateral.id,
                "pe_class": True,
            },
        )
        self.assertEqual(t1.status_code, 201)
        t1_id = t1.get_json()["ticket"]["id"]

        # Duplicate join -> 409 CONFLICT
        dup = self.client.post(
            "/api/v1/tickets",
            json={
                "name": "Test Student One",
                "student_id": "9999-0001",
                "service_id": gear_id,
                "collateral_type_id": collateral.id,
            },
        )
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.get_json()["error"]["code"], "CONFLICT")

        # Student 2 joins & cancels
        t2 = self.client.post(
            "/api/v1/tickets",
            json={
                "name": "Test Student Two",
                "student_id": "9999-0002",
                "service_id": gear_id,
                "collateral_type_id": collateral.id,
            },
        )
        t2_id = t2.get_json()["ticket"]["id"]
        cancel_res = self.client.post(f"/api/v1/tickets/{t2_id}/cancel")
        self.assertEqual(cancel_res.status_code, 200)
        self.assertEqual(cancel_res.get_json()["ticket"]["status"], "left")

        # Call next -> claims Student 1
        call_res = self.client.post("/api/v1/tickets/call-next", json={"service_id": gear_id})
        self.assertEqual(call_res.status_code, 200)
        self.assertEqual(call_res.get_json()["ticket"]["id"], t1_id)

        # Call next again when empty -> 404 NOT_FOUND
        empty_call = self.client.post("/api/v1/tickets/call-next", json={"service_id": gear_id})
        self.assertEqual(empty_call.status_code, 404)

        # Serve Student 1
        serve_res = self.client.post(f"/api/v1/tickets/{t1_id}/serve")
        self.assertEqual(serve_res.status_code, 200)

        # Check JSON daily report & HTML report page
        rep_json = self.client.get("/api/v1/reports/daily")
        self.assertEqual(rep_json.status_code, 200)
        by_gear = {r["gear_name"]: r for r in rep_json.get_json()["gear_summary"]}
        self.assertEqual(by_gear[self.TEST_GEAR_NAME]["issued_count"], 1)
        self.assertEqual(by_gear[self.TEST_GEAR_NAME]["left_count"], 1)

        rep_html = self.client.get("/staff/report")
        self.assertEqual(rep_html.status_code, 200)
        self.assertIn(b"Daily gear summary", rep_html.data)

    def test_concurrent_call_next_no_double_calls(self):
        collateral = db.session.scalar(db.select(CollateralType).order_by(CollateralType.id.asc()))
        gear_res = self.client.post(
            "/api/v1/gear",
            json={"name": self.TEST_GEAR_NAME, "rack": "Rack Z", "avg_minutes": 2, "active": True},
        )
        gear_id = gear_res.get_json()["gear"]["id"]

        created_ids = []
        for idx, sid in enumerate(self.TEST_STUDENT_IDS, start=1):
            res = self.client.post(
                "/api/v1/tickets",
                json={
                    "name": f"Concurrent Student {idx}",
                    "student_id": sid,
                    "service_id": gear_id,
                    "collateral_type_id": collateral.id,
                },
            )
            self.assertEqual(res.status_code, 201)
            created_ids.append(res.get_json()["ticket"]["id"])

        def worker(_):
            with app.test_client() as local_client:
                resp = local_client.post("/api/v1/tickets/call-next", json={"service_id": gear_id})
                return resp.status_code, resp.get_json()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(worker, range(4)))

        claimed_ids = [
            payload["ticket"]["id"]
            for status, payload in results
            if status == 200 and payload.get("ticket")
        ]
        # Every waiting ticket is claimed at most once—zero duplicate calls
        self.assertEqual(len(claimed_ids), len(set(claimed_ids)))
        self.assertTrue(set(claimed_ids).issubset(set(created_ids)))


if __name__ == "__main__":
    unittest.main()
