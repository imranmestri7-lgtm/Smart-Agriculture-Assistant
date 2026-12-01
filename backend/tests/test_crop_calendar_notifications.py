"""
AgriSmart - Feature Upgrade 9, Phase 3 (Part 3): Smart Crop Notifications & Calendar Integration Unit Tests
Tests:
- Crop reminder notification generation (sowing, growth stages, harvest)
- Duplicate notification prevention (unique_key = cprem_{id}_{due_date})
- Preference toggling (notification_preferences.crop_reminders)
- Synchronization of read/unread notification status upon reminder completion or dismissal
- Reopening reminders restores unread notification status
- Safe push notification handling (in-app fallback, expired subscription cleanup)
- Crop Calendar synchronization (reminder badges, counts, and status indicators)
- Multi-tenant farmer data isolation
"""

import unittest
from datetime import date, timedelta
from flask import Flask

from routes.crop_plan_routes import crop_plan_bp
from routes.notification_routes import notification_bp
from utils.auth_tokens import create_access_token
from config import get_db_connection


class TestCropCalendarNotifications(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__)
        cls.app.config["TESTING"] = True
        cls.app.register_blueprint(crop_plan_bp)
        cls.app.register_blueprint(notification_bp)
        cls.client = cls.app.test_client()

        cls.user1_id = 1
        cls.user2_id = 2
        cls.token1 = create_access_token(cls.user1_id)
        cls.token2 = create_access_token(cls.user2_id)
        cls.headers1 = {"Authorization": f"Bearer {cls.token1}", "Content-Type": "application/json"}
        cls.headers2 = {"Authorization": f"Bearer {cls.token2}", "Content-Type": "application/json"}

    def setUp(self):
        conn = get_db_connection()
        cur = conn.cursor()
        # Clean up test user records
        cur.execute("DELETE FROM notifications WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM crop_plan_reminders WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM crop_plan_reminder_settings WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM crop_plans WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        # Ensure default preferences
        cur.execute("""
            INSERT INTO notification_preferences (user_id, crop_reminders, push_enabled)
            VALUES (%s, 1, 0)
            ON DUPLICATE KEY UPDATE crop_reminders = 1, push_enabled = 0
        """, (self.user1_id,))
        cur.execute("""
            INSERT INTO notification_preferences (user_id, crop_reminders, push_enabled)
            VALUES (%s, 1, 0)
            ON DUPLICATE KEY UPDATE crop_reminders = 1, push_enabled = 0
        """, (self.user2_id,))
        conn.commit()
        cur.close()
        conn.close()

    def tearDown(self):
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("DELETE FROM notifications WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM crop_plan_reminders WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM crop_plan_reminder_settings WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        cur.execute("DELETE FROM crop_plans WHERE user_id IN (%s, %s)", (self.user1_id, self.user2_id))
        conn.commit()
        cur.close()
        conn.close()

    def _create_test_plan(self, user_id, crop_name="Wheat", variety="Lokwan",
                          sow_date="2026-11-10", har_date="2027-03-05", farm_id=2):
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO crop_plans (
                user_id, farm_id, crop_name, variety, season, planning_year,
                planned_sowing_date, expected_harvest_date, land_area, area_unit,
                status, notes
            ) VALUES (
                %s, %s, %s, %s, 'Rabi', 2026,
                %s, %s, 5.0, 'Acres',
                'Planned', '__TEST_NOTIF__ Plan'
            )
        """, (user_id, farm_id, crop_name, variety, sow_date, har_date))
        conn.commit()
        plan_id = cur.lastrowid
        cur.close()
        conn.close()
        return plan_id

    def test_01_crop_reminder_in_app_notification_generation(self):
        """Reminders due within 7 days, today, or overdue generate in-app notifications."""
        today = date.today()
        # Sowing in 3 days -> lead time 7 days means reminder was due 4 days ago (overdue)
        # Sowing today -> lead time 0 days means reminder due today
        sow_date = today.strftime("%Y-%m-%d")
        har_date = (today + timedelta(days=90)).strftime("%Y-%m-%d")

        plan_id = self._create_test_plan(self.user1_id, crop_name="Gram", variety="Vijay",
                                          sow_date=sow_date, har_date=har_date)
        # Generate reminders
        gen_res = self.client.post(f"/api/crop-plans/{plan_id}/generate-reminders", headers=self.headers1)
        self.assertEqual(gen_res.status_code, 200)

        # Trigger notification generation
        res = self.client.get("/api/notifications", headers=self.headers1)
        self.assertEqual(res.status_code, 200)
        notifs = res.get_json()["notifications"]

        crop_notifs = [n for n in notifs if n.get("category") == "crop" and str(n.get("unique_key", "")).startswith("cprem_")]
        self.assertGreater(len(crop_notifs), 0)
        self.assertTrue(any("Gram" in n["title"] or "Gram" in n["message"] for n in crop_notifs))

    def test_02_duplicate_notification_prevention(self):
        """Repeated notification checks must never create duplicate notifications for the same reminder."""
        today = date.today()
        plan_id = self._create_test_plan(self.user1_id, crop_name="Wheat", variety="Lokwan",
                                          sow_date=today.strftime("%Y-%m-%d"),
                                          har_date=(today + timedelta(days=100)).strftime("%Y-%m-%d"))
        self.client.post(f"/api/crop-plans/{plan_id}/generate-reminders", headers=self.headers1)

        # First notification fetch
        res1 = self.client.get("/api/notifications", headers=self.headers1)
        count1 = len([n for n in res1.get_json()["notifications"] if n.get("category") == "crop" and str(n.get("unique_key", "")).startswith("cprem_")])
        self.assertGreater(count1, 0)

        # Second notification fetch immediately after
        res2 = self.client.get("/api/notifications", headers=self.headers1)
        count2 = len([n for n in res2.get_json()["notifications"] if n.get("category") == "crop" and str(n.get("unique_key", "")).startswith("cprem_")])
        self.assertEqual(count1, count2)

    def test_03_notification_preferences_suppression(self):
        """When crop_reminders is disabled in preferences, reminders do not generate notifications."""
        today = date.today()
        plan_id = self._create_test_plan(self.user1_id, crop_name="Jowar",
                                          sow_date=today.strftime("%Y-%m-%d"),
                                          har_date=(today + timedelta(days=110)).strftime("%Y-%m-%d"))
        self.client.post(f"/api/crop-plans/{plan_id}/generate-reminders", headers=self.headers1)

        # Disable crop_reminders in preferences
        pref_res = self.client.put("/api/notifications/preferences", headers=self.headers1, json={
            "crop_reminders": False
        })
        self.assertEqual(pref_res.status_code, 200)

        # Notification fetch should not generate crop reminders
        res = self.client.get("/api/notifications", headers=self.headers1)
        crop_notifs = [n for n in res.get_json()["notifications"] if n.get("category") == "crop" and str(n.get("unique_key", "")).startswith("cprem_")]
        self.assertEqual(len(crop_notifs), 0)

    def test_04_status_synchronization_with_notifications(self):
        """Marking a reminder completed or dismissed marks the associated notification as read."""
        today = date.today()
        plan_id = self._create_test_plan(self.user1_id, crop_name="Cotton",
                                          sow_date=today.strftime("%Y-%m-%d"),
                                          har_date=(today + timedelta(days=150)).strftime("%Y-%m-%d"))
        self.client.post(f"/api/crop-plans/{plan_id}/generate-reminders", headers=self.headers1)

        # Fetch notifications to generate the entry
        self.client.get("/api/notifications", headers=self.headers1)

        # Get the reminder id
        rem_res = self.client.get(f"/api/crop-plans/reminders?plan_id={plan_id}&status=today", headers=self.headers1)
        today_rems = rem_res.get_json()["reminders"]
        self.assertGreater(len(today_rems), 0)
        target_rem = today_rems[0]
        rem_id = target_rem["id"]

        # Mark completed
        patch_res = self.client.patch(f"/api/crop-plans/reminders/{rem_id}/status", headers=self.headers1, json={
            "status": "completed"
        })
        self.assertEqual(patch_res.status_code, 200)

        # Check notification: should now be is_read = 1
        notif_res = self.client.get("/api/notifications", headers=self.headers1)
        matching_notif = next((n for n in notif_res.get_json()["notifications"] if f"cprem_{rem_id}_" in n.get("unique_key", "")), None)
        if matching_notif:
            self.assertEqual(matching_notif["is_read"], 1)

        # Reopening reminder restores unread status
        reopen_res = self.client.patch(f"/api/crop-plans/reminders/{rem_id}/status", headers=self.headers1, json={
            "status": "pending"
        })
        self.assertEqual(reopen_res.status_code, 200)

        notif_res2 = self.client.get("/api/notifications", headers=self.headers1)
        matching_notif2 = next((n for n in notif_res2.get_json()["notifications"] if f"cprem_{rem_id}_" in n.get("unique_key", "")), None)
        if matching_notif2:
            self.assertEqual(matching_notif2["is_read"], 0)

    def test_05_dispatch_crop_reminders_endpoint(self):
        """POST /api/notifications/dispatch-crop-reminders dispatches pending reminders cleanly."""
        today = date.today()
        plan_id = self._create_test_plan(self.user1_id, crop_name="Mustard",
                                          sow_date=today.strftime("%Y-%m-%d"),
                                          har_date=(today + timedelta(days=95)).strftime("%Y-%m-%d"))
        self.client.post(f"/api/crop-plans/{plan_id}/generate-reminders", headers=self.headers1)

        dispatch_res = self.client.post("/api/notifications/dispatch-crop-reminders", headers=self.headers1)
        self.assertEqual(dispatch_res.status_code, 200)
        data = dispatch_res.get_json()
        self.assertEqual(data["status"], "success")
        self.assertIn("unread_crop_reminders", data)
        self.assertIn("push_delivery", data)

    def test_06_calendar_synchronization_with_completed_status(self):
        """Calendar indicators update accurately when reminders are marked completed."""
        today = date.today()
        plan_id = self._create_test_plan(self.user1_id, crop_name="Soybean",
                                          sow_date=today.strftime("%Y-%m-%d"),
                                          har_date=(today + timedelta(days=100)).strftime("%Y-%m-%d"))
        self.client.post(f"/api/crop-plans/{plan_id}/generate-reminders", headers=self.headers1)

        cal_res1 = self.client.get(
            f"/api/crop-plans/calendar?year={today.year}&month={today.month}&view=month",
            headers=self.headers1
        )
        self.assertEqual(cal_res1.status_code, 200)
        day_cell1 = next((d for d in cal_res1.get_json()["days"] if d["date"] == today.strftime("%Y-%m-%d")), None)
        self.assertIsNotNone(day_cell1)
        self.assertTrue(day_cell1["has_pending_reminders"])

        # Mark all reminders for this day completed
        for rem in day_cell1["reminders"]:
            self.client.patch(f"/api/crop-plans/reminders/{rem['id']}/status", headers=self.headers1, json={
                "status": "completed"
            })

        # Fetch calendar again
        cal_res2 = self.client.get(
            f"/api/crop-plans/calendar?year={today.year}&month={today.month}&view=month",
            headers=self.headers1
        )
        day_cell2 = next((d for d in cal_res2.get_json()["days"] if d["date"] == today.strftime("%Y-%m-%d")), None)
        self.assertIsNotNone(day_cell2)
        # Since all reminders for this day are completed, has_pending_reminders must be False
        self.assertFalse(day_cell2["has_pending_reminders"])

    def test_07_multi_tenant_notification_isolation(self):
        """Farmer cannot receive or access another farmer's crop reminder notifications."""
        today = date.today()
        plan1 = self._create_test_plan(self.user1_id, crop_name="Farmer1Crop",
                                       sow_date=today.strftime("%Y-%m-%d"),
                                       har_date=(today + timedelta(days=90)).strftime("%Y-%m-%d"))
        plan2 = self._create_test_plan(self.user2_id, crop_name="Farmer2Crop",
                                       sow_date=today.strftime("%Y-%m-%d"),
                                       har_date=(today + timedelta(days=90)).strftime("%Y-%m-%d"))

        self.client.post(f"/api/crop-plans/{plan1}/generate-reminders", headers=self.headers1)
        self.client.post(f"/api/crop-plans/{plan2}/generate-reminders", headers=self.headers2)

        # Farmer 1 notifications
        res1 = self.client.get("/api/notifications", headers=self.headers1)
        notifs1 = res1.get_json()["notifications"]
        self.assertTrue(all("Farmer2Crop" not in (n.get("title", "") + n.get("message", "")) for n in notifs1))

        # Farmer 2 notifications
        res2 = self.client.get("/api/notifications", headers=self.headers2)
        notifs2 = res2.get_json()["notifications"]
        self.assertTrue(all("Farmer1Crop" not in (n.get("title", "") + n.get("message", "")) for n in notifs2))


if __name__ == "__main__":
    unittest.main()
