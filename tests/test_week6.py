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

    def test_error_handlers_json_vs_html(self):
        # Unknown API route -> JSON 404
        res_404 = self.client.get("/api/v1/does-not-exist")
        self.assertEqual(res_404.status_code, 404)
        self.assertEqual(res_404.mimetype, "application/json")
        self.assertEqual(res_404.get_json()["error"]["status"], 404)

        # Wrong HTTP method on API route -> JSON 405
        res_405 = self.client.put("/api/v1/gear")
        self.assertEqual(res_405.status_code, 405)
        self.assertEqual(res_405.mimetype, "application/json")
        self.assertEqual(res_405.get_json()["error"]["status"], 405)

        # Unknown web page route -> normal HTML 404
        res_html = self.client.get("/not-a-real-page")
        self.assertEqual(res_html.status_code, 404)
        self.assertEqual(res_html.mimetype, "text/html")

    def test_gear_crud_and_validation(self):
        # Non-JSON body -> 400
        bad_json = self.client.post("/api/v1/gear", data="not json", content_type="text/plain")
        self.assertEqual(bad_json.status_code, 400)
        self.assertEqual(bad_json.get_json()["error"]["code"], "BAD_REQUEST")

        # Invalid field values -> 422 with field details
        bad_fields = self.client.post(
            "/api/v1/gear",
            json={"name": "", "rack": "", "avg_minutes": 0, "active": "yes"},
        )
        self.assertEqual(bad_fields.status_code, 422)
        details = bad_fields.get_json()["error"]["details"]
        self.assertIn("name", details)
        self.assertIn("rack", details)
        self.assertIn("avg_minutes", details)
        self.assertIn("active", details)

        # Create -> 201 + Location header
        res = self.client.post(
            "/api/v1/gear",
            json={"name": self.TEST_GEAR_NAME, "rack": "Rack Z", "avg_minutes": 4, "active": True},
        )
        self.assertEqual(res.status_code, 201)
        gear = res.get_json()["gear"]
        self.assertIn("Location", res.headers)
        self.assertTrue(res.headers["Location"].endswith(f"/api/v1/gear/{gear['id']}"))

        # List gear (filtered and invalid filter)
        list_res = self.client.get("/api/v1/gear?active=true")
        self.assertEqual(list_res.status_code, 200)
        bad_filter = self.client.get("/api/v1/gear?active=maybe")
        self.assertEqual(bad_filter.status_code, 400)

        # Read single
        get_res = self.client.get(f"/api/v1/gear/{gear['id']}")
        self.assertEqual(get_res.status_code, 200)
        self.assertEqual(get_res.get_json()["gear"]["waiting_count"], 0)

        # Missing gear -> 404
        miss_res = self.client.get("/api/v1/gear/999999")
        self.assertEqual(miss_res.status_code, 404)

        # Duplicate -> 409 CONFLICT
        dup_res = self.client.post(
            "/api/v1/gear",
            json={"name": self.TEST_GEAR_NAME, "rack": "Rack Z", "avg_minutes": 4},
        )
        self.assertEqual(dup_res.status_code, 409)
        self.assertEqual(dup_res.get_json()["error"]["code"], "CONFLICT")

        # Update -> 200
        patch_res = self.client.patch(
            f"/api/v1/gear/{gear['id']}",
            json={"rack": "Rack Z9", "active": False},
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(patch_res.get_json()["gear"]["rack"], "Rack Z9")
        self.assertFalse(patch_res.get_json()["gear"]["active"])

        # Delete -> 204 No Content, then 404
        del_res = self.client.delete(f"/api/v1/gear/{gear['id']}")
        self.assertEqual(del_res.status_code, 204)
        del_again = self.client.delete(f"/api/v1/gear/{gear['id']}")
        self.assertEqual(del_again.status_code, 404)

    def test_ticket_crud_patch_pagination_and_daily_report(self):
        collateral = db.session.scalar(db.select(CollateralType).order_by(CollateralType.id.asc()))
        self.assertIsNotNone(collateral)

        gear_res = self.client.post(
            "/api/v1/gear",
            json={"name": self.TEST_GEAR_NAME, "rack": "Rack Z", "avg_minutes": 2, "active": True},
        )
        gear_id = gear_res.get_json()["gear"]["id"]

        # Non-JSON body -> 400
        bad_json = self.client.post("/api/v1/tickets", data="bad", content_type="text/plain")
        self.assertEqual(bad_json.status_code, 400)

        # Invalid fields & nonexistent foreign keys -> 422
        bad_payload = self.client.post(
            "/api/v1/tickets",
            json={"name": "", "student_id": "invalid", "service_id": 999999, "collateral_type_id": 999999},
        )
        self.assertEqual(bad_payload.status_code, 422)
        err_details = bad_payload.get_json()["error"]["details"]
        self.assertIn("name", err_details)
        self.assertIn("student_id", err_details)
        self.assertIn("service_id", err_details)
        self.assertIn("collateral_type_id", err_details)

        # Student 1 joins -> 201 + Location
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
        self.assertIn("Location", t1.headers)
        t1_data = t1.get_json()["ticket"]
        t1_id = t1_data["id"]
        self.assertEqual(t1_data["position"], 1)
        self.assertEqual(t1_data["in_line"], 1)

        # GET single ticket -> 200 (and missing -> 404)
        get_t1 = self.client.get(f"/api/v1/tickets/{t1_id}")
        self.assertEqual(get_t1.status_code, 200)
        self.assertEqual(get_t1.get_json()["ticket"]["position"], 1)
        self.assertEqual(self.client.get("/api/v1/tickets/999999").status_code, 404)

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

        # Student 2 joins -> position 2 of 2
        t2 = self.client.post(
            "/api/v1/tickets",
            json={
                "name": "Test Student Two",
                "student_id": "9999-0002",
                "service_id": gear_id,
                "collateral_type_id": collateral.id,
            },
        )
        self.assertEqual(t2.status_code, 201)
        t2_data = t2.get_json()["ticket"]
        t2_id = t2_data["id"]
        self.assertEqual(t2_data["position"], 2)
        self.assertEqual(t2_data["in_line"], 2)

        # Paginated list -> limit=1, offset=0, total=2
        page = self.client.get(f"/api/v1/tickets?status=waiting&service_id={gear_id}&limit=1&offset=0")
        self.assertEqual(page.status_code, 200)
        page_json = page.get_json()
        self.assertEqual(page_json["total"], 2)
        self.assertEqual(page_json["limit"], 1)
        self.assertEqual(page_json["offset"], 0)
        self.assertEqual(len(page_json["items"]), 1)
        self.assertEqual(page_json["items"][0]["id"], t1_id)

        # Invalid status query -> 400
        self.assertEqual(self.client.get("/api/v1/tickets?status=bogus").status_code, 400)

        # PATCH Student 2 -> disallowed direct transition waiting->served -> 409
        bad_trans = self.client.patch(f"/api/v1/tickets/{t2_id}", json={"status": "served"})
        self.assertEqual(bad_trans.status_code, 409)

        # PATCH Student 2 -> invalid status -> 422
        bad_status = self.client.patch(f"/api/v1/tickets/{t2_id}", json={"status": "nope"})
        self.assertEqual(bad_status.status_code, 422)

        # PATCH Student 2 -> leave queue (waiting -> left) -> 200
        leave_res = self.client.patch(f"/api/v1/tickets/{t2_id}", json={"status": "left"})
        self.assertEqual(leave_res.status_code, 200)
        self.assertEqual(leave_res.get_json()["ticket"]["status"], "left")

        # Call next for gear -> claims Student 1 -> 200
        call_res = self.client.post(f"/api/v1/gear/{gear_id}/call-next")
        self.assertEqual(call_res.status_code, 200)
        self.assertEqual(call_res.get_json()["ticket"]["id"], t1_id)
        self.assertEqual(call_res.get_json()["ticket"]["status"], "called")

        # Call next again when empty -> 409 CONFLICT
        empty_call = self.client.post(f"/api/v1/gear/{gear_id}/call-next")
        self.assertEqual(empty_call.status_code, 409)

        # Call next for nonexistent gear -> 404
        self.assertEqual(self.client.post("/api/v1/gear/999999/call-next").status_code, 404)

        # PATCH Student 1 -> serve (called -> served) -> 200
        serve_res = self.client.patch(f"/api/v1/tickets/{t1_id}", json={"status": "served"})
        self.assertEqual(serve_res.status_code, 200)
        self.assertEqual(serve_res.get_json()["ticket"]["status"], "served")

        # Check JSON daily report & HTML report page
        rep_json = self.client.get("/api/v1/reports/daily")
        self.assertEqual(rep_json.status_code, 200)
        by_gear = {r["gear_name"]: r for r in rep_json.get_json()["gear_summary"]}
        self.assertEqual(by_gear[self.TEST_GEAR_NAME]["issued_count"], 1)
        self.assertEqual(by_gear[self.TEST_GEAR_NAME]["left_count"], 1)
        self.assertIn("seven_day_summary", rep_json.get_json())

        rep_html = self.client.get("/staff/report")
        self.assertEqual(rep_html.status_code, 200)
        self.assertIn(b"Daily gear summary", rep_html.data)

        # DELETE ticket -> 204, then 404 on retry
        del_t2 = self.client.delete(f"/api/v1/tickets/{t2_id}")
        self.assertEqual(del_t2.status_code, 204)
        self.assertEqual(self.client.delete(f"/api/v1/tickets/{t2_id}").status_code, 404)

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
                resp = local_client.post(f"/api/v1/gear/{gear_id}/call-next")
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
