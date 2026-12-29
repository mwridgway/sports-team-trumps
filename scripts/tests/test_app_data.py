"""Publishing the game data, with stand-ins for GitHub's sign-in and the `aws` command."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app_data  # noqa: E402

ENV = {
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://github.test/token?x=1", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-token",
    "AWS_PUBLISH_ROLE": "arn:aws:iam::000000000000:role/publish", "AWS_DATA_BUCKET": "bucket",
}


class AppDataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.published = Path(tmp.name) / "data" / "published-headshots.json"
        self.out = Path(tmp.name) / "GameData"
        self.commands, self.proofs, self.requests = [], [], []
        self.answer, self.fail_on = "", None
        for patcher in [
            mock.patch.dict(os.environ, ENV), mock.patch.object(app_data, "PUBLISHED", str(self.published)),
            mock.patch.object(app_data, "OUT", str(self.out)), mock.patch.object(app_data.subprocess, "run", self.run_aws),
            mock.patch("urllib.request.urlopen", self.github), contextlib.redirect_stdout(io.StringIO()),
        ]:
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)

    def github(self, request, timeout=None):
        self.requests.append((request.full_url, request.get_header("Authorization")))
        return io.BytesIO(json.dumps({"value": f"proof-{len(self.requests)}"}).encode())

    def run_aws(self, args, env, check, **_):
        self.assertTrue(check)
        self.commands.append(args)
        self.proofs.append((env["AWS_ROLE_ARN"], Path(env["AWS_WEB_IDENTITY_TOKEN_FILE"]).read_text()))
        if self.fail_on in args:
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(args, 0, stdout=self.answer)

    def test_the_list_holds_file_names(self):
        self.answer = '["headshots/7.jpg", "headshots/12.jpg"]'
        app_data.list_photos()
        self.assertEqual(json.loads(self.published.read_text()), ["7.jpg", "12.jpg"])

    def test_an_empty_store_gives_an_empty_list(self):
        for self.answer in ("null\n", ""):
            app_data.list_photos()
            self.assertEqual(json.loads(self.published.read_text()), [])

    def test_a_refused_list_writes_nothing(self):
        self.fail_on = "list-objects-v2"
        with self.assertRaises(subprocess.CalledProcessError):
            app_data.list_photos()
        self.assertFalse(self.published.exists())

    def test_photos_go_before_the_list_each_with_a_fresh_proof(self):
        app_data.publish()
        self.assertEqual([c[1:3] for c in self.commands], [["s3", "sync"], ["s3", "cp"]])
        self.assertEqual(self.commands[0][4], "s3://bucket/headshots/")
        self.assertEqual(self.commands[1][4], "s3://bucket/latest.json")
        self.assertEqual(self.proofs, [(ENV["AWS_PUBLISH_ROLE"], "proof-1"), (ENV["AWS_PUBLISH_ROLE"], "proof-2")])
        self.assertEqual(self.requests[0], ("https://github.test/token?x=1&audience=sts.amazonaws.com", "Bearer request-token"))

    def test_the_list_stays_as_it_was_when_the_photos_fail(self):
        self.fail_on = "sync"
        with self.assertRaises(subprocess.CalledProcessError):
            app_data.publish()
        self.assertEqual(len(self.commands), 1)


if __name__ == "__main__":
    unittest.main()
