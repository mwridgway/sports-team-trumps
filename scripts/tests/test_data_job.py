"""The data job against a rugby site that limits requests.

    python3 -m unittest discover -s scripts/tests
"""
import contextlib
import email.message
import email.utils
import io
import json
import re
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import export_app_data as export  # noqa: E402
import ingest_urc as ingest  # noqa: E402

SQUAD = 520


def refusal(url, code=429, retry_after=None):
    headers = email.message.Message()
    if retry_after:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(url, code, "Refused", headers, None)


class Site:
    """Stands in for unitedrugby.com. `photos` is how many photos it serves before it starts refusing."""

    def __init__(self, photos=0, refuse_data=0, code=429, retry_after=None):
        self.photos, self.refuse_data, self.code, self.retry_after = photos, refuse_data, code, retry_after
        self.photo_requests, self.data_requests = [], 0
        self.photo_code = 429
        self.sleeps, self.sleeps_before_photo = [], []

    def urlopen(self, req, timeout=None):
        if req.full_url.endswith("/graphql"):
            self.data_requests += 1
            if self.data_requests <= self.refuse_data:
                raise refusal(req.full_url, self.code, self.retry_after)
            return io.BytesIO(b'{"data": {"matchstats": []}}')
        self.photo_requests.append(req.full_url)
        self.sleeps_before_photo.append(len(self.sleeps))
        if len(self.photo_requests) > self.photos:
            raise refusal(req.full_url, self.photo_code, self.retry_after)
        return io.BytesIO(b"photo")


class DataJobTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "data").mkdir()
        (self.root / "scripts").symlink_to(SCRIPTS)
        self.out = self.root / "GameData"
        self.published = self.root / "data" / "published-headshots.json"
        self.sleeps = []
        for target, name, value in [
            (ingest, "ROOT", self.root), (ingest, "IMG_DIR", self.root / "data" / "images"),
            (ingest, "PROGRESS_PATH", self.root / "data" / "progress.json"),
            (export, "ROOT", str(self.root)), (export, "DB", str(self.root / "data" / "urc.db")),
            (export, "OUT", str(self.out)), (export, "PUBLISHED", str(self.published)),
        ]:
            self.patch(mock.patch.object(target, name, value, create=True))
        self.patch(mock.patch("time.sleep", self.sleeps.append))
        self.patch(mock.patch.object(export.subprocess, "run"))

    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def squad(self, extra=(), size=SQUAD):
        """`size` regular players (ids from 1), plus (id, appearances) extras, all with a photo on the site."""
        views = (SCRIPTS / "views.sql").read_text()
        cats = {}
        for cat, field in sorted(set(re.findall(r"\bs\.([a-z]+)_([a-z]\w*)", views)) - {
                ("player", "id"), ("player", "name"), ("season", "id"), ("season", "name"), ("team", "id"), ("team", "name")}):
            cats.setdefault(cat, []).append(field)
        db = sqlite3.connect(self.root / "data" / "urc.db")
        self.addCleanup(db.close)
        ingest.create_schema(db, cats)
        db.execute("INSERT INTO clubs (id, full_name, short_name) VALUES (1, 'Munster', 'MUN')")
        for pid, games in [(i, 20) for i in range(1, size + 1)] + list(extra):
            db.execute("INSERT INTO players (id, club_id, first_name, last_name, position, position_group, age, "
                       "height_cm, weight_kg, headshot_url) "
                       "VALUES (?, 1, 'A', 'B', 'lock', 'forward', 25, ?, ?, ?)", (pid, *((180, 100) if pid > 1 else (210, 140)), f"https://site.test/{pid}.webp"))
            db.execute("INSERT INTO player_season_stats (player_id, season_id, team_id, scoring_appearances, "
                       "scoring_tryScored, scoring_points, defence_tackle, attack_metresMade) VALUES (?, '1', 1, ?, ?, ?, ?, ?)",
                       (pid, games, *[1 if pid == 1 else 0] * 4))
        ingest.create_views(db)
        db.commit()
        return db

    def publish_photos(self, ids):
        self.published.write_text(json.dumps([f"{i}.jpg" for i in ids]))

    def run_job(self, db, site):
        site.sleeps = self.sleeps
        progress = ingest.Progress()
        progress.team(1, images={"done": 0, "total": None, "failed": 0})
        with mock.patch("urllib.request.urlopen", site.urlopen), contextlib.redirect_stdout(io.StringIO()):
            ingest.download_images(db, progress)
            db.commit()
            export.main()
        return {p["id"]: p for p in json.loads((self.out / "urc.json").read_text())["players"]}

    def test_players_with_a_published_photo_stay_when_the_site_refuses(self):
        db = self.squad()
        self.publish_photos(range(1, SQUAD + 1))
        site = Site()
        players = self.run_job(db, site)
        self.assertEqual(len(players), SQUAD)
        self.assertEqual(players[7]["image"], "7.jpg")
        self.assertEqual(site.photo_requests, [])

    def test_only_a_new_player_who_belongs_in_the_game_is_fetched(self):
        db = self.squad(extra=[(9001, 12), (9002, 3)])
        self.publish_photos(range(1, SQUAD + 1))
        site = Site(photos=99)
        players = self.run_job(db, site)
        self.assertEqual(site.photo_requests, ["https://site.test/9001.webp"])
        self.assertEqual(players[9001]["image"], "9001.jpg")
        self.assertNotIn(9002, players)

    def test_photo_downloads_stop_at_the_first_refusal(self):
        db = self.squad(extra=[(9001, 12), (9002, 12), (9003, 12)])
        self.publish_photos(range(1, SQUAD + 1))
        site = Site(photos=1)
        players = self.run_job(db, site)
        self.assertEqual(len(site.photo_requests), 2)
        self.assertEqual(len(players), SQUAD + 1)

    def test_a_short_list_is_refused_and_nothing_is_written(self):
        db = self.squad()
        with self.assertRaises(SystemExit) as stop:
            self.run_job(db, Site(photos=30))
        self.assertIn("players", str(stop.exception))
        self.assertFalse((self.out / "urc.json").exists())

    def test_a_refused_data_request_waits_as_long_as_the_site_asks(self):
        db = self.squad()
        self.publish_photos(range(1, SQUAD + 1))
        players = self.run_job(db, Site(refuse_data=2, retry_after="40"))
        self.assertEqual(len(players), SQUAD)
        self.assertEqual(self.sleeps.count(40), 2)

    def test_no_second_request_when_the_site_asks_for_a_long_wait_or_says_no(self):
        db = self.squad()
        self.publish_photos(range(1, SQUAD + 1))
        in_ten_minutes = email.utils.formatdate(time.time() + 600, usegmt=True)
        no_zone = in_ten_minutes.removesuffix(" GMT")
        for code, retry_after in [(429, "600"), (429, "600 "), (429, in_ten_minutes), (429, no_zone), (503, "600"), (403, None)]:
            with self.subTest(code=code, retry_after=retry_after):
                site = Site(refuse_data=9, code=code, retry_after=retry_after)
                with self.assertRaises(urllib.error.HTTPError):
                    self.run_job(db, site)
                self.assertEqual(site.data_requests, 1)

    def test_a_refused_photo_holds_back_the_data_requests_too(self):
        db = self.squad(extra=[(9001, 12)])
        self.publish_photos(range(1, SQUAD + 1))
        self.run_job(db, Site(retry_after="40"))
        self.assertIn(40, self.sleeps)
        for code, retry_after in [(429, "600"), (503, "600"), (403, None)]:
            with self.subTest(code=code):
                site = Site(retry_after=retry_after)
                site.photo_code = code
                with self.assertRaises(urllib.error.HTTPError):
                    self.run_job(db, site)
                self.assertEqual((len(site.photo_requests), site.data_requests), (1, 0))

    def test_a_player_the_app_cannot_read_is_left_out(self):
        db = self.squad(extra=[(9001, 12)])
        db.execute("UPDATE players SET position = NULL, position_group = NULL, height_cm = 215 WHERE id = 7")
        db.execute("UPDATE players SET age = '' WHERE id = 8")
        db.execute("UPDATE players SET position = NULL WHERE id = 9001")
        self.publish_photos(range(1, SQUAD + 1))
        site = Site()
        players = self.run_job(db, site)
        self.assertEqual(len(players), SQUAD - 2)
        self.assertFalse({7, 8, 9001} & set(players))
        self.assertEqual(site.photo_requests, [])
        leaders = json.loads((self.out / "urc.json").read_text())["leaders"]
        self.assertEqual(leaders["height_cm"], [1])

    def test_an_empty_store_still_limits_the_photos_to_players_in_the_game(self):
        db = self.squad(extra=[(9002, 3)])
        self.publish_photos([])
        site = Site(photos=999)
        self.run_job(db, site)
        self.assertEqual(len(site.photo_requests), SQUAD)
        self.assertEqual(site.sleeps_before_photo, list(range(SQUAD)))

    def test_only_an_exact_file_name_counts_as_published(self):
        self.published.write_text(json.dumps(["7.jpg", "008.jpg", "copy.jpg", "9.png"]))
        self.assertEqual(export.published_headshots(), {7})

    def test_a_photo_on_disk_is_converted_even_when_published(self):
        db = self.squad()
        db.execute("UPDATE players SET image_path = 'data/images/7.webp' WHERE id = 7")
        db.commit()
        self.publish_photos(range(1, SQUAD + 1))
        self.run_job(db, Site())
        self.assertEqual(export.subprocess.run.call_count, 1)

    def test_the_list_needs_more_than_500_players(self):
        db = self.squad(size=501)
        self.publish_photos(range(1, 502))
        self.assertEqual(len(self.run_job(db, Site())), 501)
        db.execute("DELETE FROM players WHERE id = 501")
        with self.assertRaises(SystemExit):
            self.run_job(db, Site())


if __name__ == "__main__":
    unittest.main()
