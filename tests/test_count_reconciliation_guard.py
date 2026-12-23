import sys, json, tempfile, unittest
from pathlib import Path
from datetime import datetime, timedelta
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from nightly_cleanup import IST
from finalize_portal_snapshot import portal_capture_time
from inventory_summary import verify_live_counts
from collector_import import active_run_status
from telegram_alerts import report_freshness_note

NOW = datetime(2026, 12, 23, 22, 0, tzinfo=IST)

class CountReconciliationGuards(unittest.TestCase):
    def test_observation_not_reconciliation_time(self):
        capture = NOW - timedelta(minutes=23)
        orgs = [{"Retrieved At": capture.isoformat()}]
        self.assertEqual(portal_capture_time(orgs, NOW, capture.timestamp()), capture)
        with self.assertRaises(ValueError):
            portal_capture_time(orgs, NOW, NOW.timestamp())
        with self.assertRaises(ValueError):
            portal_capture_time([{"Retrieved At": "2026-12-12T13:14:19+05:30"}], NOW)
        with self.assertRaises(ValueError):
            portal_capture_time([{}], NOW)

    def test_rsp_id_only_recovery_cannot_replace_last_official_snapshot(self):
        from unittest.mock import patch
        import finalize_portal_snapshot as finalizer
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / "data").mkdir()
            prior = {"verified": True, "snapshot_at": "2026-12-12T13:14:19+05:30", "tender_ids": ["old"]}
            (root / "data/live_snapshot.json").write_text(json.dumps(prior))
            capture = datetime.now(IST) - timedelta(minutes=1)
            (root / "organisations.csv").write_text("Organisation Name,Tender Count,Retrieved At\nTest,1," + capture.isoformat() + "\n")
            (root / "organisation_tenders.csv").write_text("Organisation Name,Tender ID,Raw Row\nTest,2026_UAD_1_1,RSP Tender ID recovery only\n")
            with patch.object(finalizer, "ROOT", root):
                with self.assertRaises(SystemExit):
                    finalizer.main()
            self.assertEqual(json.loads((root / "data/live_snapshot.json").read_text()), prior)
            report = json.loads((root / "data/run_snapshot.json").read_text())
            self.assertEqual(report["status"], "provisional")
            self.assertEqual(report["unverified_rsp_ids"], ["2026_UAD_1_1"])

    def test_stale_equal_count_cannot_be_verified(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'data').mkdir()
            orgs = [{"Organisation Name": "Test", "Tender Count": "1",
                     "Retrieved At": "2026-12-12T13:14:19+05:30"}]
            listed = [{"Tender ID": "2026_UAD_1_1", "Organisation Name": "Test",
                       "Closing Date": "22-Dec-2026 06:00 PM"}]
            detail = {"2026_UAD_1_1": {"Closing Date": "30-Dec-2026 06:00 PM",
                      "Collector Updated At": "2026-12-21T14:26:39Z", "Status": "Open"}}
            result = verify_live_counts(root, orgs, listed, detail, NOW)
            self.assertFalse(result["counts_match"])
            self.assertEqual(result["portal_freshness"], "stale")
            self.assertEqual(result["copied_inventory_live_count"], 1)
            orgs[0]["Retrieved At"] = NOW.isoformat()
            result = verify_live_counts(root, orgs, listed * 2, detail, NOW)
            self.assertFalse(result["counts_match"])
            self.assertEqual(result["duplicate_rows"], 1)
            self.assertEqual(result["duplicate_ids"], {"2026_UAD_1_1": 2})
            result = verify_live_counts(root, orgs, listed, detail, NOW)
            self.assertEqual(result["status"], "verified")

    def test_false_snapshot_does_not_suppress_pdf_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / 'data').mkdir()
            (root / 'data/live_snapshot.json').write_text(json.dumps({"verified": True, "snapshot_at": NOW.isoformat()}))
            (root / 'organisations.csv').write_text("Retrieved At\n2026-12-12T13:14:19+05:30\n")
            self.assertTrue(report_freshness_note(root, [], NOW, 'success'))

    def test_incremental_page_count_shortfall_cannot_advance_checkpoint(self):
        baseline = {"id":"00000000-0000-0000-0000-000000000001", "state":"verified",
                    "day":"2026-12-22", "started_at":"2026-12-22T18:00:00+05:30",
                    "recorded_at":"2026-12-22T19:00:00+05:30",
                    "resume_from":"2026-12-22T18:35:00+05:30"}
        master = {str(i): {"Closing Date":"30-Dec-2026 06:00 PM",
                           "Published Date":"23-Dec-2026 10:00 AM", "Status":"Open"} for i in range(139)}
        entry = {"Source":"active-run", "Run ID":"00000000-0000-0000-0000-000000000002",
                 "Run Phase":"complete", "Run Started At":"2026-12-23T19:00:00+05:30",
                 "Collected At":"2026-12-23T20:00:00+05:30", "Run From":baseline["resume_from"],
                 "Run To":"2026-12-23", "Run Baseline":baseline["id"],
                 "Portal Active Total":"139", "Run Scanned":"139", "Run Rows Read":"139",
                 "Run Expected Rows":"140", "Run Duplicate Rows":"0",
                 "Run Published Min":"2026-12-23T10:00:00+05:30",
                 "Run Published Max":"2026-12-23T10:00:00+05:30"}
        latest, verified = active_run_status([entry], master, {"verified_active_run":baseline})
        self.assertEqual(latest["state"], "mismatch")
        self.assertEqual(verified, baseline)
        self.assertEqual(latest["resume_from"], baseline["resume_from"])
        entry["Run Expected Rows"] = "139"
        latest, verified = active_run_status([entry], master, {"verified_active_run":baseline})
        self.assertEqual(latest["state"], "verified")
        self.assertEqual(verified["resume_from"], "2026-12-23T09:40:00+05:30")

if __name__ == "__main__":
    unittest.main()
