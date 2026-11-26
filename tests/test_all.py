import io
import json
import os
import shutil
import tempfile
import unittest
import uuid

from openpyxl import load_workbook

from app import create_app
from app.pairing import pair_events

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = "2026-11-27"


def ev(action, num=None, t="10:00", typ=None, return_of=None, eid=None, logger="דנה", day=DAY, cu=None):
    return {"id": eid or str(uuid.uuid4()), "day_date": day, "action": action, "vehicle_number": num,
            "vehicle_type": typ, "event_time": f"{day} {t}:00", "return_of": return_of, "logger_name": logger,
            "device_id": "dev", "client_updated_at": cu or f"{day} {t}:00.000"}


def op(type_, data):
    return {"op_id": str(uuid.uuid4()), "type": type_, "data": data}


class PairingTest(unittest.TestCase):
    def test_cases(self):
        with open(os.path.join(HERE, "pairing_cases.json"), encoding="utf-8") as f:
            cases = json.load(f)
        for case in cases:
            with self.subTest(case["name"]):
                got = [[(r["take"] or {}).get("id"), (r["ret"] or {}).get("id"), r["status"]]
                       for r in pair_events(case["events"])]
                self.assertEqual(got, case["expect"])


class ApiBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app = create_app(os.path.join(self.tmp, "t.db"))
        self.c = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sync(self, *ops):
        r = self.c.post("/api/sync", json={"ops": list(ops)})
        self.assertEqual(r.status_code, 200)
        return r.get_json()["results"]

    def snap(self, day=DAY):
        return self.c.get(f"/api/snapshot?date={day}").get_json()


class SyncTest(ApiBase):
    def test_idempotent_retries(self):
        ops = [op("event.upsert", ev("take", str(i), f"10:0{i}")) for i in range(5)]
        for _ in range(3):
            res = self.sync(*ops)
            self.assertTrue(all(r["status"] == "ok" for r in res))
        self.assertEqual(len(self.snap()["events"]), 5)

    def test_offline_entries_keep_their_time(self):
        ops = [op("event.upsert", ev("take", str(i), t)) for i, t in enumerate(["09:31", "09:45", "10:02", "10:15", "10:59"])]
        self.sync(*ops)
        times = sorted(e["event_time"] for e in self.snap()["events"])
        self.assertEqual(times, [f"{DAY} {t}:00" for t in ["09:31", "09:45", "10:02", "10:15", "10:59"]])

    def test_older_edit_does_not_overwrite_newer(self):
        e = ev("take", "12", "10:00", typ="באגי 4", cu=f"{DAY} 10:05:00.000")
        self.sync(op("event.upsert", e))
        old = dict(e, vehicle_type="אופניים", client_updated_at=f"{DAY} 10:01:00.000")
        self.sync(op("event.upsert", old))
        self.assertEqual(self.snap()["events"][0]["vehicle_type"], "באגי 4")
        new = dict(e, vehicle_type="אופניים", client_updated_at=f"{DAY} 10:09:00.000")
        self.sync(op("event.upsert", new))
        self.assertEqual(self.snap()["events"][0]["vehicle_type"], "אופניים")

    def test_start_day_twice_joins(self):
        r1 = self.sync(op("day.upsert", {"date": DAY, "weekday": "שישי", "start_time": "09:30", "logger_name": "דנה"}))
        r2 = self.sync(op("day.upsert", {"date": DAY, "weekday": "שישי", "start_time": "09:40", "logger_name": "יוסי"}))
        self.assertNotIn("joined", r1[0])
        self.assertTrue(r2[0]["joined"])
        day = self.snap()["day"]
        self.assertEqual((day["start_time"], day["logger_name"]), ("09:30", "דנה"))
        self.assertEqual(len(self.snap()["days"]), 1)

    def test_end_day(self):
        self.sync(op("day.upsert", {"date": DAY, "start_time": "09:30"}),
                  op("day.update", {"date": DAY, "end_time": "18:00"}))
        self.assertEqual(self.snap()["day"]["end_time"], "18:00")

    def test_two_devices_one_tap_return_conflict(self):
        take = ev("take", "12", "10:00", typ="רכב גולף 4", logger="A")
        self.sync(op("event.upsert", take))
        rb = ev("return", "12", "10:40", typ="רכב גולף 4", return_of=take["id"], logger="B")
        ra = ev("return", "12", "10:41", typ="רכב גולף 4", return_of=take["id"], logger="A")
        self.assertEqual(self.sync(op("event.upsert", rb))[0]["status"], "ok")
        res = self.sync(op("event.upsert", ra))[0]
        self.assertEqual(res["status"], "conflict")
        self.assertIn("כבר הוחזר", res["message"])
        self.assertIn("B", res["message"])
        returns = [e for e in self.snap()["events"] if e["action"] == "return"]
        self.assertEqual(len(returns), 1)
        # resending B's return (retry) is still fine
        self.assertEqual(self.sync(op("event.upsert", rb))[0]["status"], "ok")

    def test_one_tap_after_typed_return_conflicts(self):
        take = ev("take", "8", "10:00")
        self.sync(op("event.upsert", take), op("event.upsert", ev("return", "8", "10:30")))
        res = self.sync(op("event.upsert", ev("return", "8", "10:31", return_of=take["id"])))[0]
        self.assertEqual(res["status"], "conflict")

    def test_typed_return_without_take_is_saved(self):
        self.assertEqual(self.sync(op("event.upsert", ev("return", "99", "11:00")))[0]["status"], "ok")
        self.assertEqual(len(self.snap()["events"]), 1)

    def test_delete_is_soft(self):
        e = ev("take", "1")
        self.sync(op("event.upsert", e), op("event.delete", {"id": e["id"]}))
        self.assertEqual(self.snap()["events"], [])
        import sqlite3
        con = sqlite3.connect(self.app.config["DB_PATH"])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM events WHERE deleted_at IS NOT NULL").fetchone()[0], 1)
        con.close()

    def test_all_fields_optional(self):
        res = self.sync(op("event.upsert", {"id": str(uuid.uuid4()), "day_date": DAY, "action": "take"}))
        self.assertEqual(res[0]["status"], "ok")
        self.assertEqual(len(self.snap()["events"]), 1)

    def test_bad_op_does_not_block_others(self):
        res = self.sync(op("nope", {}), op("event.upsert", {"action": "take"}), op("event.upsert", ev("take", "2")))
        self.assertEqual([r["status"] for r in res], ["rejected", "rejected", "ok"])

    def test_last_type_by_number_and_types_add(self):
        self.sync(op("event.upsert", ev("take", "12", "10:00", typ="באגי 4")),
                  op("event.upsert", ev("take", "12", "11:00", typ="באגי 6")),
                  op("types.add", {"name": "קורקינט"}))
        s = self.snap()
        self.assertEqual(s["last_type_by_number"]["12"], "באגי 6")
        self.assertIn("קורקינט", s["vehicle_types"])
        self.assertEqual(s["vehicle_types"][-1], "אחר")

    def test_notes(self):
        n = {"id": "n1", "day_date": DAY, "note_time": f"{DAY} 11:00:00", "text": "קבוצה של 20", "logger_name": "דנה",
             "client_updated_at": f"{DAY} 11:00:00.000"}
        self.sync(op("note.upsert", n))
        self.sync(op("note.upsert", dict(n, text="קבוצה של 25", client_updated_at=f"{DAY} 11:05:00.000")))
        self.assertEqual(self.snap()["notes"][0]["text"], "קבוצה של 25")
        self.sync(op("note.delete", {"id": "n1"}))
        self.assertEqual(self.snap()["notes"], [])

    def test_snapshot_etag_304(self):
        r = self.c.get(f"/api/snapshot?date={DAY}")
        etag = r.headers["ETag"]
        self.assertEqual(self.c.get(f"/api/snapshot?date={DAY}", headers={"If-None-Match": etag}).status_code, 304)
        self.sync(op("event.upsert", ev("take", "1")))
        self.assertEqual(self.c.get(f"/api/snapshot?date={DAY}", headers={"If-None-Match": etag}).status_code, 200)

    def test_history_filters(self):
        self.sync(op("event.upsert", ev("take", "1", typ="באגי 4")), op("event.upsert", ev("return", "1", "10:30", typ="באגי 4")),
                  op("event.upsert", ev("take", "2", day="2026-11-28")))
        g = lambda q: self.c.get("/api/events?" + q).get_json()["events"]
        self.assertEqual(len(g("")), 3)
        self.assertEqual(len(g("date=2026-11-28")), 1)
        self.assertEqual(len(g("number=1&action=return")), 1)
        self.assertEqual(g("")[0]["day_date"], "2026-11-28")  # newest first

    def test_pages_served(self):
        for path in ("/", "/static/app.js", "/static/style.css", "/sw.js", "/manifest.webmanifest", "/healthz"):
            self.assertEqual(self.c.get(path).status_code, 200, path)


class ExportTest(ApiBase):
    def test_export_workbook(self):
        self.sync(op("day.upsert", {"date": DAY, "weekday": "שישי", "start_time": "09:30", "weather": "שמש", "logger_name": "דנה"}))
        t1 = ev("take", "12", "10:00", typ="רכב גולף 4")
        self.sync(op("event.upsert", t1),
                  op("event.upsert", ev("return", "12", "10:45", typ="רכב גולף 4", return_of=t1["id"])),
                  op("event.upsert", ev("take", "5", "11:00", typ="באגי זוגי")),
                  op("event.upsert", ev("return", "7", "11:10")),
                  op("note.upsert", {"id": "n1", "day_date": DAY, "note_time": f"{DAY} 12:00:00", "text": "תור של רבע שעה"}))
        r = self.c.get(f"/api/export.xlsx?from={DAY}&to={DAY}")
        self.assertEqual(r.status_code, 200)
        wb = load_workbook(io.BytesIO(r.data))
        self.assertEqual(wb.sheetnames, ["אירועים", "השכרות", "ימים", "הערות"])
        for ws in wb.worksheets:
            self.assertTrue(ws.sheet_view.rightToLeft)
        ev_ws = wb["אירועים"]
        self.assertEqual(ev_ws.cell(1, 1).value, "תאריך")
        self.assertEqual(ev_ws.max_row, 5)
        self.assertEqual(ev_ws.cell(2, 4).value, "יציאה")
        rent = [[c.value for c in row] for row in wb["השכרות"].iter_rows(min_row=2)]
        self.assertEqual(len(rent), 3)
        ok = [r for r in rent if r[7] == "תקין"][0]
        self.assertEqual((ok[2], ok[3], ok[6]), ("12", "רכב גולף 4", 45))
        self.assertEqual(sorted(r[7] for r in rent), sorted(["תקין", "יציאה ללא החזרה", "החזרה ללא יציאה"]))
        self.assertEqual(wb["ימים"].cell(2, 5).value, "שמש")
        self.assertEqual(wb["הערות"].cell(2, 3).value, "תור של רבע שעה")

    def test_export_empty_and_all(self):
        r = self.c.get("/api/export.xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        load_workbook(io.BytesIO(r.data))


if __name__ == "__main__":
    unittest.main()
