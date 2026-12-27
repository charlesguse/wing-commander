"""The shared reviewer records its agents' cost (specs/151-gate-shared-
reviewer-memory MF-006): each agent job runs wing-commander-metrics-summary
after its agent, also when the agent failed, and uploads the record under
its own metrics-record-<job> name, never changing the round's result.
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_shared_reviewer_metrics_wiring.py'
"""
import os
import unittest

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "shared-pr-reviewer.yml")
GUARD = "!cancelled() && steps.agent.outcome != 'skipped'"


def steps(job):
    with open(WORKFLOW, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return doc["jobs"][job]["steps"]


class MetricsWiring(unittest.TestCase):
    def check_job(self, job):
        all_steps = steps(job)
        names = [s.get("name") for s in all_steps]
        agent = next(i for i, s in enumerate(all_steps) if s.get("id") == "agent")
        summary = next(i for i, s in enumerate(all_steps)
                       if str(s.get("uses") or "").endswith("/wing-commander-metrics-summary"))
        upload = next(i for i, s in enumerate(all_steps)
                      if str(s.get("uses") or "").startswith("actions/upload-artifact")
                      and str((s.get("with") or {}).get("name") or "").startswith("metrics-record"))
        self.assertLess(agent, summary, names)
        self.assertLess(summary, upload, names)
        for i in (summary, upload):
            self.assertEqual(all_steps[i].get("if"), GUARD, names[i])
            self.assertIs(all_steps[i].get("continue-on-error"), True, names[i])
        record = all_steps[summary]["with"]["record-path"]
        self.assertEqual(all_steps[upload]["with"]["name"], "metrics-record-" + job)
        self.assertEqual(all_steps[upload]["with"]["path"], record)
        self.assertEqual(all_steps[summary]["with"]["spec-identity-is-own"], "false")
        return all_steps[upload]["with"]["name"]

    def test_find_and_check_each_upload_their_own_record(self):
        self.assertEqual({self.check_job("find"), self.check_job("check")},
                         {"metrics-record-find", "metrics-record-check"})


if __name__ == "__main__":
    unittest.main()
